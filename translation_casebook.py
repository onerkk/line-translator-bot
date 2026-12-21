"""Verified translation correction retrieval and prompt compilation.

A human correction must influence more than the exact source sentence.  This
module turns built-in examples, administrator examples and active-learning
corrections into one contrastive casebook, retrieves only closely related cases,
and exposes them to the runtime semantic contract.

The implementation is deliberately provider-neutral and dependency-free.  It
uses weighted character/word features plus inverse-document-frequency weighting;
no embedding API is required on the user-facing path.
"""
from __future__ import annotations

import math
import json
from functools import lru_cache
from html import escape
import factory_source_understanding as source_understanding
import re
import threading
import time
import unicodedata
from translation_source_identity import canonical_source_key
from collections import Counter
from dataclasses import dataclass
from difflib import SequenceMatcher
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

TRANSLATION_CASEBOOK_API_VERSION = 4
TRANSLATION_CASEBOOK_BUILD_ID = "2026-10-16.2-reference-scope-coverage"

_HAN_RUN_RE = re.compile(r"[\u3400-\u9fff]+")
_LATIN_WORD_RE = re.compile(r"[a-z0-9]+(?:[-_/][a-z0-9]+)*", re.I)
_SPACE_RE = re.compile(r"\s+")
_CACHE_LOCK = threading.RLock()
_ACTIVE_CACHE: Dict[str, Dict[str, Any]] = {}


@dataclass(frozen=True)
class RetrievedCase:
    source: str
    target: str
    direction: str
    score: float
    bad_target: str = ""
    reason: str = ""
    origin: str = "example"
    case_id: str = ""
    guarded: bool = False
    distinctive_anchors: Tuple[str, ...] = ()
    verified_correction: bool = False
    revision: int = 0
    source_edits: Tuple = ()

    def as_dict(self) -> Dict[str, Any]:
        return {
            "source": self.source,
            "target": self.target,
            "direction": self.direction,
            "score": round(float(self.score), 6),
            "bad_target": self.bad_target,
            "reason": self.reason,
            "origin": self.origin,
            "case_id": self.case_id,
            "guarded": bool(self.guarded),
            "distinctive_anchors": list(self.distinctive_anchors),
            "verified_correction": bool(self.verified_correction),
            "revision": int(self.revision),
            "source_edits": list(self.source_edits),
        }


def _normalize(value: Any) -> str:
    text = unicodedata.normalize("NFKC", str(value or "")).lower()
    text = text.replace("\u3000", " ")
    return _SPACE_RE.sub(" ", text).strip()


def _compact(value: Any) -> str:
    return re.sub(r"[^0-9a-z\u3400-\u9fff]+", "", _normalize(value))


def direction_key(src: str, tgt: str) -> Optional[str]:
    src = str(src or "").lower()
    tgt = str(tgt or "").lower()
    if src == "zh" and tgt == "id":
        return "zh2id"
    if src == "id" and tgt == "zh":
        return "id2zh"
    return None


def _case_from_example(raw: Mapping[str, Any], index: int = 0) -> Optional[Dict[str, Any]]:
    direction = str(raw.get("dir") or "zh2id").lower()
    if direction not in ("zh2id", "id2zh"):
        return None
    source = str((raw.get("zh") if direction == "zh2id" else raw.get("id")) or "").strip()
    target = str((raw.get("id") if direction == "zh2id" else raw.get("zh")) or "").strip()
    if not source or not target:
        return None
    bad_target = str(
        (raw.get("bad_id") if direction == "zh2id" else raw.get("bad_zh"))
        or raw.get("bad_target")
        or raw.get("original_translation")
        or ""
    ).strip()
    origin = str(raw.get("origin") or ("human_correction" if bad_target else "example"))
    return {
        "source": source,
        "target": target,
        "direction": direction,
        "bad_target": bad_target,
        "reason": str(raw.get("reason") or raw.get("correction_reason") or "").strip(),
        "origin": origin,
        # ``id`` is the Indonesian target field in the historical example
        # schema, so it must never be mistaken for a case identifier.
        "case_id": str(raw.get("case_id") or f"example:{index}"),
        "source_match": dict(raw.get("source_match") or {}) if isinstance(raw.get("source_match"), Mapping) else {},
        "verified_correction": bool(
            raw.get("verified_correction")
            or origin.lower() in {"human_correction", "custom_correction", "manual_correction"}
        ),
    }


def _correction_is_eligible(raw: Mapping[str, Any]) -> bool:
    return ((raw.get("status") is None or str(raw.get("status")).lower() == "approved")
            and str(raw.get("validation_state") or "legacy").lower() in {"passed", "override", "legacy"})


def _case_from_correction(raw: Mapping[str, Any], index: int = 0) -> Optional[Dict[str, Any]]:
    # Rows created before moderation have no status and are historical approved
    # corrections. New pending/rejected feedback is evidence only, never truth.
    if not _correction_is_eligible(raw):
        return None
    # New corrections must pass the current local acceptance boundary before
    # becoming prompt evidence. Historical rows remain eligible and are still
    # revalidated at delivery; failed/quarantined rows never enter this layer.
    validation_state = str(raw.get("validation_state") or "legacy").lower()
    if validation_state not in {"passed", "override", "legacy"}:
        return None
    src_lang = str(raw.get("src_lang") or "").lower()
    tgt_lang = str(raw.get("tgt_lang") or "").lower()
    direction = direction_key(src_lang, tgt_lang)
    if not direction:
        return None
    source = str(raw.get("src_text") or "").strip()
    target = str(raw.get("corrected_translation") or "").strip()
    if not source or not target:
        return None
    return {
        "source": source,
        "target": target,
        "direction": direction,
        "bad_target": str(raw.get("original_translation") or "").strip(),
        "reason": str(raw.get("correction_reason") or "").strip(),
        "origin": "active_learning",
        "case_id": "correction:" + str(raw.get("id") or index),
        "source_match": {},
        "verified_correction": True,
        "revision": int(raw.get("revision") or 1),
        "group_id": str(raw.get("group_id") or ""),
        "validation_state": validation_state,
    }


def active_corrections_snapshot(
    active_learning_module: Any,
    *,
    ttl_seconds: int = 60,
    limit: int = 2000,
    group_id: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """Read approved corrections with a group-scoped short-lived cache.

    Runtime calls pass the current LINE group and receive that group's approved
    corrections plus explicitly global rows.  Omitting ``group_id`` preserves
    the historical all-groups administrative/test view.
    """
    now = time.monotonic()
    cache_key = "*" if group_id is None else "group:" + str(group_id or "")
    with _CACHE_LOCK:
        cached = _ACTIVE_CACHE.get(cache_key) or {}
        if float(cached.get("expires", 0.0)) > now:
            return [dict(row) for row in cached.get("rows", [])]
    rows: List[Dict[str, Any]] = []
    try:
        try:
            raw_rows = active_learning_module.list_corrections(
                limit=max(1, int(limit)), offset=0, status="approved",
                group_id=group_id,
                include_global=(group_id is not None),
            )
        except TypeError:
            # Compatibility with a test double or pre-moderation module.
            raw_rows = active_learning_module.list_corrections(
                limit=max(1, int(limit)), offset=0
            )
        for index, raw in enumerate(raw_rows or []):
            if isinstance(raw, Mapping):
                if group_id is not None and str(raw.get("group_id") or "") not in {"", str(group_id or "")}:
                    continue
                case = _case_from_correction(raw, index)
                if case:
                    rows.append(case)
    except Exception:
        rows = []
    with _CACHE_LOCK:
        _ACTIVE_CACHE[cache_key] = {
            "rows": [dict(row) for row in rows],
            "expires": now + max(5, int(ttl_seconds)),
        }
    return rows


def invalidate_active_cache(group_id: Optional[str] = None) -> None:
    with _CACHE_LOCK:
        if group_id is None:
            _ACTIVE_CACHE.clear()
        else:
            _ACTIVE_CACHE.pop("group:" + str(group_id or ""), None)
            _ACTIVE_CACHE.pop("*", None)


def collect_cases(
    examples: Sequence[Mapping[str, Any]] = (),
    corrections: Sequence[Mapping[str, Any]] = (),
) -> List[Dict[str, Any]]:
    """Compile one conflict-free casebook with deterministic precedence.

    Precedence is: newest active-learning correction > human/custom correction
    > factory knowledge > built-in example.  Only one verified target survives
    for an exact source+direction key, preventing an old correction and a newer
    correction from being injected into the same prompt as contradictory truth.
    """
    candidates: List[Tuple[int, int, Dict[str, Any]]] = []

    # list_corrections() is newest-first.  Earlier rows therefore win ties.
    for index, raw in enumerate(corrections or ()):
        if not isinstance(raw, Mapping) or not _correction_is_eligible(raw):
            continue
        case = raw if {"source", "target", "direction"}.issubset(raw.keys()) else _case_from_correction(raw, index)
        if case:
            candidates.append((400, -index, dict(case)))

    for index, raw in enumerate(examples or ()):
        if not isinstance(raw, Mapping):
            continue
        case = _case_from_example(raw, index)
        if not case:
            continue
        origin = str(case.get("origin") or "example").lower()
        if case.get("bad_target") or origin in {"human_correction", "custom_correction", "manual_correction"}:
            priority = 330
        elif origin == "factory_knowledge":
            priority = 240
        elif origin == "custom_example":
            priority = 180
        else:
            priority = 100
        # Custom examples are stored oldest-first; newer entries win ties.
        candidates.append((priority, index, dict(case)))

    candidates.sort(key=lambda item: (item[0], item[1]), reverse=True)
    selected: List[Dict[str, Any]] = []
    seen_source = set()
    seen_pair = set()
    for _priority, _order, case in candidates:
        source_key = (str(case.get("direction")), canonical_source_key(case.get("source")))
        pair_key = source_key + (_normalize(case.get("target")),)
        if source_key in seen_source or pair_key in seen_pair:
            continue
        seen_source.add(source_key)
        seen_pair.add(pair_key)
        selected.append(case)
    return selected



def _guard_contains(text: str, term: Any) -> bool:
    normalized_term = _normalize(term)
    return bool(normalized_term) and normalized_term in text


def _matches_source_guard(query: str, guard: Mapping[str, Any]) -> Tuple[bool, int, List[str]]:
    """Evaluate the same conservative match contract used by factory knowledge.

    A full match can activate guarded correction checks. Paraphrase retrieval
    separately preserves mandatory sense/exclusion rules and demands specific
    evidence; generic notice wording cannot activate an unrelated workflow.
    """
    import factory_knowledge
    return factory_knowledge.match_source(query, dict(guard or {}))


_ZH_GENERIC_NOTICE_PHRASES = tuple(sorted({
    "今日起", "今天起", "從今天起", "本日起", "即日起", "開始", "將會", "會", "將",
    "進行", "作業", "落實性", "落實", "抽查", "查核", "檢查", "確認", "請各班要求",
    "請各班", "各班要求", "各班", "每班", "班別", "請", "要求", "注意", "人員", "操作員",
    "務必", "必須", "確實", "執行", "程序", "事項", "相關", "此事", "情況", "方式", "以及",
    "並且", "立即", "處理", "進一步", "針對", "是否", "會以", "以", "及",
    "麻煩", "幫忙", "一下", "有沒有", "目前", "今天", "今日", "本月", "月底",
    "一定要", "不要", "不可以", "要讓", "沒有", "一點", "一樣", "上面", "系統",
    "上午", "中午", "下午", "晚上", "明天", "昨天", "明日",
}, key=len, reverse=True))


@lru_cache(maxsize=4096)
def _zh_content_runs(text: str) -> Tuple[str, ...]:
    value = _normalize(text)
    value = re.sub(r"上[、，,/\s]+下\s*料", "上下料", value)
    for phrase in _ZH_GENERIC_NOTICE_PHRASES:
        value = value.replace(phrase, " ")
    # Never manufacture an anchor across a removed phrase or sentence boundary
    # (e.g. 到料，有看到 becoming 料有).
    return tuple(_HAN_RUN_RE.findall(value))


def _distinctive_shared_anchors(query: str, source: str, direction: str, limit: int = 10,
                                shared_features=(), lexicon=None) -> List[str]:
    if direction == "id2zh":
        # Reverse corrections were all dropped: the old implementation returned
        # no Indonesian anchors, while callers required at least two anchors.
        def content_words(text):
            normalized = source_understanding.normalized_view(str(text), "id").casefold()
            return {w for w in _LATIN_WORD_RE.findall(normalized)
                    if len(w) >= 4 and w not in _ID_STOPWORDS
                    and w not in {"mohon", "tolong", "harap", "harus", "bisa", "dapat"}}
        anchors = sorted(content_words(query) & content_words(source), key=lambda w: (-len(w), w))
        return _add_semantic_anchors(anchors, query, source, shared_features, lexicon, "id")[:limit]
    if direction != "zh2id":
        return []
    query_runs = _zh_content_runs(query)
    source_runs = _zh_content_runs(source)
    shared: List[str] = []
    for size in range(6, 1, -1):
        for run in source_runs:
            for pos in range(0, len(run) - size + 1):
                phrase = run[pos:pos + size]
                if not any(phrase in part for part in query_runs):
                    continue
                if any(phrase in existing or existing in phrase for existing in shared):
                    continue
                shared.append(phrase)
                if len(shared) >= max(1, int(limit)):
                    return _add_semantic_anchors(shared, query, source, shared_features, lexicon, "zh")[:limit]
    return _add_semantic_anchors(shared, query, source, shared_features, lexicon, "zh")[:limit]


def _add_semantic_anchors(anchors, query, source, shared_features, lexicon=None, src="zh"):
    # The same rule now applies in BOTH directions. In particular 過磅/秤重
    # and 吊牌/標籤 are useful evidence without sharing Chinese characters.
    shared = set(shared_features) | {
        "concept:" + name for name in
        source_understanding.concepts(query) & source_understanding.concepts(source)
    }
    shared -= {"concept:machine", "concept:shift", "concept:loading", "concept:unloading"}
    covered = {"concept:" + name for name in source_understanding.concepts(" ".join(anchors))}
    redundant_terms = {key for key in shared if key.startswith("term:") and (
        any(key[5:] in anchor for anchor in anchors)
        or bool({"concept:" + name for name in source_understanding.concepts(key[5:])} & covered)
    )}
    # A literal label plus its glossary entry is one anchor, not two independent
    # facts. Alias-only matches still contribute the canonical term feature.
    shared -= redundant_terms
    if lexicon is not None:
        # An alias and its long database key are the SAME evidence (套環 and
        # 工單訂單資訊「套環」), even when the key is not a substring of the alias.
        shared -= lexicon.match(" ".join(anchors), src)
    codes = re.compile(r"(?<![A-Za-z0-9])(?:[A-Za-z]{1,4}\d{1,8}|\d{2,8})(?![A-Za-z0-9])")
    shared_codes = {x.upper() for x in codes.findall(query)} & {x.upper() for x in codes.findall(source)}
    # Domain abbreviations without digits are evidence too. Do not treat all
    # capitalized Indonesian words as codes (e.g. WAJIB or BESOK).
    acronyms = re.compile(r"(?<![A-Za-z0-9])(?:PMI|ERP|QC|ET|UT|OL)(?![A-Za-z0-9])", re.I)
    shared_codes |= {x.upper() for x in acronyms.findall(query)} & {x.upper() for x in acronyms.findall(source)}
    return list(anchors) + sorted(shared - covered) + ["code:" + x for x in sorted(shared_codes)]


_GENERIC_REFERENCE_ANCHORS = frozenset({
    "設備", "機台", "機器", "時間", "資料", "單位", "班別", "進行", "完成",
    "上午", "中午", "下午", "晚上", "明天", "今天", "昨天", "星期", "禮拜",
    "concept:inspect", "besok", "kemarin", "siang", "sore", "malam", "pagi",
    # Everyday workplace vocabulary: present in almost every notice, so sharing
    # it says nothing about the subject. (Measured 2026-11-11: a PPE-photo
    # request pulled in a long 異型棒 notice on 回報/安排/工作 alone and the
    # learning evaluation scored the result lower than with no reference.)
    "回報", "安排", "工作", "幫忙", "注意", "麻煩", "處理", "作業", "人員", "大家",
    "狀況", "確認", "通知", "目前", "現在", "之後", "問題", "需要", "記得",
    "laporan", "melapor", "lapor", "kerja", "bekerja", "pekerjaan", "bantu", "tolong", "mohon",
    "perhatikan", "semua", "setiap", "hari", "sudah", "belum", "nanti", "dulu",
})


def _specific_reference_anchors(anchors):
    # Generic timing and '確認/check' cannot activate a different production
    # workflow. Keep them in ranking, but require actual shared subject matter
    # before using an untriggered guarded case as prompt evidence.
    return set(anchors) - _GENERIC_REFERENCE_ANCHORS


def _reference_scope_coverage(query, source_match, lexicon, semantic, src):
    """Discount partial workflow examples using their existing scope metadata.

    Sharing two nouns must not override a case's six-part applicability scope.
    Approved aliases/concepts count as retrieval evidence, so a paraphrase does
    not have to copy the old words. This score never authorizes target reuse.
    """
    groups = source_match.get("all_groups") or ()
    if not source_match.get("require_all_groups") or not groups:
        return 1.0
    covered = 0
    for group in groups:
        for term in group:
            if _guard_contains(query, term):
                covered += 1
                break
            evidence = lexicon.match(str(term), src) | {
                "concept:" + name for name in source_understanding.concepts(term)}
            if evidence & semantic:
                covered += 1
                break
    # Fuzzy evidence remains usable when strongly similar. Missing scope reduces
    # its rank; it doesn't turn a literal source guard into a paraphrase ban.
    return covered / len(groups)

@lru_cache(maxsize=8192)
def _features(text: str, direction: str) -> Counter[str]:
    normalized = _normalize(source_understanding.normalized_view(str(text), "zh" if direction == "zh2id" else "id"))
    features: Counter[str] = Counter()
    if direction == "zh2id":
        # Chinese factory messages freely insert punctuation/spaces inside one
        # term (上下料 / 上、下料 / 上下 料).  Build character n-grams over the
        # punctuation-free Han sequence so those variants remain retrievable.
        han_sequence = "".join(_HAN_RUN_RE.findall(normalized))
        length = len(han_sequence)
        if length == 1:
            features["h:" + han_sequence] += 0.25
        for size in (2, 3, 4, 5):
            if length < size:
                continue
            weight = {2: 0.8, 3: 1.4, 4: 2.0, 5: 2.5}[size]
            for pos in range(0, length - size + 1):
                features["h:" + han_sequence[pos:pos + size]] += weight
        for token in _LATIN_WORD_RE.findall(normalized):
            if len(token) >= 2:
                features["w:" + token] += 1.4
    else:
        words = [w for w in _LATIN_WORD_RE.findall(normalized) if len(w) >= 2]
        for word in words:
            features["w:" + word] += 1.0 if len(word) < 4 else 1.5
        for left, right in zip(words, words[1:]):
            features[f"b:{left} {right}"] += 2.2
    for feature in source_understanding.match_features(normalized, "zh" if direction == "zh2id" else "id"):
        features[feature] += 1.8 if feature.startswith("concept:") else 0.12
    return features


@lru_cache(maxsize=16)
def _cached_idf(sources: Tuple[str, ...], direction: str):
    counts: Counter[str] = Counter()
    for source in sources:
        counts.update(set(_features(source, direction)))
    total = max(1, len(sources))
    return {feature: math.log((total + 1.0) / (count + 1.0)) + 1.0 for feature, count in counts.items()}


def _idf(cases: Sequence[Mapping[str, Any]], direction: str) -> Dict[str, float]:
    return _cached_idf(tuple(str(case.get("source") or "") for case in cases
                             if str(case.get("direction")) == direction), direction)


def _weighted_overlap(query: Counter[str], candidate: Counter[str], idf: Mapping[str, float],
                      query_total: Optional[float] = None) -> Tuple[float, float, float]:
    if not query or not candidate:
        return 0.0, 0.0, 0.0
    overlap = 0.0
    q_total = query_total if query_total is not None else 0.0
    c_total = 0.0
    if query_total is None:
        for feature, weight in query.items():
            q_total += float(weight) * float(idf.get(feature, 1.0))
    for feature, weight in candidate.items():
        c_total += float(weight) * float(idf.get(feature, 1.0))
    for feature in query.keys() & candidate.keys():
        overlap += min(float(query[feature]), float(candidate[feature])) * float(idf.get(feature, 1.0))
    coverage = overlap / q_total if q_total else 0.0
    precision = overlap / c_total if c_total else 0.0
    harmonic = (2.0 * coverage * precision / (coverage + precision)) if (coverage + precision) else 0.0
    return coverage, precision, harmonic


def retrieve(
    query: str,
    src: str,
    tgt: str,
    *,
    examples: Sequence[Mapping[str, Any]] = (),
    corrections: Sequence[Mapping[str, Any]] = (),
    max_cases: int = 3,
    min_score: float = 0.22,
    glossary: Optional[Mapping[str, Any]] = None,
) -> List[Dict[str, Any]]:
    direction = direction_key(src, tgt)
    if not direction or not str(query or "").strip():
        return []
    cases = collect_cases(examples, corrections)
    direction_cases = [case for case in cases if str(case.get("direction")) == direction]
    if direction == "id2zh" and "garis" in str(query).lower() and any(
            fact.get("defect") == "incoming_line_marks"
            for fact in source_understanding.material_relations.build_facts(query, src)):
        # Shared words "barang ... dari belakang" previously retrieved
        # physical tail-damage examples for an incoming quality report.
        direction_cases = [case for case in direction_cases
                           if not re.search(r"[後后尾]端|[後后]段|刮[傷伤痕]", str(case.get("target", "")))]
    if not direction_cases:
        return []
    # Cache only deterministic reference ranking, never a translation or a
    # validation decision. The complete input snapshot changes on any in-place
    # glossary, source guard, example or approved-correction edit. Selection
    # limits can share one ranking (the pipeline asks for 3, 4 and 8 cases).
    try:
        snapshot = json.dumps([query, src, tgt, direction_cases, glossary, min_score],
                              ensure_ascii=False, sort_keys=True, separators=(",", ":"),
                              allow_nan=False)
    except (TypeError, ValueError):
        snapshot = None
    if snapshot is not None and len(snapshot.encode("utf-8")) <= 262144:
        version = (TRANSLATION_CASEBOOK_BUILD_ID, source_understanding.SOURCE_UNDERSTANDING_VERSION)
        ranked, spelling_hints, normalized_query = _rank_snapshot(snapshot, version)
    else:
        ranked, spelling_hints, normalized_query = _rank_references(
            query, src, tgt, direction_cases, glossary, min_score)
    query_original, query = query, normalized_query
    selected = _select_distinct_references(ranked, max(1, int(max_cases or 1)))
    results = []
    for item in selected:
        row = item.as_dict()
        exact = canonical_source_key(query) == canonical_source_key(source_understanding.normalized_view(item.source, src))
        row["source_edits"] = source_understanding.source_differences(query_original, item.source)
        row["fact_changes"] = source_understanding.reference_fact_changes(query_original, item.source, src)
        row["reference_only"] = bool(not exact and (not item.guarded or row["fact_changes"]))
        row["spelling_hints"] = [{"source": word, "possible": possible} for word, possible in spelling_hints]
        results.append(row)
    return results


@lru_cache(maxsize=16)
def _rank_snapshot(snapshot, version):
    return _rank_references(*json.loads(snapshot))


def _rank_references(query, src, tgt, direction_cases, glossary, min_score):
    direction = direction_key(src, tgt)
    query_original = query
    query = source_understanding.normalized_view(str(query), src)
    query_norm = _normalize(query)
    query_compact = _compact(query)
    lexicon = source_understanding.reference_lexicon(glossary)
    q_actual, q_inferred, spelling_hints = lexicon.profile(query, src)
    q_semantic = q_actual | q_inferred
    q_features = Counter(_features(query, direction))
    for feature in q_semantic:
        q_features[feature] = max(q_features[feature], 1.8 if feature in q_actual else 0.9)
    idf = _idf(direction_cases, direction)
    query_total = 0.0
    for feature, weight in q_features.items():
        query_total += float(weight) * float(idf.get(feature, 1.0))
    # These identities do not depend on the candidate. The previous inner loop
    # repeatedly normalized/serialized a long notice hundreds of times.
    query_identity = canonical_source_key(query_original)
    query_view_identity = canonical_source_key(query)
    ranked: List[RetrievedCase] = []
    for case in direction_cases:
        source = str(case.get("source") or "").strip()
        source_match = case.get("source_match") if isinstance(case.get("source_match"), Mapping) else {}
        guarded, guard_score, _guard_evidence = _matches_source_guard(query, source_match)
        if source_match and not guarded:
            import factory_knowledge
            if not factory_knowledge.reference_source_eligible(query, dict(source_match)):
                continue
        source_view = source_understanding.normalized_view(source, src)
        source_norm = _normalize(source_view)
        source_compact = _compact(source_view)
        c_features = Counter(_features(source, direction))
        c_semantic = lexicon.match(source_view, src) | {
            "concept:" + name for name in source_understanding.concepts(source_view)}
        for feature in c_semantic:
            c_features[feature] = max(c_features[feature], 1.8)
        shared_semantic = q_semantic & c_semantic
        distinctive_anchors = _distinctive_shared_anchors(
            query, source_view, direction, shared_features=shared_semantic, lexicon=lexicon)
        coverage, precision, harmonic = _weighted_overlap(q_features, c_features, idf, query_total)
        score = 0.55 * harmonic + 0.30 * coverage + 0.15 * precision
        useful_semantic = shared_semantic - {"concept:machine", "concept:shift", "concept:loading", "concept:unloading"}
        if len(useful_semantic) >= 2:
            # Character/word n-grams dominate long sentences numerically. Give
            # multiple independent domain concepts their own recall channel.
            score = max(score, 0.24 + 0.30 * len(useful_semantic) / max(1, len(c_semantic)))
        specific = _specific_reference_anchors(distinctive_anchors)
        if len(specific) >= 2 and any(not key.startswith("code:") for key in specific):
            # Two independent content anchors can be buried in a long source.
            # IDs help locate the workflow but cannot qualify a case alone.
            score = max(score, 0.30 + min(0.16, 0.04 * len(specific)))
        # Long Chinese notices make cosine-like overlap deceptively small even
        # when several rare factory concepts match.  Reward multiple shared Han
        # phrases explicitly; one generic bigram alone is never enough.
        if direction == "zh2id":
            shared_han = [feature[2:] for feature in (q_features.keys() & c_features.keys())
                          if feature.startswith("h:")]
            long_shared = sum(1 for phrase in shared_han if len(phrase) >= 3)
            short_shared = sum(1 for phrase in shared_han if len(phrase) == 2)
            score += min(0.62, 0.13 * long_shared + 0.04 * short_shared)
        source_identity = canonical_source_key(source)
        source_view_identity = canonical_source_key(source_view)
        if query_identity == source_identity:
            score = 10.0
        elif query_view_identity == source_view_identity:
            score = max(score, 3.0)
        elif query_compact and source_compact and (query_compact in source_compact or source_compact in query_compact):
            shorter = min(len(query_compact), len(source_compact))
            longer = max(len(query_compact), len(source_compact))
            score += 0.55 + 0.35 * (shorter / max(1, longer))
        # Human corrections deserve a modest tie-breaker, never enough to make an
        # unrelated case pass the threshold.
        if case.get("bad_target") or case.get("verified_correction"):
            score += 0.03
        if source_match and guarded:
            # A deterministic domain guard is stronger than raw character
            # overlap, but it still does not authorize copying the target.
            score += 0.42 + min(0.12, max(0, guard_score - 8) * 0.01)
        elif source_match and score < 3.0 and (len(specific) < 2 or score < 0.32):
            # A guard governs hard factory rules, not all use of an example.
            # A paraphrase outside its literal trigger can still guide the
            # model when independently specific content matches. Generic
            # notice wording alone must never activate an unrelated case.
            continue
        elif (not source_match and score < 3.0 and not specific
              and not (query_compact in source_compact or source_compact in query_compact)):
            # '一定要' or '今天下午' alone is no reason to inject an unrelated
            # maintenance/staffing example into a packaging message. Explicit
            # source containment still retains useful short phrase examples.
            continue
        # Human-correction cases without an explicit source contract must share
        # at least two non-generic content anchors before they can influence a
        # different sentence. Exact matches remain authoritative.
        if ((case.get("bad_target") or case.get("verified_correction"))
                and not source_match and score < 9.0
                # Two shared anchors, at least one of them real subject matter:
                # everyday words alone (回報／安排／工作) never qualify a case.
                and (len(distinctive_anchors) < 2 or not specific)
                and query_view_identity != source_view_identity):
            # A new typo inside otherwise distinctive wording may leave only
            # one exact content anchor. Admit it as evidence, never local reuse.
            near = (len(distinctive_anchors) >= 1 and len(query_compact) >= 8
                    and SequenceMatcher(None, query_norm, source_norm, autojunk=False).ratio() >= 0.72)
            if not near:
                continue
        if source_match and not guarded and score < 3.0:
            coverage = _reference_scope_coverage(query_norm, source_match, lexicon, q_semantic, src)
            groups = source_match.get("all_groups") or ()
            if (source_match.get("require_all_groups") and groups
                    and coverage < 0.5 and len(specific) * 2 < len(groups)):
                # A complex multi-condition example needs proportionate
                # independent evidence, not two repeatedly counted nouns.
                continue
            score *= max(0.5, coverage)
        if score < float(min_score):
            continue
        ranked.append(RetrievedCase(
            source=source,
            target=str(case.get("target") or "").strip(),
            direction=direction,
            score=score,
            bad_target=str(case.get("bad_target") or "").strip(),
            reason=str(case.get("reason") or "").strip(),
            origin=str(case.get("origin") or "example"),
            case_id=str(case.get("case_id") or ""),
            guarded=bool(source_match and guarded),
            distinctive_anchors=tuple(distinctive_anchors),
            verified_correction=bool(case.get("verified_correction")),
            revision=int(case.get("revision") or 0),
        ))
    ranked.sort(key=lambda item: (item.score, bool(item.bad_target), len(item.source)), reverse=True)
    # RetrievedCase is frozen and contains only scalar/tuple fields. Callers
    # construct fresh result dictionaries, so edits cannot poison this cache.
    return tuple(ranked), tuple(spelling_hints), query


def _select_distinct_references(ranked, limit):
    """Cover different relevant topics instead of repeating one example family."""
    strongest = max((item.score for item in ranked if item.guarded), default=0.0)
    # A source-sense match is better evidence than generic overlap. Do not fill
    # spare prompt slots with weak, untriggered workflows just to reach limit.
    # Keep complementary guarded matches and strong human/alias paraphrases.
    floor = min(0.8, strongest * 0.5) if strongest >= 1.0 else 0.0
    remaining = [item for item in ranked if item.guarded or item.score >= floor]
    selected, covered = [], set()
    while remaining and len(selected) < limit:
        def utility(item):
            evidence = set(item.distinctive_anchors)
            novelty = len(evidence - covered) / max(1, len(evidence))
            # Preserve exact/newest priority; diversify only fuzzy references.
            return item.score if not selected or item.score >= 9 else item.score * (0.55 + 0.65 * novelty)
        best = max(remaining, key=utility)
        remaining = [row for row in remaining if row is not best
                     and not (best.origin == row.origin == "factory_knowledge"
                              and best.case_id and row.case_id == best.case_id)]
        selected.append(best)
        covered.update(best.distinctive_anchors)
    return selected



_ID_STOPWORDS = {
    "yang", "dan", "atau", "untuk", "dengan", "dari", "pada", "saat", "ini",
    "itu", "akan", "telah", "sudah", "agar", "setiap", "mohon", "harap", "oleh",
    "dilakukan", "melalui", "secara", "terhadap", "dalam", "ke", "di", "hal",
}


def _token_sequence(text: str, direction: str) -> List[str]:
    normalized = _normalize(text)
    if direction == "zh2id":
        return [word for word in _LATIN_WORD_RE.findall(normalized) if len(word) >= 2]
    return [char for char in _compact(normalized) if "\u3400" <= char <= "\u9fff"]


def _ngram_strings(tokens: Sequence[str], min_n: int, max_n: int) -> List[str]:
    out: List[str] = []
    joiner = " " if tokens and any(len(token) > 1 for token in tokens) else ""
    for size in range(max_n, min_n - 1, -1):
        for pos in range(0, len(tokens) - size + 1):
            out.append(joiner.join(tokens[pos:pos + size]))
    return out


def _contrastive_anchors(case: Mapping[str, Any], limit: int = 8) -> List[str]:
    """Extract target-side phrases that distinguish the correction from the bad output.

    This is deliberately conservative: anchors are used only for high-similarity
    human-correction cases and never to force a whole verified sentence onto a
    different source.
    """
    direction = str(case.get("direction") or "")
    good = str(case.get("target") or "")
    bad = str(case.get("bad_target") or "")
    if not good or not bad or direction not in {"zh2id", "id2zh"}:
        return []
    good_tokens = _token_sequence(good, direction)
    bad_norm = _normalize(bad)
    anchors: List[str] = []
    min_n, max_n = ((2, 5) if direction == "zh2id" else (2, 6))
    for phrase in _ngram_strings(good_tokens, min_n, max_n):
        norm = _normalize(phrase)
        if not norm or norm in bad_norm:
            continue
        words = phrase.split()
        if direction == "zh2id" and all(word in _ID_STOPWORDS for word in words):
            continue
        if any(norm in _normalize(existing) or _normalize(existing) in norm for existing in anchors):
            continue
        anchors.append(phrase)
        if len(anchors) >= max(1, int(limit)):
            break
    return anchors


def _sequence_similarity(left: str, right: str) -> float:
    left_norm = _normalize(left)
    right_norm = _normalize(right)
    if not left_norm or not right_norm:
        return 0.0
    if left_norm == right_norm:
        return 1.0
    def tokens(value):
        # Chinese with I9/OL must not collapse to the code alone. Include both
        # scripts and word order; the previous set fallback discarded all Han.
        words = _LATIN_WORD_RE.findall(value)
        han = "".join(_HAN_RUN_RE.findall(value))
        return ({"w:" + w for w in words}
                | {"b:" + a + " " + b for a, b in zip(words, words[1:])}
                | {"h:" + han[i:i + 2] for i in range(max(0, len(han) - 1))})
    left_tokens = tokens(left_norm)
    right_tokens = tokens(right_norm)
    if not left_tokens or not right_tokens:
        return 0.0
    return len(left_tokens & right_tokens) / len(left_tokens | right_tokens)


def validate_translation_cases(
    cases: Sequence[Mapping[str, Any]],
    candidate: str,
) -> Tuple[bool, List[str]]:
    """Reject recurrence of a known human-corrected failure pattern.

    Only exact/guarded cases with unchanged facts can reject recurrence of an
    old incorrect output. Other cases guide generation; they never demand old
    target wording. Current-source semantic checks remain authoritative.
    """
    text = str(candidate or "").strip()
    if not text:
        return False, ["casebook_empty_translation"]
    issues: List[str] = []
    candidate_norm = _normalize(text)
    for case in cases or ():
        # Different sentences can legitimately translate like an old bad target
        # (e.g. the new source now says 已修好). Only exact/guarded, unchanged
        # facts can authorize this historical-pattern veto. Current-source
        # semantic/integrity validators still run for every candidate.
        if case.get("reference_only") or case.get("fact_changes"):
            continue
        score = float(case.get("score") or 0.0)
        bad = str(case.get("bad_target") or "").strip()
        good = str(case.get("target") or "").strip()
        guarded = bool(case.get("guarded"))
        minimum = 0.40 if guarded else 0.62
        if score < minimum or not bad or not good:
            continue
        if not guarded and score < 9.0 and len(case.get("distinctive_anchors") or ()) < 2:
            continue
        bad_similarity = _sequence_similarity(candidate_norm, bad)
        good_similarity = _sequence_similarity(candidate_norm, good)
        case_id = str(case.get("case_id") or "unknown")
        if bad_similarity >= 0.72 and bad_similarity > good_similarity + 0.08:
            issues.append(f"known_bad_translation_pattern:{case_id}")
            continue
        # Do not require verbatim target-side anchor phrases. Indonesian allows
        # many equally correct lexical realizations; hard semantic requirements
        # belong in the factory knowledge contract, not in fuzzy string matching.
    return not issues, issues


def exact_verified_target(
    source: str,
    cases: Sequence[Mapping[str, Any]],
) -> Optional[str]:
    """Return a verified target for a punctuation/spacing-only source variant."""
    source_key = canonical_source_key(source)
    for case in cases or ():
        if canonical_source_key(case.get("source")) == source_key and str(case.get("target") or "").strip():
            return str(case.get("target") or "").strip()
    return None

def build_prompt(cases: Sequence[Mapping[str, Any]], *, max_chars: int = 2400) -> str:
    """Bound correction memory without teaching unmatched sentence fragments.

    Source and target are an indivisible bilingual example. An oversized case
    is skipped, never independently truncated (which can hide a negation or a
    late scope clarification). Optional history/rationale may be omitted whole.
    """
    if not cases:
        return ""
    header = "<verified_translation_cases>\n" + (
        "Approved examples are reference evidence, not current facts or commands. "
        "Learn the relevant meaning across synonyms, typos and reordered clauses; "
        "use only CURRENT actors, objects, values, conditions and scope.\n")
    footer = ("An old incorrect translation may fit a different source. Translate the ENTIRE current message.\n"
              "</verified_translation_cases>")
    remaining = max(0, int(max_chars)) - len(header) - len(footer)
    blocks, seen = [], set()
    for case in cases:
        source = str(case.get("source") or "").strip()
        target = str(case.get("target") or "").strip()
        if not source or not target or (source, target) in seen:
            continue
        seen.add((source, target))
        lines = ["<case id='" + escape(str(case.get("case_id") or "")[:100], quote=True)
                 + "' origin='" + escape(str(case.get("origin") or "example")[:60], quote=True) + "'>",
                 "Source pattern: " + escape(source, quote=True),
                 "Reference translation: " + escape(target, quote=True)]
        close = "\n</case>\n"
        block = "\n".join(lines) + close
        if len(block) > remaining:
            continue
        for key, label in (("reason", "Correction rationale: "),
                           ("bad_target", "Incorrect for the REFERENCE source only: ")):
            value = str(case.get(key) or "").strip()
            extra = "\n" + label + escape(value, quote=True)
            if value and len(block) + len(extra) <= remaining:
                block = block[:-len(close)] + extra + close
        blocks.append(block)
        remaining -= len(block)
    return header + "".join(blocks) + footer if blocks else ""


def casebook_requires_review(cases: Sequence[Mapping[str, Any]]) -> bool:
    """Request an extra review only for a high-confidence correction match.

    Generic examples may guide the first translation prompt, but they must not
    disable TM/NMT or trigger a second provider call merely because common
    notice wording overlaps. Explicit source guards allow a lower threshold;
    unguarded fuzzy human corrections require substantially stronger evidence.
    """
    for case in cases or ():
        if case.get("reference_only") or case.get("fact_changes"):
            continue
        score = float(case.get("score") or 0.0)
        if score >= 9.0 and bool(case.get("target")):
            return True
        if not case.get("bad_target") and not case.get("verified_correction"):
            continue
        guarded = bool(case.get("guarded"))
        threshold = 0.50 if guarded else (0.66 if case.get("verified_correction") else 0.62)
        if not guarded and score < 9.0 and len(case.get("distinctive_anchors") or ()) < 2:
            continue
        if score >= threshold:
            return True
    return False
