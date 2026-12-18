"""Keep a workpiece, a failed dimensional check and the reporting party distinct.

These rules edit only a local dependency in the candidate. Arrival times,
identifiers, mentions and subsequent instructions are left with the provider.
"""
from __future__ import annotations

import re
from typing import NamedTuple
import unicodedata

from factory_station_catalog import is_station_code

BUILD_ID = "2026-12-18.1-quality-relations"

_BLOCKED = re.compile(
    r"(?<!垂)(?:真?直[線线]?度(?:不良|不好|不合格|不[夠够]|不符合?(?:要求|[規规]格|[標标][準准])?"
    r"|[異异]常|有[問问][題题])?|不[夠够]直)"
    r"[,、]?(?:所以|[導导]致|造成|而)?(?:不能|[無无]法|沒[辦办]法|没办法)(?:[繼继][續续])?(?:生[產产]|加工)")
_REPORT = re.compile(r"(?:提|通|上)[報报]")
_BY = re.compile(r"被(?P<code>[0-9]{2,4})(?P<station>(?:[檢检][驗验]|品管)?站)?(?:那[邊边]|的人)?(?:提|通|上)[報报]")
_PLACEMENT = re.compile(r"(?:[擺摆]放|堆放|放置)(?:方式)?(?:[會会])?影[響响](?:品[質质]|[質质]量)")

# The grammatical subject of 'diproduksi' must not be the measurement itself.
_DIMENSION_AS_PRODUCT = re.compile(
    r"\bkelurusan(?:nya)?(?: +(?P<piece>(?:material|bahan|batang|barang)(?:nya)?(?: +(?:ini|itu|tersebut))?))?"
    r" +tidak +(?:memungkinkan(?: +untuk)?|bisa|dapat) +(?P<still>lagi +)?di(?:produksi|proses)\b"
    r"(?P<location> +di +(?:(?:stasiun|mesin) +)?[A-Z]*[0-9]+\b)?", re.I)
_SHIP = re.compile(r"\bpengiriman +(?P<already>sudah +)?harus +dikejar\b", re.I)
_REPORT_ROLE = re.compile(
    r"\b(?P<verb>dilaporkan) +(?P<role>oleh|ke|kepada) +(?P<prefix>(?:(?:pihak|tim|petugas) +)?"
    r"(?:(?:stasiun|pos|bagian) +(?:inspeksi +)?)?)(?P<code>\d+)\b(?![.,/]\d| +(?:orang|kg|batang|buah|unit)\b)", re.I)


class _Facts(NamedTuple):
    blocked: bool = False
    rush: bool = False
    actor: str = ""
    possible: bool = False
    placement: bool = False


def _facts(source, src, tgt):
    if not (str(src).lower().startswith("zh") and str(tgt).lower().startswith("id")
            and ("直" in str(source) or "被" in str(source))):
        return _Facts()
    text = re.sub(r"[ \t]+", "", unicodedata.normalize("NFKC", str(source or "")))
    # No inference across a correction, a question or two different findings.
    blocked = len(_BLOCKED.findall(text)) == 1 and not re.search(
        r"不是|並非|并非|不代表|不一定|未必|否[認认]|是否|[嗎吗?]|怎[麼么]可能", text)
    rush = blocked and bool(re.search(r"(?<![不沒没])(?<!不用)(?<!不必)(?<!不需)(?<!不要)[趕赶]出[貨货]", text))
    by = _BY.search(text) if len(_REPORT.findall(text)) == 1 else None
    if not by or (not by["station"] and not is_station_code(by["code"])):
        return _Facts(blocked, rush)
    possible = bool(re.search(r"(?<![不沒没])(?<!不是)可能[會会]?$", text[:by.start()]))
    return _Facts(blocked, rush, by["code"], possible, bool(_PLACEMENT.search(text)))


def hints(source, src, tgt) -> list[str]:
    facts = _facts(source, src, tgt)
    lines = []
    if facts.blocked:
        lines.append("直度不良而不能生產: material tidak bisa diproses karena kurang lurus. "
                     "Keep the workpiece as the affected object, not kelurusan. No inferred scrap or line stop.")
    if facts.rush:
        lines.append("趕出貨 = mengejar jadwal pengiriman. Keep arrival time separate from any belated discovery (才發現).")
    if facts.actor:
        lines.append(f"被{facts.actor}提報: pihak stasiun {facts.actor} is the reporter (oleh), not the recipient (kepada). "
                     + ("Keep the possibility (bisa/mungkin)." if facts.possible else "Preserve tense and polarity."))
        if facts.placement:
            lines.append("擺放影響品質 concerns how items are arranged (cara menatanya memengaruhi kualitas).")
    return lines


def _case(match, replacement):
    return replacement[0].upper() + replacement[1:] if match[0][0].isupper() else replacement


def _role(text, actor):
    if actor and len(re.findall(rf"\b{actor}\b", text)) == 1:
        match = _REPORT_ROLE.search(text)
        if match and match["code"] == actor:
            return match
    return None


def repair(source, candidate, src, tgt) -> str:
    text = str(candidate or "")
    facts = _facts(source, src, tgt)
    if facts.blocked:
        def straighten(match):
            subject = match["piece"] or "materialnya"
            return _case(match, f"{subject} tidak bisa {match['still'] or ''}diproses"
                         f"{match['location'] or ''} karena kurang lurus")

        text = _DIMENSION_AS_PRODUCT.sub(straighten, text, count=1)
        if facts.rush:
            text = _SHIP.sub(lambda m: _case(m, f"jadwal pengiriman {m['already'] or ''}mendesak"), text, count=1)
    report = _role(text, facts.actor)
    if report and not re.match(r" +oleh\b", text[report.end():], re.I):
        # Keep an explicit team/inspection label and any existing modal or
        # negation. A bare code needs only a station label, never a guess at a department.
        label = report["prefix"] or "pihak stasiun "
        text = text[:report.start()] + f"{report['verb']} oleh {label}{facts.actor}" + text[report.end():]
        if facts.placement:
            text = re.sub(r"(?<!cara )\bpenempatan(?= +yang +(?:memengaruhi|mempengaruhi) +(?:kualitas|mutu)\b)",
                          lambda m: _case(m, "cara penataan"), text, count=1, flags=re.I)
    return text


def issues(source, candidate, src, tgt) -> list[str]:
    """Flag concrete contradictions, not a missing preferred wording."""
    text = str(candidate or "")
    facts = _facts(source, src, tgt)
    problems = []
    if facts.blocked:
        if _DIMENSION_AS_PRODUCT.search(text):
            problems.append("quality_relation:straightness_as_product")
        if re.search(r"\b(?:material|batang|bahan)(?:nya)?(?: (?:ini|itu|tersebut))? (?:tetap |masih )?"
                     r"(?:bisa|dapat) di(?:proses|produksi) (?:meski(?:pun)?|walau(?:pun)?|karena) "
                     r"(?:kurang lurus|tidak lurus|kelurusan(?:nya)? (?:buruk|tidak sesuai))\b", text, re.I):
            problems.append("quality_relation:processing_polarity")
    report = _role(text, facts.actor)
    if report:
        if report["role"].lower() != "oleh":
            problems.append("quality_relation:report_to_instead_of_by")
        prefix = re.split(r"[.!?;\n]", text[:report.start()])[-1]
        if facts.possible and re.search(r"\b(?:sudah|telah|pasti|tidak akan)\s+$", prefix, re.I) and not re.search(
                r"\b(?:mungkin|kemungkinan|bisa jadi)\b", prefix, re.I):
            problems.append("quality_relation:report_modality")
    return problems
