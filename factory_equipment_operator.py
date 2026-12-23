"""Bind a named operator to the equipment explicitly described by the source.

The verb 開 can mean switching a machine on or operating it. Only a complete
attribution with a named person and machine type licenses the latter sense.
Never guess a colleague from a standalone code or infer a decision to start.
"""
from __future__ import annotations

from dataclasses import dataclass
import re

import factory_station_catalog as catalog
import factory_terminology as terms
from translation_mentions import split_message

BUILD_ID = "2026-12-24.1-equipment-operator"
_TYPES = {"拋光機": "polishing", "研磨機": "grinding", "冷抽機": "cold drawing",
          "倒角機": "chamfer", "削皮機": "peeling", "矯直機": "pelurus"}
_CODE = r"[A-Za-z]{1,4}\d{1,3}(?:-[A-Za-z0-9]+)?"
_LABEL = "(?:" + "|".join(_TYPES) + ")"
_MACHINE = rf"(?:{_CODE}[ \t]*{_LABEL}|{_LABEL}[ \t]*{_CODE})"
_PERSON = r"(?:[\u3400-\u9fff]{2,6}?|[A-Za-z][A-Za-z.-]{1,24}(?: [A-Za-z][A-Za-z.-]{1,24}){0,2})"
_ATTRIBUTION = re.compile(
    rf"(?P<machine>{_MACHINE})[ \t]*(?:是[ \t]*)?(?:由[ \t]*)?(?P<person>{_PERSON})"
    r"[ \t]*(?:負責|负责|所)?(?:開|开|操作)的(?P<end>[。.!！])?")


@dataclass(frozen=True)
class Assignment:
    prefix: str
    code: str
    process: str
    person: str
    end: str
    tail: str

    def render(self):
        statement = f"Mesin {self.process} {self.code} dioperasikan oleh {self.person}"
        return self.prefix + statement + self.end + self.tail


def _assignment(source, src, tgt):
    text = str(source or "")
    if (len(text) > 240 or not str(src).lower().startswith("zh") or not str(tgt).lower().startswith("id")
            or not re.search(r"(?:[開开]|操作)的", text)):
        return None
    prefix, body, tail = split_message(text)
    normalized = body.translate(str.maketrans("抛机矫", "拋機矯"))
    match = _ATTRIBUTION.fullmatch(normalized)
    if not match:
        return None
    person = body[slice(*match.span("person"))]
    if not terms.is_scoped_person(person):
        return None
    machine = match["machine"]
    code = re.search(_CODE, machine)[0]
    label = re.search(_LABEL, machine)[0]
    binding = next(catalog.equipment_mentions(machine), None)
    if not binding or binding[1] != code.upper() or label not in binding[2]["zh"]:
        return None
    end = "!" if match["end"] in ("!", "！") else "" if tail and not match["end"] else "."
    return Assignment(prefix, code, _TYPES[label], person, end, tail)


def operator_name(source):
    fact = _assignment(source, "zh", "id")
    return fact.person if fact else ""


def direct(source, src, tgt):
    fact = _assignment(source, src, tgt)
    return fact.render() if fact else ""


def hints(source, src, tgt):
    fact = _assignment(source, src, tgt)
    if not fact:
        return []
    return [f"Keep {fact.person} as the operator of mesin {fact.process} {fact.code}. "
            "This identifies who operated it. Do not turn it into a startup instruction or an equipment owner."]


def issues(source, candidate, src, tgt):
    fact = _assignment(source, src, tgt)
    if not fact:
        return []
    text = str(candidate or "").strip()
    prefix, tail = fact.prefix.strip(), fact.tail.strip()
    if not text.startswith(prefix) or not text.endswith(tail):
        return ["equipment_operator:boundary"]
    body = text[len(prefix):len(text)-len(tail)].strip()
    person = re.escape(fact.person)
    machine = rf"(?i:mesin {re.escape(fact.process)}) {re.escape(fact.code)}"
    passive = rf"{machine} (?i:(?:ini |itu )?(?:yang )?dioperasikan (?:oleh )?){person}"
    active = rf"{person} (?i:(?:yang )?mengoperasikan) {machine}"
    focus = rf"(?i:yang mengoperasikan) {machine} (?i:(?:adalah )?){person}"
    if not re.fullmatch(rf"(?:{passive}|{active}|{focus})[.!]?", re.sub(r"[ \t]+", " ", body)):
        return ["equipment_operator:attribution"]
    return []


def repair(source, candidate, src, tgt):
    if candidate and issues(source, candidate, src, tgt):
        return direct(source, src, tgt) or candidate
    return candidate
