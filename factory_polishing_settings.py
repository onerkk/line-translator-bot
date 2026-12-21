"""Keep abrasive grade, bar feed speed and downward pressure in separate slots."""
from __future__ import annotations

import re
from dataclasses import dataclass

from translation_mentions import split_message

BUILD_ID = "2026-12-22.1-polishing-settings"
_NUMBERS = "satu dua tiga empat lima enam tujuh delapan sembilan sepuluh".split()
_COUNTS = dict(zip("一二三四五六七八九十", _NUMBERS))
_COUNTS.update({"兩": "dua", "两": "dua"})
_COLORS = {"紅": "merah", "红": "merah", "白": "putih", "黑": "hitam", "黃": "kuning",
           "黄": "kuning", "綠": "hijau", "绿": "hijau", "藍": "biru", "蓝": "biru"}
_WHEEL = re.compile(
    r"(?:請|请)?(?:使用|改用|用)(?P<count>[一二兩两三四五六七八九十]|[1-9]\d?)"
    r"[顆颗個个片只](?:(?P<color>[紅红白黑黃黄綠绿藍蓝])色?)?(?P<grade>[#＃]\d{2,4})[拋抛]光[輪轮]")
_FEED = re.compile(r"(?:請|请)?(?:降生[產产](?:速度)?|(?:降低|調低|调低|放慢)(?:棒材)?(?:進料|进料|通過|通过)速度)")
_NUMBER = r"[0-9]+(?:[.][0-9]+)?"
_PRESSURE = re.compile(r"下[壓压]力(?:設定|设定|設|设|調|调)?(?:為|为|到|在|成|[:：=])?"
                       rf"(?P<setting>{_NUMBER}(?:[～~至到–-]{_NUMBER})?)")
_CUT = re.compile(r"[，,。；;!！\n]+")
_FOREIGN_UNIT = re.compile(r"\s*(?:(?:bar|psi|[km]?pa|kgf?|n|atm|ton|persen)\b|%)", re.I)
_SLOW = "Perlambat laju batang saat melewati mesin"
_DOWN = "Atur tekanan ke bawah pada "


@dataclass(frozen=True)
class Settings:
    count: str
    color: str
    grade: str
    change: bool
    setting: str
    feed: bool
    polite: bool
    pressure_first: bool


def _parse(body):
    """Render only a complete instruction, never a question, exception or measured result."""
    if (len(body) > 260 or not re.search(r"[拋抛]光[輪轮]", body)
            or re.search(r"\d[ \t　]+\d", body)):
        return None
    compact = re.sub(r"[ \t　]", "", body).rstrip("。！!.")
    parts = _CUT.split(compact)
    wheel = _WHEEL.fullmatch(parts[0])
    if not wheel or len(parts) not in (2, 3):
        return None
    feed = any(_FEED.fullmatch(part) for part in parts[1:])
    pressure = next((m for part in parts[1:] if (m := _PRESSURE.fullmatch(part))), None)
    if len(parts) != 1 + int(feed) + int(bool(pressure)):
        return None
    return Settings(wheel["count"], _COLORS.get(wheel["color"], ""), wheel["grade"],
                    "改用" in parts[0], pressure["setting"] if pressure else "", feed,
                    compact.startswith(("請", "请")), bool(_PRESSURE.fullmatch(parts[1])))


def _render(row):
    number = _COUNTS.get(row.count, row.count)
    verb = "Ganti dengan" if row.change else "Gunakan"
    if row.polite:
        verb = "Tolong " + verb.lower()
    wheel = " ".join(filter(None, (verb, number, "roda polishing", row.color, row.grade)))
    commands = [wheel]
    if row.feed and not row.pressure_first:
        commands.append(_SLOW)
    if row.setting:
        commands.append(_DOWN + row.setting.replace("至", "–").replace("到", "–"))
    if row.feed and row.pressure_first:
        commands.append(_SLOW)
    return ". ".join(commands) + "."


def direct(body):
    row = _parse(body)
    return _render(row) if row else ""


def _zh_id(src, tgt):
    return str(src).lower().startswith("zh") and str(tgt).lower().startswith("id")


def hints(source, src, tgt):
    text = str(source or "")
    if (not (_zh_id(src, tgt) and re.search(r"[拋抛]光", text))
            or re.search(r"\d[ \t　]+\d", text)):
        return []
    parts = _CUT.split(re.sub(r"[ \t　]", "", text))
    lines = []
    if any(_FEED.fullmatch(part) for part in parts):
        lines.append("In this polishing instruction 降生產 means perlambat laju batang saat melewati mesin. "
                     "Do not change the output target or polishing wheel RPM.")
    if any(_PRESSURE.fullmatch(part) for part in parts):
        lines.append("下壓力 is the downward pressure setpoint. Use 'atur tekanan ke bawah pada' with the stated value. "
                     "Preserve the range exactly. Do not add units or subtract that value.")
    if lines and re.search(r"[#＃]\s*\d+", text):
        lines.append("Keep the polishing wheel count, color and #grit together, separate from any pressure value.")
    return lines


def _errors(row, candidate):
    target = " ".join(candidate.lower().split())
    number = _COUNTS.get(row.count, row.count)
    digit = str(_NUMBERS.index(number) + 1) if number in _NUMBERS else number
    terms = {number, digit}
    if 1 <= int(digit) <= 10:
        terms.add(_NUMBERS[int(digit) - 1])
    wheel = re.search(r"\b(?:" + "|".join(sorted(terms)) + r") +(?:buah +)?(?:roda|batu) +(?:poles|polishing|pemoles)\b", target)
    if (not wheel or not re.search(re.escape(row.grade) + r"(?!\d)", target)
            or (row.color and not re.search(r"\b" + row.color + r"\b", target))
            or re.search(r"\b(?:jangan|tidak|dilarang)\b", target)):
        yield "wheel_specification"
    if row.feed:
        slowing = re.search(r"\b(?:perlambat|perlahan|lambatkan|turunkan|kurangi|dikurangi|diperlambat|diturunkan)\b", target)
        subject = re.search(r"\b(?:laju|kecepatan) +(?:masuk(?:nya)? +|lewat(?:nya)? +|jalan(?:nya)? +)?"
                            r"(?:umpan|pengumpanan|feed|batang|material|bahan)\b|\bfeed (?:rate|speed)\b", target)
        if (not slowing or not subject or re.search(r"\b(?:rpm|putaran|tingkatkan|naikkan|percepat)\b", target)):
            yield "bar_feed_speed"
    if row.setting:
        endpoints = re.split(r"[～~至到–-]", row.setting)
        pattern = r" *(?:[~～–-]|sampai|hingga) *".join(re.escape(n) for n in endpoints)
        pressure = re.search(r"\btekanan +(?:ke +bawah|turun|vertikal)(?: +(?:pada|ke|di|angka|menjadi|sebesar|antara|adalah))*"
                             r" *[:=]? *" + pattern + r"(?!\d|[.,]\d| *[~～–-] *\d)", target)
        if (not pressure or _FOREIGN_UNIT.match(target[pressure.end():]) or
                re.search(r"\b(?:kurangi|turunkan|naikkan|tambah|tingkatkan) +tekanan\b", target)):
            yield "down_pressure_setting"


def _frame(source, src, tgt):
    text = str(source or "")
    if _zh_id(src, tgt) and len(text) <= 320 and re.search(r"[拋抛]光[輪轮]", text):
        prefix, body, tail = split_message(text)
        row = _parse(body)
        if row:
            return prefix, row, tail
    return None


def _leading_edit(source, candidate, src, tgt):
    """Edit an aligned command prefix only. Preserve any follow-up verbatim."""
    if (not _zh_id(src, tgt) or len(source) > 320 or not re.search(r"[拋抛]光[輪轮]", source)
            or re.search(r"[?？嗎吗]|如果|除非|[否不別别]|改[為为]|[「『“]", source)):
        return None
    _, body, _ = split_message(source)
    parts = _CUT.split(body, maxsplit=3)
    if len(parts) != 4 or not parts[-1].strip() or re.search(r"[輪轮]|[壓压]力|速度|生[產产]", parts[-1]):
        return None
    row = _parse("，".join(parts[:3]))
    if not row or not row.feed or not row.setting or row.pressure_first:
        return None
    # Only the observed defective phrasing with the original value intact.
    # Do not replace numerical parameters, units or unrelated production text.
    match = re.search(r"[,.;] +(?P<bad>(?:kurangi|turunkan) +kecepatan +produksi[,.;] +"
                      r"tekanan +tekan +" + re.escape(row.setting) + r")(?=[,.;]\s+\S)", candidate, re.I)
    if not match or re.search(r"\b(?:jika|kalau|jangan|tidak|bukan)\b", candidate, re.I):
        return None
    if "wheel_specification" in _errors(row, candidate[:match.start()]):
        return None
    replacement = _SLOW + ". " + _DOWN + row.setting
    if candidate[match.start()] == ",":
        replacement = replacement[0].lower() + replacement[1:]
    return candidate[:match.start("bad")] + replacement + candidate[match.end("bad"):]


def issues(source, candidate, src, tgt):
    frame = _frame(source, src, tgt)
    if not frame and _leading_edit(str(source or ""), str(candidate or ""), src, tgt):
        return ["polishing:bar_feed_speed", "polishing:down_pressure_setting"]
    return ["polishing:" + key for key in _errors(frame[1], candidate)] if frame else []


def repair(source, candidate, src, tgt):
    frame = _frame(source, src, tgt)
    if frame and candidate.strip() and any(_errors(frame[1], candidate)):
        prefix, row, tail = frame
        return prefix + _render(row) + tail
    if not frame and candidate:
        return _leading_edit(str(source or ""), candidate, src, tgt) or candidate
    return candidate
