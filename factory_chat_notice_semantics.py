"""Source-grounded semantics for broadcast notices and short shop-floor replies.

LINE's @All is an addressee, not a participant in the next clause.  A factory
notice can be syntactically terse, and treating this mention as a subject makes
the model invent a conjunction and extra people.  Keep the human's text and a
photographed work order as separate sources of truth: a translation of a chat
question must reproduce the question, even when the speaker misread the form.
"""

from __future__ import annotations

import re
from typing import Any

import factory_chat_wording
import factory_grinding_pass
import factory_hold_notice
import factory_polishing_inventory
import factory_polishing_settings
import factory_quality_relations
import factory_equipment_operator
import factory_material_processing
import factory_monitoring_notice
import factory_notice_roles
import factory_shift_reports
import factory_storage_flow
import factory_warehouse_posting
from translation_request_cache import memoize


# The same modules supply generation hints, local repairs and raw-candidate
# diagnostics. Validation alone must never turn a bad stored candidate into a hit.
_REPORT_RULES = (factory_warehouse_posting, factory_storage_flow, factory_notice_roles,
                 factory_shift_reports, factory_material_processing, factory_monitoring_notice,
                 factory_equipment_operator)
_BASE_RULES = (factory_chat_wording, factory_grinding_pass, factory_quality_relations,
          factory_polishing_settings, factory_polishing_inventory, factory_hold_notice)
_RULES = (*_BASE_RULES, *_REPORT_RULES)
BUILD_ID = tuple(rule.BUILD_ID for rule in _RULES)


_LEADING_BROADCAST = re.compile(r"^\s*@all(?=$|[\s，,。:：!！?？\u3400-\u9fff])", re.I)
_AUDIT_SOURCE = re.compile(r"外(?:部)?稽(?:核)?(?:人員|人员)?|外部(?:稽核|稽查|審核|审核)(?:人員|人员)?")
_AUDIT_ID = re.compile(r"\b(?:auditor|pemeriksa|inspektur)\s+(?:eksternal|dari\s+luar)\b", re.I)
_OTHER_SOURCE = re.compile(r"其他|其它|另外|其餘|其余|額外|额外")
_OTHER_ID = re.compile(r"(?P<subject>\b(?:auditor|pemeriksa|inspektur)\s+(?:eksternal|dari\s+luar))\s+(?:lainnya|yang\s+lain)\b", re.I)
_PEELING_REPORT = re.compile(r"(?:已|已经|已經|已經有|已向|已經向).{0,4}反[應映].{0,3}削皮(?:股)?(?:主管|股長|股长)")
_URGENT_NOTE = re.compile(r"特殊備註|特殊备注")
_URGENT_ORDER = re.compile(r"急[單单]|(?:緊急|紧急)(?:的)?(?:工[單单]|訂單|订单)")
_RING_QUESTION = re.compile(r"(?:為什麼|为什么|怎麼|怎么).{0,24}(?:看成|看作|誤認|误认|讀成|读成).{0,10}(?:不需|不用|不要|不必).{0,3}套[環环]")
_DATE = re.compile(r"(?<!\d)\d{1,2}\s*[/／.-]\s*\d{1,2}(?!\d)")
_REPORT_TODAY = re.compile(r"報表.{0,5}(?:補到|补到|填到|寫到|写到)(?:今(?:天|日))")
_FUTURE_DATE_NEGATION = re.compile(r"(?:不要|不能|不可|別|别|禁止).{0,5}(?:寫|写|填).{0,6}(?:未來|未来)(?:的)?日期")


# Strong sentence boundaries only. Keep decimals and time separators inside
# the source claim, and never carry a mention or a local fact to another turn.
_BOUNDARY = re.compile(r"(?<=[。！!])\s*|(?<=\.)\s+|\n+")


def _sentences(text):
    return [part.strip() for part in _BOUNDARY.split(text.strip()) if part.strip()]


def _report_plan(source, src, tgt):
    # A substring is not a registered source form. Resolve the original clock
    # once on the whole turn and bind it to both the cache key and its use.
    return _plan_with_clock(source, src, tgt, factory_monitoring_notice.source_clock(source))


@memoize
def _plan_with_clock(source, src, tgt, sent_at):
    """Cover the entire turn with the longest independently understood claims.

    One report can span sentences, e.g. a full rack followed by the completed
    placement. Do not split it into two unrelated facts. Limit the search to
    short turns. Unknown content, questions or quotations keep the provider
    path and cannot be dropped by a partial deterministic rewrite.
    """
    if not source or len(source) > 720 or re.search(r'[?？「」“”"]', source):
        return ()
    # Slice the original so an internal full stop is never converted to
    # an extra newline (or vice versa), even in a multi-sentence claim.
    stops = [0, *(m.end() for m in _BOUNDARY.finditer(source) if m.end() < len(source)), len(source)]
    count = len(stops) - 1
    if not 2 <= count <= 8:
        return ()
    plan = []
    pos = 0
    while pos < count:
        for end in range(count, pos, -1):
            chunk = source[stops[pos]:stops[end]].strip()
            for index, rule in enumerate(_REPORT_RULES):
                options = {"sent_at": sent_at} if rule is factory_monitoring_notice else {}
                target = rule.direct(chunk, src, tgt, **options)
                if target:
                    plan.append((index, chunk, target, options))
                    pos = end
                    break
            else:
                continue
            break
        else:
            return ()
    return tuple(plan) if len(plan) > 1 else ()


def capacity_reports(source):
    """Return only capacity spans, leaving other commands visible to audit."""
    if factory_storage_flow.capacity_report(source):
        return (source,)
    return tuple(chunk for i, chunk, _, _ in _report_plan(source, "zh", "id")
                 if _REPORT_RULES[i] is factory_storage_flow and factory_storage_flow.capacity_report(chunk))


def _render(plan, source, tgt):
    sep = "\n" if "\n" in source else "" if tgt.startswith("zh") else " "
    return sep.join(target for _, _, target, _ in plan)


def _plan_issues(plan, candidate, src, tgt):
    """Compare each target span to its own source, never a donor sentence."""
    parts = _sentences(candidate)
    offset, errors = 0, []
    for index, chunk, target, options in plan:
        end = offset + len(_sentences(target))
        span = " ".join(parts[offset:end])
        if not span:
            errors.append("factory_chat_notice:incomplete_report")
            break
        errors.extend(_REPORT_RULES[index].issues(chunk, span, src, tgt, **options))
        offset = end
    if offset != len(parts):
        errors.append("factory_chat_notice:unaligned_reports")
    return errors


def actor_names(source):
    """Source-bound identities only. Never infer a person from the translation."""
    if not source or not re.search(r"(?:[開开]|操作)的|[會会]\s*(?:[進进過过])?[來来]", source):
        return []
    # Reuse the same complete segmentation as validation. Do not exempt
    # names found in a coincidental substring or an unmatched extra clause.
    plan = _report_plan(source, "zh", "id")
    chunks = (chunk for i, chunk, _, _ in plan if _REPORT_RULES[i] in (
        factory_equipment_operator, factory_monitoring_notice)) if plan else (source,)
    names = []
    for chunk in chunks:
        name = (factory_equipment_operator.operator_name(chunk)
                or factory_monitoring_notice.arrival_name(chunk))
        if name:
            names.append(name)
    return names


def direct(source, src, tgt):
    """The same report grammars supply generation, repair and admission."""
    for rule in (factory_chat_wording, *_REPORT_RULES):
        translated = rule.direct(source, src, tgt)
        if translated:
            return translated
    return _render(_report_plan(str(source or ""), src, tgt), source, tgt) if source else ""


def source_facts(source: Any, src_lang: str, tgt_lang: str) -> dict[str, bool]:
    """Extract only claims supported by the current Chinese source text."""
    if not (str(src_lang).lower().startswith("zh") and str(tgt_lang).lower().startswith("id")):
        return {}
    text = str(source or "")
    broadcast = bool(_LEADING_BROADCAST.search(text))
    audit = bool(_AUDIT_SOURCE.search(text))
    return {
        "broadcast": broadcast,
        "external_audit": audit,
        "no_other_auditors": broadcast and audit and not _OTHER_SOURCE.search(text),
        "peeling_supervisor_report": bool(_PEELING_REPORT.search(text)),
        "urgent_special_note": bool(_URGENT_NOTE.search(text) and _URGENT_ORDER.search(text)),
        "urgent_note_ring_question": bool(_URGENT_NOTE.search(text) and _URGENT_ORDER.search(text)
                                          and _RING_QUESTION.search(text)),
        "urgent_note_date": bool(_URGENT_NOTE.search(text) and _URGENT_ORDER.search(text)
                                 and _DATE.search(text)),
        "report_today": bool(_REPORT_TODAY.search(text)),
        "prohibit_future_date": bool(_FUTURE_DATE_NEGATION.search(text)),
    }


def _context_hints(text, src, tgt):
    """For free-form messages, guide the existing single generation only.

    These cues ask the provider to disambiguate. They never authorize a
    direct translation, mutate a candidate or count as a verified fact.
    """
    direction = str(src).lower()[:2], str(tgt).lower()[:2]
    if direction == ("id", "zh"):
        if re.search(r"\b(?:minyak|cairan)\s+pembersih(?:nya)?\s+(?:(?:sudah|belum|hampir|mau|udah)\s+)?(?:habis|tinggal)\b", text, re.I):
            yield ("In plant consumable stock reports, minyak pembersih means 清洗劑. "
                   "Keep almost empty, used up, and still available distinct. Do not apply that term to other oils.")
        if re.search(r"\bdibersihkan\b", text, re.I):
            yield ("Distinguish a passive cleaning report from a request or prohibition. "
                   "Use 清理 for general cleaning. Do not invent a person, machine or washing operation.")
        return
    if direction != ("zh", "id"):
        return
    compact = re.sub(r"[ \t]", "", text)
    if re.search(r"自[動动](?:入|[過过])[帳账]|[帳账]入到|待移出", compact):
        yield ("Bind each computer to its operating state and each bundle count to its own queue. "
               "Separate automatic stock posting and transfers in the system from moving physical bundles. "
               "An ongoing action is a report. A later 看能不能 is a tentative request, not a ban.")
    if re.search(r"(?:優先|优先|先)入[異异]型棒", compact):
        yield ("In shift packing plans, 優先入異型棒 selects what to pack first (batang profil khusus). "
               "Keep any warehouse intake total scoped to the stated day or shift. Explicit 入帳 means recording.")
    if re.search(r"(?:主管|班[長长]|[廠厂][長长]).{0,6}(?:下班|離開|离开)", compact):
        yield ("Separate the person in the time condition from the person receiving the order. "
               "X 還沒下班前 means while X is still on shift. Respect a separately addressed supervisor.")
    if re.search(r"[Ee][CGHIcghi]\d{2}.{0,12}(?:放|滿|满|位子)", compact):
        yield ("Storage codes denote locations, not objects. Distinguish capacity from permission. "
               "Preserve who has already placed material where, as opposed to a plan or a command.")
    if "分流" in compact and re.search(r"削皮|[圓圆][型形棒]|[異异]型", compact):
        yield ("For packing transfers, retain the origin, receiving packing station and purpose. "
               "Distinguish pending packing from completed work, and possible diversion from an order. "
               "Do not recast explicit machining or product references as packing stations.")
    if re.search(r"制服|工作服", compact) and re.search(r"[廠厂][務务]", compact):
        yield ("Uniform service at 廠務 means Bagian Umum Pabrik. Keep the exchange window separate "
               "from the deadline and preserve alternatives such as exchanging or registering a size.")


def build_prompt(source: Any, src_lang: str, tgt_lang: str) -> str:
    facts = source_facts(source, src_lang, tgt_lang)
    plan = _report_plan(str(source or ""), src_lang, tgt_lang)
    lines = [hint for rule in (_BASE_RULES if plan else _RULES) for hint in rule.hints(source, src_lang, tgt_lang)]
    for index, chunk, _, options in plan:
        lines.extend(_REPORT_RULES[index].hints(chunk, src_lang, tgt_lang, **options))
    if not plan:
        lines.extend(_context_hints(str(source or ""), src_lang, tgt_lang))
    if facts.get("broadcast"):
        lines.append("@All is a LINE broadcast addressee. Copy it literally, then start the message; "
                     "do not make @All a participant coordinated with the next noun by dan/and.")
    if facts.get("external_audit"):
        lines.append("外稽人員 means external auditors/personnel; preserve the future site inspection. "
                     "Do not add lainnya/other inspectors without an explicit source word for others.")
    if facts.get("peeling_supervisor_report"):
        lines.append("已反應／已反映削皮主管 reports that the information was already conveyed "
                     "to the supervisor of Bagian Peeling; 削皮 names the factory unit, not an action on skin.")
    if facts.get("urgent_special_note"):
        lines.append("Keep the source's claim about a special note and an urgent work order; "
                     "if a date is written, copy the date. A nearby photo is a different source and must not "
                     "silently change this chat speaker's words.")
    if facts.get("urgent_note_ring_question"):
        lines.append("The no-protective-ring statement is what the speaker says someone read, inside a WHY question. "
                     "Translate as a questioned interpretation, never assert it as the actual instruction. "
                     "套環 means Cincin Pelindung.")
    if facts.get("report_today") or facts.get("prohibit_future_date"):
        lines.append("報表補到今天 asks to bring the report up to today's date; "
                     "不要寫未來日期 forbids dates after today. Preserve both conditions independently.")
    return "<factory_chat_notice>\n" + "\n".join(lines) + "\n</factory_chat_notice>" if lines else ""


def canonicalize(source: Any, candidate: Any, src_lang: str, tgt_lang: str) -> str:
    """Correct recognized shop-floor relations and unsupported @All coordination."""
    result = str(candidate or "")
    if not result.strip():
        return result
    plan = _report_plan(str(source or ""), src_lang, tgt_lang)
    if plan and _plan_issues(plan, result, src_lang, tgt_lang):
        return _render(plan, source, tgt_lang)
    for rule in (_BASE_RULES if plan else _RULES):
        result = rule.repair(source, result, src_lang, tgt_lang)
    facts = source_facts(source, src_lang, tgt_lang)
    if not (facts.get("broadcast") and facts.get("external_audit")):
        return result
    if facts.get("no_other_auditors"):
        result = _OTHER_ID.sub(lambda m: m.group("subject"), result)
    # Only the message-initial mention's immediate auditors are affected. This
    # will not touch a real coordination later in the text or '@All, dan mohon'.
    result = re.sub(
        r"(?P<mention>@all)(?P<sep>\s*(?:[,，:]\s*)?)dan\s+(?=(?:auditor|pemeriksa|inspektur)\s+(?:eksternal|dari\s+luar)\b)",
        lambda m: m.group("mention") + (m.group("sep") if m.group("sep") else " "),
        result,
        count=1,
        flags=re.I,
    )
    return result


def translation_issues(source: Any, candidate: Any, src_lang: str, tgt_lang: str) -> list[str]:
    """Local diagnostics control learning admission; delivery stays available."""
    facts = source_facts(source, src_lang, tgt_lang)
    text = str(candidate or "")
    plan = _report_plan(str(source or ""), src_lang, tgt_lang)
    issues = [issue for rule in (_BASE_RULES if plan else _RULES)
              for issue in rule.issues(source, text, src_lang, tgt_lang)]
    if plan:
        issues.extend(_plan_issues(plan, text, src_lang, tgt_lang))
    if facts.get("external_audit") and not _AUDIT_ID.search(text):
        issues.append("factory_chat_notice:external_auditors_missing")
    if facts.get("no_other_auditors") and _OTHER_ID.search(text):
        issues.append("factory_chat_notice:auditors_unsupported_others")
    if facts.get("broadcast") and facts.get("external_audit") and re.search(
        r"@all\s*(?:[,，:]\s*)?dan\s+(?=(?:auditor|pemeriksa|inspektur)\s+(?:eksternal|dari\s+luar)\b)",
        text, re.I,
    ):
        issues.append("factory_chat_notice:broadcast_treated_as_actor")
    if facts.get("peeling_supervisor_report"):
        if not re.search(r"\b(?:sudah|telah)\b", text, re.I):
            issues.append("factory_chat_notice:report_completion_missing")
        if not re.search(r"\b(?:kepala|atasan|supervisor|pengawas)\b.{0,28}\bpeeling\b", text, re.I):
            issues.append("factory_chat_notice:peeling_supervisor_missing")
    if facts.get("urgent_special_note"):
        if not re.search(r"\b(?:catatan|keterangan)\s+khusus(?:nya)?\b", text, re.I):
            issues.append("factory_chat_notice:special_note_missing")
        if not re.search(r"\b(?:pesanan|order|work\s*order)\b.{0,24}\b(?:mendesak|urgent|urgen)\b|"
                         r"\b(?:mendesak|urgent|urgen)\b.{0,24}\b(?:pesanan|order|work\s*order)\b", text, re.I):
            issues.append("factory_chat_notice:urgent_order_missing")
    if facts.get("urgent_note_date"):
        dates = {re.sub(r"\s+", "", m.group()) for m in _DATE.finditer(str(source))}
        actual = {re.sub(r"\s+", "", m.group()) for m in _DATE.finditer(text)}
        if not dates.intersection(actual):
            issues.append("factory_chat_notice:urgent_order_date_missing")
    if facts.get("urgent_note_ring_question"):
        if not re.search(r"\b(?:mengapa|kenapa|bagaimana\s+bisa)\b", text, re.I):
            issues.append("factory_chat_notice:question_modality_missing")
        if not re.search(r"\b(?:membaca|mengartikan|menafsirkan|memahami|menganggap)(?:nya)?\b", text, re.I):
            issues.append("factory_chat_notice:ring_statement_attribution_missing")
    if facts.get("report_today") and not re.search(r"\b(?:hingga|sampai|termasuk)\s+(?:hari\s+ini|tanggal\s+hari\s+ini)\b", text, re.I):
        issues.append("factory_chat_notice:report_today_cutoff_missing")
    if facts.get("prohibit_future_date") and not re.search(
        r"\b(?:jangan|tidak\s+boleh|dilarang)\b.{0,32}\b(?:tanggal|tarikh)\b.{0,24}\b(?:mendatang|depan|akan\s+datang)\b",
        text, re.I,
    ):
        issues.append("factory_chat_notice:future_date_prohibition_missing")
    return issues
