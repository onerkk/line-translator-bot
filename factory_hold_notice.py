"""Keep the inspection station as the actor of a HOLD, including in conditionals."""
from __future__ import annotations

import re
import unicodedata
from typing import NamedTuple

from factory_station_catalog import STATION_NAMES, hold_actor_spans

BUILD_ID = "2026-12-22.1-inspection-hold"
_STATION = STATION_NAMES["檢驗站"]
_CODE = str(_STATION["no"])
_LABEL = _STATION["id"].lower()
_REPEAT = re.compile(r"(?:[連连][續续]|接[連连]|一直|一再|反[覆复]|多次|[屢屡]次)$")
_CAUSE = re.compile(r",?(?:就|便)(?:要|得|[應应][該该]?)?去?(?:了解|瞭解|查[明清]?|找出)原因(?=[,。.!;\n]|$)")
_ADJUST = re.compile(r"(?:如果|若)(?:透[過过])?[調调]整(?:能|可以)改善(?:品[質质]|[質质]量),?"
                     r"就(?:[馬马]上|立即|立刻)[調调]整")
_OUTPUT = re.compile(r"(?:不要|[別别])(?:一直|[繼继][續续])大量(?:[產产]出|生[產产])[異异]常(?=[,。.!;\n]|$)")
_REPORT = re.compile(r"(?:如果|若)(?:[沒没](?:[辦办])?法|[無无]法|不能)[處处]理,?(?:就)?(?:要|[請请])?"
                     r"(?:跟我[說说]|告[訴诉]我|通知我|向我[回通][報报])(?:一下)?(?=[,。.!;\n]|$)")

# A complete passive with a terminal, unambiguous station number. A number
# followed by a unit, another actor, or the rest of an identifier is ineligible.
_BY = (r"(?P<label>(?:(?:petugas|tim|pihak) +)?(?:(?:stasiun|pos|bagian) +(?:inspeksi +)?)?)"
       rf"{_CODE}(?=[ \t]*(?:$|[,.;!?，。！？；\n](?!\d)))")
_PASSIVE = re.compile(r"\b(?:di[- ]?HOLD|diberi +status +HOLD) +(?P<role>oleh|ke|kepada) +" + _BY, re.I)
_DISPOSAL = re.compile(
    r"\b(?:di[- ]?(?:scrap|release)|dibuang|dimusnahkan|diberi +status +(?:RELEASE|SCRAP)) +oleh +" + _BY, re.I)
_WRONG_RECIPIENT = re.compile(
    r"\b(?:jika|kalau|apabila) +(?:masalah(?:nya| +ini| +itu)? +)?(?:tidak|tak) +(?:bisa|dapat) +"
    r"(?:ditangani|diatasi|diselesaikan),? +(?:tolong +)?(?:beri +tahu|kabari|laporkan +(?:ke|kepada)) +"
    r"(?:kami|mereka|dia|atasan|supervisor)\b(?=\s*(?:[.!;]|$))", re.I)


class _Notice(NamedTuple):
    repeated: bool
    investigate: bool
    adjust: bool
    output: bool
    report: bool


def _facts(source, src, tgt):
    if not (str(src).lower().startswith("zh") and str(tgt).lower().startswith("id") and "被" in str(source)):
        return None
    text = unicodedata.normalize("NFKC", str(source))
    if text.upper().count("HOLD") != 1 or re.search(
            r"不是|並非|并非|是否|[嗎吗?]|[「『“\"]|[報报][廢废]|RELEASE|SCRAP", text, re.I):
        return None
    # Share the catalog's protected-code and mention boundaries before
    # removing spaces from the Chinese context surrounding the actor.
    spans = hold_actor_spans(text)
    if len(spans) != 1:
        return None
    start, end = next(iter(spans))
    if text[start:end] != _CODE:
        return None
    before = re.sub(r"[ \t]+", "", text[:start]).removesuffix("被")
    repeat = _REPEAT.search(before)
    if repeat:
        before = before[:repeat.start()]
    if re.search(r"(?:[沒没]有?|不[會会]?|未|不要|避免)$", before):
        return None
    tail = re.sub(r"[ \t]+", "", re.split(r"HOLD", text[end:], flags=re.I)[-1])
    condition = repeat or re.search(r"(?:如果|若|假如)$", before)
    return _Notice(bool(repeat), bool(condition and _CAUSE.match(tail)), bool(_ADJUST.search(tail)),
                   bool(_OUTPUT.search(tail)), bool(_REPORT.search(tail)))


def hints(source, src, tgt) -> list[str]:
    facts = _facts(source, src, tgt)
    if not facts:
        return []
    phrase = ("berulang kali " if facts.repeated else "") + f"di-HOLD oleh {_LABEL} {_CODE}"
    if facts.investigate:
        phrase = f"Jika {phrase}, cari tahu penyebabnya"
    lines = [f"被{_CODE} HOLD: {phrase}. Keep HOLD as a status, never infer scrap or a line stop."]
    if facts.adjust:
        lines.append("Keep the condition: if an adjustment can improve quality, make it immediately.")
    if facts.output:
        lines.append("Keep the warning against continuing to produce large quantities of nonconforming products.")
    if facts.report:
        lines.append("If unable to resolve the problem, tell the speaker (beri tahu saya).")
    return lines


def _passive(text):
    if len(re.findall(rf"\b{_CODE}\b", text)) == 1 and text.upper().count("HOLD") == 1:
        return _PASSIVE.search(text)
    return None


def _missing_repeat(facts, text, match):
    # A bare "if held, find out why" omits the trigger. Avoid inferring an
    # omission from other word orders or a frequency placed after the station.
    return bool(facts.repeated and facts.investigate
                and re.search(r"\b(?:jika|kalau|apabila) +$", text[:match.start()], re.I)
                and re.match(r" *, *cari +tahu +penyebabnya *(?:[.!;\n]|$)", text[match.end():], re.I))


def repair(source, candidate, src, tgt) -> str:
    text = str(candidate or "")
    facts = _facts(source, src, tgt)
    match = _passive(text) if facts else None
    if not match:
        return text
    repeat = _missing_repeat(facts, text, match)
    if not match["label"]:
        text = text[:match.start("label")] + _LABEL + " " + text[match.end("label"):]
    if match["role"].lower() != "oleh":
        text = text[:match.start("role")] + "oleh" + text[match.end("role"):]
    if repeat:
        text = text[:match.start()] + "berulang kali " + text[match.start():]
    return text


def issues(source, candidate, src, tgt) -> list[str]:
    text = str(candidate or "")
    facts = _facts(source, src, tgt)
    if not facts:
        return []
    problems = []
    match = _passive(text)
    if match:
        if match["role"].lower() != "oleh":
            problems.append("factory_hold:station_as_destination")
        if facts.repeated and re.search(r"\bhanya +sekali +$", text[:match.start()], re.I):
            problems.append("factory_hold:once_instead_of_repeated")
        if _missing_repeat(facts, text, match):
            problems.append("factory_hold:repeat_missing")
    if "HOLD" not in text.upper() and _DISPOSAL.search(text):
        problems.append("factory_hold:status_changed")
    if facts.report and _WRONG_RECIPIENT.search(text):
        problems.append("factory_hold:recipient_changed")
    return problems
