"""Oil on workpieces and switching production to different material.

The affected stock and the replacement have different roles. Only infer
the omitted object of a rewash inside a complete material changeover.
An oil report alone never supplies a remedy, a machine fault or a cleaner.
"""
from __future__ import annotations

from dataclasses import dataclass
import re
import unicodedata

import factory_quantity_semantics as quantities
from translation_mentions import split_message
from translation_request_cache import memoize

BUILD_ID = "2026-12-24.1-material-processing"


@dataclass(frozen=True)
class _Clause:
    text: str
    pattern: str


# Workers sometimes split the passive prefix, the suffix -kan, and the
# possessive -nya across spaces or commas. Limit that tolerance to these words.
_OIL = r"(?:oli|minyak)(?: ?nya)?"
_EXCESS = r"(?:terlalu banyak|kebanyakan)"
_MATERIAL = r"(?P<noun>barang|material|bahan|batang) (?P<which>ini|itu|tersebut)"
_RUN = r"di ?jalan ?kan"
_OILY = re.compile(rf"{_MATERIAL} (?:{_EXCESS} {_OIL}|{_OIL} {_EXCESS}|terlalu berminyak)")
_ON_MATERIAL = re.compile(rf"{_OIL} (?:di|pada) {_MATERIAL} {_EXCESS}")
_DIFFICULT = re.compile(rf" (?:(?:jadi|sehingga|makanya) )?(?:susah|sulit) (?:untuk )?"
                        rf"(?P<process>{_RUN}|di ?proses|di ?produksi)")
_SLIP = _Clause("容易打滑", r"(?:進料時)?(?:很?容易|會|易)打滑")
_FEED = _Clause("很難順利送進機台",
                r"(?:所以|導致|造成)?(?:棒材)?(?:進料(?:很)?困難|(?:(?:很|非常)?難以?|不好|不容易)"
                r"(?:順利)?(?:進料|(?:送進(?:或通過)?|送入|進入|通過|送過)機[台臺器]))")


def _oil_report(body):
    value = re.sub(r"[\s,.;。]+", " ", body.lower())
    match = _OILY.match(value) or _ON_MATERIAL.match(value)
    difficulty = match and _DIFFICULT.fullmatch(value, match.end())
    if not difficulty:
        return ()
    which = "這" if match["which"] == "ini" else "那"
    running = bool(re.fullmatch(_RUN, difficulty["process"]))
    if match["noun"] == "batang":
        material, noun = "支棒材", r"支(?:棒材|棒料)"
    else:
        material = "批棒材" if running else "批料"
        noun = r"(?:批|個)?(?:材料|料件|料|棒材|棒料)"
    excess = _Clause(f"{which}{material}上的油太多",
                     rf"{which}{noun}(?:的)?(?:表面上?|上面?)?(?:的)?"
                     r"(?:(?:沾[了有]?|有)?太多油|油[汙污]?太多|太油)了?")
    # Plant-confirmed reading of oily workpieces that are hard to run.
    # Generic difficulty processing/producing something is weaker evidence.
    if running:
        return excess, _SLIP, _FEED
    action = "生產" if "produksi" in difficulty["process"] else "加工"
    return excess, _Clause(f"很難{action}", rf"(?:所以|導致|造成)?(?:(?:很|非常)?難以?|不好){action}")


_DIGIT = r"[一二兩两三四五六七八九]"
_COUNT = rf"(?:[1-9]\d{{0,2}}|{_DIGIT}?十{_DIGIT}?|{_DIGIT})"
_SEPARATOR = r"[,;。.!]*"
_PLEASE = r"(?:[請请]|麻[煩烦]|[幫帮]忙)"
_ITEM = r"(?:材料|物料|料)"
_ORIGINAL = rf"[這这那][把捆批]{_ITEM}"
_REWASH = r"(?:重(?:新)?(?:清)?洗|再(?:清)?洗一次|再(?:清)?洗一遍)"
_WASH = re.compile(
    rf"(?P<polite>{_PLEASE})?(?:把?(?P<before>{_ORIGINAL}){_SEPARATOR})?"
    rf"{_REWASH}(?P<after>{_ORIGINAL})?{_SEPARATOR}")
_SWITCH = re.compile(
    rf"(?P<polite>{_PLEASE})?(?P<first>先)?(?:(?:更?[換换](?:成|用)?|改用)(?:另(?:外)?)?|用另(?:外)?)"
    rf"(?P<n>{_COUNT})(?P<unit>[把捆批]){_ITEM}(?:[來来])?(?(first)|先)(?P<resume>[繼继][續续])?生[產产]")
_NO_WAIT = re.compile(rf"{_SEPARATOR}(?:不要|[別别]|勿|不得|禁止|不可以?)停[機机]等待?")


def _unit(zh):
    return ("batch", r"(?:batch|lot)") if zh == "批" else ("bundel", r"(?:bundel|bendel|ikat|ikatan)")


def _wash_clause(match):
    original = match["before"] or match["after"]
    if original:
        unit, pattern = _unit(original[1])
        which = "itu" if original[0] == "那" else "ini"
        item = f"{unit} material {which}"
        noun = rf"{pattern} (?:material|bahan) {which}"
    else:
        item, noun = "material itu", r"(?:material|bahan)(?:nya| (?:itu|ini|tersebut))"
    verb = "Tolong cuci" if match["polite"] else "Cuci"
    return _Clause(f"{verb} ulang {item}",
                   rf"(?:(?:tolong|harap|mohon) )?(?:cuci (?:ulang|kembali) {noun}|"
                   rf"cuci {noun} (?:lagi|kembali)|{noun} (?:perlu )?dicuci (?:ulang|lagi))")


def _switch_clause(match, washing):
    value = quantities._parse_zh_integer(match["n"])
    count = quantities._number_words(value) if value <= 10 and not match["n"].isdigit() else str(value)
    unit, unit_pattern = _unit(match["unit"])
    quantity = rf"{quantities._value_pattern(str(value))} {unit_pattern}"
    if value == 1 and unit == "bundel":
        quantity = rf"(?:{quantity}|sebundel)"
    purpose = "melanjutkan produksi" if match["resume"] else "produksi"
    verb = "tolong gunakan" if match["polite"] else "gunakan"
    lead = "Sementara itu, " + verb if washing else verb.capitalize()
    # The numeral belongs to the replacement. A missing 'lain' can send
    # the original bundle straight back into production.
    other = rf"{quantity} (?:material|bahan) (?:yang )?lain(?:nya)?"
    first = r"(?:dulu|terlebih dahulu|lebih dulu)"
    interim = r"(?:(?:sementara itu|untuk sementara|sambil menunggu),? )?" if washing else ""
    return _Clause(f"{lead} dulu {count} {unit} material lain untuk {purpose}",
                   rf"{interim}(?:(?:tolong|harap|mohon) )?(?:gunakan|pakai|beralih ke|ganti dengan) "
                   rf"(?:{first} {other}|{other} {first}) untuk {purpose}")


def _changeover(body):
    value = re.sub(r"\s+", "", body)
    wash = _WASH.match(value)
    if wash and wash["before"] and wash["after"]:
        return ()
    switch = _SWITCH.match(value, wash.end() if wash else 0)
    if not switch:
        return ()
    # No partial rewriting of a different or conditional stop instruction.
    wait = _NO_WAIT.fullmatch(value, switch.end())
    if not wait and switch.end() != len(value):
        return ()
    clauses = [_wash_clause(wash)] if wash else []
    clauses.append(_switch_clause(switch, bool(wash)))
    if wait:
        clauses.append(_Clause("Jangan hentikan mesin untuk menunggu",
                               r"(?:jangan (?:meng)?hentikan mesin|mesin (?:jangan|tidak boleh) dihentikan)"
                               r" (?:hanya )?untuk menunggu"))
    return tuple(clauses)


@memoize
def _frame(source, src, tgt):
    direction = str(src).lower()[:2], str(tgt).lower()[:2]
    if not source or len(source) > 320:
        return None
    if direction == ("id", "zh") and re.search(r"\b(?:susah|sulit)\b", source, re.I):
        parse, sep, end = _oil_report, "，", "。"
    elif direction == ("zh", "id") and "先" in source and "料" in source:
        parse, sep, end = _changeover, ". ", "."
    else:
        return None
    prefix, body, tail = split_message(source)
    if prefix:
        marker = re.match(r"[,，:：]?\s*", body).group()
        prefix, body = prefix + marker, body[len(marker):]
    body = unicodedata.normalize("NFKC", body).strip()
    if body.endswith("!"):
        end = "！" if sep == "，" else "!"
    clauses = parse(re.sub(r"[.!。]$", "", body).rstrip())
    if clauses:
        return prefix, clauses, sep, end, tail
    return None


def direct(source, src, tgt):
    frame = _frame(str(source or ""), src, tgt)
    if not frame:
        return ""
    prefix, clauses, sep, end, tail = frame
    return prefix + sep.join(c.text for c in clauses) + end + tail


def hints(source, src, tgt):
    source = str(source or "")
    frame = _frame(source, src, tgt)
    if frame:
        return ["Keep each material, quantity and action together: " + c.text for c in frame[1]]
    # A longer or conditional message still needs the full translator. Give
    # sense guidance only, never transplant a missing instruction or polarity.
    direction = str(src).lower()[:2], str(tgt).lower()[:2]
    if direction == ("id", "zh") and re.search(r"\b(?:susah|sulit)\b", source, re.I):
        value = re.sub(r"[\s,;]+", " ", source.lower())
        for pattern in (_OILY, _ON_MATERIAL):
            for item in pattern.finditer(value):
                difficulty = _DIFFICULT.match(value, item.end())
                if (difficulty and re.fullmatch(_RUN, difficulty["process"])
                        and re.match(r"\s*(?:[.!?。！？]|$)", value[difficulty.end():])):
                    return ["For excess oil on material that is hard to run, preserve 容易打滑 and "
                            "進料困難. Keep conditions and questions. Do not infer a motor fault or a remedy."]
    if direction == ("zh", "id") and "先" in source and "料" in source:
        value = re.sub(r"\s+", "", source)
        if _SWITCH.search(value):
            return ["Keep the number and unit on the different material used first for production. "
                    "Distinguish it from any material to be rewashed. Preserve conditions, timing and "
                    "the polarity and purpose of any machine stop."]
    return []


def issues(source, candidate, src, tgt):
    frame = _frame(str(source or ""), src, tgt)
    if not frame:
        return []
    prefix, clauses, sep, _, tail = frame
    text = str(candidate or "").strip()
    if not text.startswith(prefix) or not text.endswith(tail):
        return ["material_processing:boundary"]
    body = text[len(prefix):len(text)-len(tail)].strip()
    body = unicodedata.normalize("NFKC", body)
    body = re.sub(r"\s+", "" if sep == "，" else " ", body)
    # Cover the entire candidate in order. A negation in another clause
    # cannot satisfy the stop restriction, nor can an extra command pass.
    pattern = r"\s*[,。.;!]\s*".join(c.pattern for c in clauses)
    if not re.fullmatch(pattern + r"[.!。]?", body, re.I):
        return ["material_processing:oil_report" if sep == "，" else "material_processing:changeover"]
    return []


def repair(source, candidate, src, tgt):
    if candidate and issues(source, candidate, src, tgt):
        return direct(source, src, tgt) or candidate
    return candidate
