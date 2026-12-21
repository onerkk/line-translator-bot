"""Authoritative ERP catalog and source-owned station-number relationships.

The existing equipment, station names, departments and aliases live in one
editable asset. Retrieval is local and sends only relevant rows to the provider.
Number identity alone never licenses a station: units, specifications and
explicit quantity fields win over operational station syntax. This module
does not translate or replace complete sentences.
"""
from __future__ import annotations

from collections import Counter
from functools import lru_cache
import hashlib
import json
from pathlib import Path
import re
import unicodedata

import conversation_context
import translation_mentions

BUILD_ID = "2026-11-19.1-evidence-bound-numbers"
_PATH = Path(__file__).with_name("factory_station_data.json")


@lru_cache(maxsize=4)
def _read(path, stamp, size):
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if data.get("schema_version") != 1:
        raise ValueError("Unsupported factory station catalog schema")
    for section in ("departments", "names", "equipment"):
        if not isinstance(data.get(section), dict) or not data[section]:
            raise ValueError("Missing factory station catalog: " + section)
    for name, row in data["names"].items():
        if not name or not row.get("id") or not row.get("dept"):
            raise ValueError("Invalid station row: " + name)
        if row.get("no") is not None and not isinstance(row["no"], int):
            raise ValueError("Invalid station number: " + name)
    for code, row in data["equipment"].items():
        if not code or not all(row.get(key) for key in ("station", "zh", "id")):
            raise ValueError("Invalid equipment row: " + code)
    for rule in data.get("aliases", ()):
        if rule.get("canonical_zh") not in data["names"]:
            raise ValueError("Alias has no catalog station")
        for pattern in rule.get("patterns", ()):
            re.compile(pattern)
    for code, row in data.get("equipment_ambiguities", {}).items():
        if code not in data["equipment"] or len(row.get("stations", ())) < 2:
            raise ValueError("Invalid shared equipment-code ambiguity: " + code)
    return data


def catalog():
    stat = _PATH.stat()
    return _read(str(_PATH), stat.st_mtime_ns, stat.st_size)


@lru_cache(maxsize=4)
def _fingerprint(path, stamp, size):
    raw = json.dumps(_read(path, stamp, size), ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256((BUILD_ID + raw).encode()).hexdigest()


def fingerprint():
    stat = _PATH.stat()
    return _fingerprint(str(_PATH), stat.st_mtime_ns, stat.st_size)


STATION_DEPARTMENTS = catalog()["departments"]
STATION_NAMES = catalog()["names"]
STATION_CODES = catalog()["equipment"]
FACTORY_STATION_ALIAS_RULES = tuple(catalog().get("aliases", ()))

_NUMBER = re.compile(r"(?<![A-Za-z0-9_.])\d+(?![A-Za-z0-9_]|\.\d)")
_UNITS = re.compile(
    r"^\s*(?:支|件|把|捆|台|個|个|頂|顶|人|箱|包|袋|批|噸|吨|公斤|公克|米|公分|毫米|秒|分(?:鐘|钟)?|小時|小时|天|度|%|℃|"
    r"(?:buah|batang|potong|bungkus|bundel|bendel|ikat|ikatan|unit|pcs|orang|ton|kg|g|t|gr(?:am)?|mm|cm|m|meter|menit|detik|jam|hari|rpm)\b)", re.I)
_QUANTITY_LABEL = re.compile(
    r"(?:數量|数量|總數|总数|重量|長度|长度|直徑|直径|速度|金額|金额)\s*(?:為|为|是|[:：=])?\s*$|"
    r"\b(?:jumlah|sebanyak|sejumlah|berjumlah|berat|panjang|diameter|kecepatan|harga)"
    r"(?:\s+(?:barang|material|produk|adalah|sebanyak|sebesar))?\s*[:=]?\s*$", re.I)
_SPEC = re.compile(r"[#＃]\s*\d+(?:\s*[×xX*]\s*\d+)*")
_CLAUSE = re.compile(r"[。！？!?;；\n]|(?<!\d)\.(?=\s|$)")
_VERBS = {
    "zh": {
        "reject": r"拒收|退件|退料|拒絕|拒绝|退回",
        "inspect": r"檢驗|检验|檢查|检查|驗收|验收|不驗|不验",
        "release": r"放行|過帳|过账",
    },
    "id": {
        "reject": r"\b(?:di\s*tolak|ditolak|menolak|tolak|penolakan)\b",
        "inspect": r"\b(?:di\s*periksa|diperiksa|memeriksa|periksa|pemeriksaan|inspeksi|mengecek|dicek)\b",
        "release": r"\b(?:di-?release|me-?release|release|rilis|dirilis|merilis|posting)\b",
    },
}
_STOCK_PROCESS_ID = r"(?:polishing|pemolesan|packing|packaging|pengemasan)"
_STATION_ID = (r"(?:(?:pihak|tim|petugas)\s+)?(?:(?:stasiun|station|pos|bagian)"
               rf"(?:\s+(?:inspeksi|pemeriksaan|peeling|grinding|{_STOCK_PROCESS_ID}))?\s*)?")
_STOCK_LABEL_ZH = re.compile(r"\s*(?:站\s*)?([拋抛]光|包[裝装])(?:站|(?=\s*的?\s*(?:[庫库]存|缺料|[物材]料不足)))")
_STOCK_LABEL_ID = re.compile(rf"\b(?:stasiun|station|pos|bagian|di)\s+({_STOCK_PROCESS_ID})\s*$", re.I)
_STOCK_ALIAS_ID = re.compile(rf"\s*\(\s*({_STOCK_PROCESS_ID})\s*\)", re.I)
_HOLD_TOKEN = r"HOLD(?![A-Za-z0-9_+/%×-]|[.:][A-Za-z0-9])"
_HOLD_BY_ZH = re.compile(
    r"被[ \t]*(?P<code>\d+)(?:[ \t]*(?:[檢检][驗验]|品管)?站)?(?:[ \t]*(?:那[邊边]|的人))?"
    r"(?:[ \t]*(?:判[為为]?|打成|[標标]成))?[ \t]*" + _HOLD_TOKEN, re.I)
_HOLD_BY_ID = re.compile(
    r"\b(?:di[- ]?HOLD|diberi\s+status\s+HOLD)\s+oleh\s+" + _STATION_ID + r"$", re.I)
_HOLD_ACTIVE_ID = re.compile(
    r"\s+(?:(?:sudah|telah|akan|masih|sering|terus(?:-menerus)?|berkali-kali|berulang\s+kali)\s+)*"
    r"(?:me(?:ng)?[- ]?|(?:memberi(?:kan)?|menetapkan)\s+status\s+)" + _HOLD_TOKEN, re.I)
_UPPERCASE_HOLD = re.compile(r"\b(?:DI|ME|MENG)-(?P<status>HOLD)\b")
_OTHER_ID_LABEL = re.compile(
    r"(?:工單|工单|訂單|订单|料號|料号|爐號|炉号|批號|批号|型號|型号|規格|规格)\s*[:：#]?\s*$|"
    r"\b(?:work\s*order|order|wo|heat|batch|jenis|tipe|type|model|kode\s+(?:material|produk))\s*(?:no\.?\s*)?[:#]?\s*$", re.I)


def _lang(lang):
    return "zh" if str(lang).lower().startswith("zh") else "id" if str(lang).lower().startswith("id") else str(lang)


def _prose(text, *, normalize=True):
    value = str(text or "")
    if normalize:
        value = unicodedata.normalize("NFKC", value)
    spans = list(translation_mentions.mention_spans(value))
    for span in reversed(spans):
        start, end = span[:2]
        value = value[:start] + " " * (end - start) + value[end:]
    return re.sub(r"https?://\S+|__[A-Z0-9_]+__|[「『\"“][^」』\"”\n]*[」』\"”]",
                  lambda match: " " * len(match.group()), value)


_BA_OBJECT = re.compile(
    r"(?:[這这那此該该](?:些|幾|几|批|捆|個|个|[一二兩两三四五六七八九十\d])"
    r"|(?:[這这那]?\s*(?:[一二兩两三四五六七八九十百幾几]+|\d+)\s*[捆把支條条根件批箱包台])"
    r"|它[們们]?(?:都|也|全|先|就|要|$))")
_BA_MARKER = re.compile(r"\s*把\s*")
_BA_COUNT_CUE = re.compile(
    r"(?:[總总]共|[總总合]計|[总總]數|[总總]数|數量|数量|一共|只有|還有|还有|剩下?|共|"
    r"各有|[约約有領领收]|[這这那每第])\s*(?:為|为|是|[:：=])?\s*$")
_STATION_NUMBERS = frozenset(str(row["no"]) for row in STATION_NAMES.values() if row["no"] is not None) | frozenset(
    str(row["station"]) for row in STATION_CODES.values())


def is_station_code(code):
    """Membership alone is insufficient without station syntax in the caller."""
    stat = _PATH.stat()
    return str(code) in _number_index(str(_PATH), stat.st_mtime_ns, stat.st_size)


def hold_actor_spans(text, *, prose=None):
    """Station-number spans, including the unspaced passive 被480HOLD.

    A catalog number or HOLD suffix alone cannot split a product code. Keep
    offsets relative to the caller's text, even after full-width punctuation.
    """
    if "被" not in text or "hold" not in text.lower():
        return set()
    if prose is None:
        prose = _prose(text, normalize=False)
    return {m.span("code") for m in _HOLD_BY_ZH.finditer(text)
            if prose[m.start():m.end()] == m.group()
            and is_station_code(unicodedata.normalize("NFKC", m["code"]))}


def separate_hold_tokens(text):
    """A lexical view for counting identifiers, never the displayed source."""
    for _, end in sorted(hold_actor_spans(text), reverse=True):
        if text[end:end + 4].lower() == "hold":
            text = text[:end] + " " + text[end:]
    return text


def hold_immutable_spans(text):
    """Isolate the number in 被480HOLD or the status in DI-HOLD OLEH 480."""
    spans = hold_actor_spans(text)
    if not _UPPERCASE_HOLD.search(text):
        return spans
    for fact in station_facts(text, "id"):
        start, end = fact["start"], fact["end"]
        if fact["event"] != "hold" or text[start:end] != fact["code"]:
            continue
        verb = _HOLD_BY_ID.search(text, max(0, start - 70), start) or _HOLD_ACTIVE_ID.match(text, end)
        if verb and (match := _UPPERCASE_HOLD.search(text, *verb.span())):
            spans.add(match.span("status"))
    return spans


def is_packing_station_suffix(text, start, end):
    """490包裝站 is a station label. 490包, 490包裝袋 and count fields are not."""
    before = text[max(0, start - 48):start]
    label = re.match(r"\s*包[裝装]站", text[end:])
    release = (re.search(r"放行(?:[資资]料)?(?:到|至|給|给)\s*$", before)
               and re.match(r"\s*包[裝装](?=$|[，,。.!！?？\s])", text[end:]))
    return bool((label or release) and is_station_code(text[start:end])
                and not (_QUANTITY_LABEL.search(before) or _OTHER_ID_LABEL.search(before)
                         or re.search(r"(?:[總总]共|[總总合]計|[數数]量|一共|共|剩下?|[約约])\s*$", before)))


def ba_antecedent(source):
    """Use only the selected original, never a translation or another thread."""
    if "把" not in str(source) or not re.search(r"\d\s*把", str(source)):
        return ""
    snapshot = conversation_context.current_for(source) or {}
    turns = snapshot.get("entries") or []
    previous = str(turns[-1]["text"]) if turns else ""
    return "" if re.search(r"[?？]|不是|並非|并非|還是|还是|\b(?:bukan|atau)\b", previous, re.I) else previous


def number_ba_role(text, start, end, antecedent=""):
    """Classify one number immediately before 把 from evidence at that occurrence."""
    marker = _BA_MARKER.match(text, end)
    if not marker:
        return ""
    number = text[start:end]
    before = text[max(0, start - 32):start]
    if re.search(r"[A-Za-z0-9_#×Ø]$", before):
        return "embedded"
    if _BA_COUNT_CUE.search(before):
        return "count"
    # Independent quantity inside the object survives arbitrary relative clauses.
    # A list/conjunction cannot transfer that quantity to the preceding number.
    clause = re.split(r"[，,。；;、！？!?\n]|以及|另外|加上|還有|还有",
                      text[marker.end():], maxsplit=1)[0].strip()
    object_phrase = re.split(r"[與与和跟]", clause, maxsplit=1)[0]
    if _BA_OBJECT.match(clause) or any(
        _BA_OBJECT.match(object_phrase, modifier.end()) for modifier in re.finditer(r"的\s*", object_phrase)
    ):
        return "actor"
    if not number.isdecimal():
        return "count"
    code = re.escape(number)
    if re.search(r"(?:站號|站号|站別|站别|站)\s*$", before):
        return "actor"
    if antecedent:
        station = re.search(rf"(?<![\w.])(?:stasiun|station|pos|orang)\s+{code}(?!\d)"
                            rf"|(?<![\d.]){code}\s*(?:站|的人|那邊|那边)", antecedent, re.I)
        count = re.search(rf"(?<!\d){code}\s*(?:捆|bundel\b|ikat\b)|"
                          rf"(?:共|數量|数量)\s*{code}\s*把", antecedent, re.I)
        if station and not count:
            return "actor"
        if count and not station:
            return "count"
    # A catalog number alone cannot establish either a station or a bundle count.
    if (number in _STATION_NUMBERS or len(number) >= 2) and clause and not re.match(r"^(?:都|共|各|半)", clause):
        return "unresolved"
    return "count"


def _is_value(text, start, end, antecedent=""):
    before, after = text[max(0, start-48):start], text[end:end+32]
    if "包" in after and is_packing_station_suffix(text, start, end):
        return False
    ba_role = number_ba_role(text, start, end, antecedent) if "把" in after else ""
    if ba_role in ("actor", "unresolved") and not _OTHER_ID_LABEL.search(before):
        return False
    return bool(_UNITS.search(after) or _QUANTITY_LABEL.search(before) or
                _OTHER_ID_LABEL.search(before) or
                re.search(r"[#×xX*ØøΦφ]\s*$", before) or
                re.match(r"\s*(?:[×xX*/:]|[-/]\s*\d)", after) or
                re.search(r"\d\s*[/:-]\s*$", before))


def _role(text, start, end, lang, antecedent=""):
    # Local punctuation bounds prevent another sentence's action owning a code.
    left = _CLAUSE.split(text[:start])[-1][-70:]
    right = _CLAUSE.split(text[end:])[0][:70]
    if lang == "zh":
        if number_ba_role(text, start, end, antecedent) == "actor":
            predicate = re.split(r"[，,、]", right, maxsplit=1)[0].rsplit("的", 1)[-1]
            if re.search(r"(?:判[為为]?|打成|[標标]成)\s*" + _HOLD_TOKEN, predicate, re.I):
                return "actor", "hold"
            for event, verb in _VERBS[lang].items():
                if re.search(verb, predicate):
                    return "actor", event
            return "identifier", ""
        if (not re.search(r"(?:向|跟|給|给|請示)\s*$", left) and
                re.match(r"\s*(?:(?:[檢检][驗验]|品管)?站)?\s*(?:那[邊边]|的人)?"
                         r"(?:可能|[會会]|已[經经]?|不|[沒没])*(?:提|通|上)[報报]", right)):
            return "actor", "report"
        if re.search(r"(?:向|給|给|送(?:到|去|至|往)?|移至|轉(?:到|至)|轉交|转交|交(?:到|給|给)|放行(?:資料|资料)?(?:到|至))\s*$", left):
            return "destination", ""
        if re.search(r"(?:在|位於|位于)\s*$", left):
            return "location", ""
        for event, verb in _VERBS[lang].items():
            # 被480拒收; 480檢驗站拒收; 480都不驗.
            if re.match(r"\s*(?:(?:檢驗|检验|檢查|检查|品管|研磨|拋光|抛光|削皮)?站)?"
                        r"\s*(?:那邊|那边|都|已|還|还|不|未|沒|没|沒有|没有|尚未|先|優先|优先|要|會|会)*\s*(?:" + verb + r")", right):
                return "actor", event
        if re.search(r"(?:站(?:別|别|號|号)?|檢驗站|检验站)\s*$", left) or re.match(r"\s*(?:(?:檢驗|检验)?站)", right):
            return "identifier", ""
        if is_packing_station_suffix(text, start, end):
            return "identifier", ""
        # 2026-10-29: chat drops 站 after a catalog code ("452的料麻煩安排生產",
        # parallel to "在422站料"). Code + 的 + material noun is the material
        # sitting at that station; quantities never reach here (_is_value).
        if (re.match(r"\s*的\s*(?:料|材料|貨|货|成品|棒材|東西|东西|那批|這批|这批)", right)
                and not re.search(r"(?:總共|总共|總計|总计|一共|共|大約|大约|約|约|剩下?|還有|还有|超過|超过|不到)\s*$", left)):
            return "location", ""
    elif lang == "id":
        if _HOLD_BY_ID.search(left):
            # Do not extract 480 from 480,5 or a hyphenated product code.
            if re.match(r",\d|[-+.][A-Za-z0-9]|\s+\d+/\d", right):
                return "", ""
            return "actor", "hold"
        if (re.search(r"\bdi\s*laporkan\s+(?:oleh\s+)?" + _STATION_ID + r"$", left, re.I)
                or re.match(r"\s+(?:(?:bisa|mungkin|dapat|akan|sudah|telah|tidak|belum)\s+)*melaporkan(?:nya)?\b", right, re.I)):
            return "actor", "report"
        if re.search(r"\b(?:ke|kepada|untuk)\s+" + _STATION_ID + r"$", left, re.I):
            return "destination", ""
        if re.search(r"\b(?:di|pada|dari)\s+" + _STATION_ID + r"$", left, re.I):
            return "location", ""
        if _HOLD_ACTIVE_ID.match(right):
            return "actor", "hold"
        for event, verb in _VERBS[lang].items():
            if re.match(r"\s*(?:(?:sudah|telah|belum|tidak|tak|tdk|blm|akan|masih|semua|melakukan)\s+)*(?:" + verb + r")", right, re.I):
                return "actor", event
            # Chat often splits the passive prefix (di tolak) and omits oleh.
            passive = {"reject": r"\bdi\s*tolak\b", "inspect": r"\b(?:di\s*periksa|dicek)\b"}.get(event)
            if passive and re.search(
                    r"(?:" + passive + r")\s+(?:oleh\s+)?" + _STATION_ID + r"$", left, re.I):
                return "actor", event
        if re.search(r"\boleh\s+" + _STATION_ID + r"$", left, re.I):
            return "actor", ""
        if re.search(r"\b(?:stasiun|station|pos)\s+(?:inspeksi\s+|pemeriksaan\s+|packing\s+)?$", left, re.I):
            return "identifier", ""
        if re.search(r"\b(?:pihak|orang|petugas|operator|tim)\s+$", left, re.I) or re.match(
                r"^\s+(?:sudah|telah|belum|akan|harus|sedang)\b", right, re.I):
            return "identifier", ""
    return "", ""


def _stock_station_label(text, start, end, lang):
    """Bind an explicit process to this occurrence, not every use of its number."""
    before, after = text[max(0, start - 48):start], text[end:end + 32]
    if lang == "zh":
        label = _STOCK_LABEL_ZH.match(after)
        if not label or _BA_COUNT_CUE.search(before):
            return ""
        return "packing" if label[1].startswith("包") else "polishing"
    label = _STOCK_LABEL_ID.search(before)
    if not label and re.search(r"\b(?:stasiun|station|pos|bagian)\s*$", before, re.I):
        label = _STOCK_ALIAS_ID.match(after)
    if not label:
        return ""
    return "packing" if label[1].lower() in ("packing", "packaging", "pengemasan") else "polishing"


@lru_cache(maxsize=4)
def _number_index(path, stamp, size):
    data = _read(path, stamp, size)
    numbers = {}
    for name, row in data["names"].items():
        if row.get("no") is not None:
            numbers.setdefault(str(row["no"]), []).append((name, row))
    # Some ERP numbers are documented only through their equipment rows (420
    # in the existing asset). Do not discard these when no station-name row exists.
    named = set(numbers)
    for row in data["equipment"].values():
        number = str(row["station"])
        if number not in named:
            numbers.setdefault(number, []).append((row["zh"], {"id": row["id"], "dept": ""}))
    return numbers


def station_facts(source, lang):
    """Parse station identities only where syntax, catalog and value type agree."""
    lang = _lang(lang)
    original = unicodedata.normalize("NFKC", str(source or ""))
    text = _prose(original, normalize=False)
    holds = hold_actor_spans(original, prose=text) if lang == "zh" else set()
    if lang not in _VERBS or not (holds or _NUMBER.search(text)):
        return []
    stat = _PATH.stat()
    numbers = _number_index(str(_PATH), stat.st_mtime_ns, stat.st_size)
    facts = []
    antecedent = ba_antecedent(source) if lang == "zh" else ""
    spans = (match.span() for match in _NUMBER.finditer(text))
    if holds:
        spans = sorted(holds.union(spans))
    for start, end in spans:
        code = text[start:end]
        if code not in numbers or _is_value(text, start, end, antecedent):
            continue
        role, event = ("actor", "hold") if (start, end) in holds else _role(text, start, end, lang, antecedent)
        process = _stock_station_label(text, start, end, lang)
        if process and not role:
            role = "identifier"
        if not role:
            continue
        rows = numbers[code]
        facts.append({"code": code, "role": role, "event": event,
                      "names_zh": list(dict.fromkeys(name for name, row in rows)),
                      "names_id": list(dict.fromkeys(row["id"] for name, row in rows)),
                      "departments": list(dict.fromkeys(row["dept"] for name, row in rows)),
                      "start": start, "end": end, "process": process})
    return facts


def _specs(text):
    return Counter(re.sub(r"\s+", "", match.group()).upper().replace("X", "×").replace("*", "×")
                   for match in _SPEC.finditer(unicodedata.normalize("NFKC", str(text or ""))))


def translation_issues(source, candidate, src, tgt):
    src, tgt = _lang(src), _lang(tgt)
    if (src, tgt) not in {("id", "zh"), ("zh", "id")}:
        return []
    issues, observed = [], station_facts(candidate, tgt)
    expected = station_facts(source, src)
    available = list(observed)
    for fact in expected:
        matching = [row for row in available if row["code"] == fact["code"]]
        # A Chinese inventory heading (452拋光庫存) can express the same
        # named site as the Indonesian locative "stok di stasiun polishing 452".
        roles = [row for row in matching if fact["role"] == "identifier" or row["role"] == fact["role"]
                 or (tgt == "zh" and fact["role"] == "location" and row["role"] == "identifier"
                     and fact["process"] and row["process"] == fact["process"])]
        actions = [row for row in roles if not fact["event"] or row["event"] == fact["event"]]
        linked = [row for row in actions if not fact["process"] or not row["process"]
                  or row["process"] == fact["process"]]
        if linked:
            available.remove(linked[0])
            continue
        kind = ("process_changed" if actions else "action_changed" if roles
                else "role_changed" if matching else "identity_missing")
        issues.append("factory_station:" + kind + ":" + fact["code"])
        for match in re.finditer(r"(?<!\d)" + re.escape(fact["code"]) + r"(?!\d)", str(candidate)):
            if _is_value(str(candidate), *match.span()):
                issues.append("factory_station:identifier_as_quantity:" + fact["code"])
    expected_codes = {fact["code"] for fact in expected}
    source_prose = _prose(source)
    for fact in observed:
        if fact["code"] in expected_codes:
            continue
        occurrences = list(re.finditer(r"(?<!\d)" + re.escape(fact["code"]) + r"(?!\d)", source_prose))
        prior = ba_antecedent(source) if src == "zh" else ""
        if occurrences and all(_is_value(source_prose, *match.span(), prior) for match in occurrences):
            issues.append("factory_station:quantity_as_identifier:" + fact["code"])
    missing_specs = _specs(source) - _specs(candidate)
    issues.extend("factory_station:specification_changed:" + spec for spec in missing_specs)
    return list(dict.fromkeys(issues))


def build_prompt(source, src, tgt):
    """Only source-relevant catalog rows, in a compiler-required tagged block."""
    src, tgt = _lang(src), _lang(tgt)
    if (src, tgt) not in {("id", "zh"), ("zh", "id")}:
        return ""
    text, data = _prose(source), catalog()
    rows = []
    for fact in station_facts(source, src):
        rows.append({key: fact[key] for key in ("code", "role", "event", "names_zh", "names_id", "departments")})
    spans = []
    equipment_spans = []
    for code, row in sorted(data["equipment"].items(), key=lambda item: -len(item[0])):
        for match in re.finditer(r"(?<![A-Za-z0-9_])" + re.escape(code) + r"(?![A-Za-z0-9_])", text, re.I):
            if any(match.start() < end and match.end() > start for start, end in equipment_spans):
                continue
            equipment_spans.append(match.span())
            ambiguity = data.get("equipment_ambiguities", {}).get(code)
            if ambiguity:
                rows.append({"equipment": code, "station_options": ambiguity["stations"],
                             "process_requires_context": True})
            else:
                rows.append({"equipment": code, **row})
            break
    for name, row in sorted(data["names"].items(), key=lambda item: -len(item[0])):
        needle = name if src == "zh" else row["id"]
        pattern = re.escape(needle) if src == "zh" else r"(?<![A-Za-z])" + re.escape(needle) + r"(?![A-Za-z])"
        for match in re.finditer(pattern, text, re.I):
            if any(match.start() < end and match.end() > start for start, end in spans):
                continue
            spans.append(match.span())
            rows.append({"name_zh": name, **row,
                         "process_or_station": name in data.get("process_names", ())})
            break
    # Parenthesized catalog abbreviations are searchable identities in either
    # source language (e.g. an English catalog label used in Chinese chat).
    # Actual equipment rows take precedence over a station abbreviation.
    for name, row in data["names"].items():
        for alias in re.findall(r"[（(]([A-Z][A-Z0-9+-]{1,9})[）)]", row["id"]):
            hits = list(re.finditer(r"(?<![A-Za-z0-9_])"+re.escape(alias)+r"(?![A-Za-z0-9_])", text, re.I))
            if hits and not any(a < h.end() and h.start() < b for h in hits for a,b in equipment_spans):
                rows.append({"catalog_abbreviation":alias,"name_zh":name,**row})
    for rule in data.get("aliases", ()):
        if src == "zh" and any(re.search(pattern, text) for pattern in rule["patterns"]):
            rows.append({"alias_zh": rule["canonical_zh"], "id": rule["canonical_id"]})
    department_spans = []
    for name, target in sorted(data["departments"].items(), key=lambda item: -len(item[0])):
        if src != "zh":
            continue
        for match in re.finditer(re.escape(name), text):
            if any(match.start() < end and match.end() > start for start, end in department_spans):
                continue
            department_spans.append(match.span())
            rows.append({"department_zh": name, "id": target})
            break
    specs = list(_specs(source))
    if not rows and not specs:
        return ""
    return ("<factory_station_catalog>\n" + json.dumps({"facts": rows, "specifications": specs},
            ensure_ascii=False, separators=(",", ":")) +
            "\nUse only these source-grounded ERP identities. Keep each number's actor, destination or location "
            "in its own action/clause; a station identifier never supplies a missing quantity. Explicit units "
            "and quantity fields remain quantities. Equipment codes and specifications stay unchanged; never "
            "calculate a specification as a count or station. A process word is a location only with location "
            "syntax; otherwise translate the operation. Completion belongs to its stated action, not a later "
            "data release. Natural target wording may retain just the code when its role is clear. "
            "For process_requires_context equipment, use the explicit source process or confirmed group context; "
            "otherwise keep the machine code without guessing a process. "
            "Do not add a station number to a name-only source.\n</factory_station_catalog>")
