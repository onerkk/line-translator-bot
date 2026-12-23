"""Keep a possible arrival, past monitoring and a visible stop separate.

Only the complete chronology can imply the next morning. A person who
may arrive is not necessarily the person who watched the equipment.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
import re

import conversation_context
import factory_notice_roles
import factory_terminology
import translation_mentions

BUILD_ID = "2026-12-24.1-monitoring-notice"

_MORNING = r"(?:(?:今[天日]|明[天日]|[後后][天日])?(?:早上|上午)|今早|明早)"
_PERSON = r"[\u3400-\u9fff]{2,8}|[A-Za-z]{2,24}(?: [A-Za-z]{2,24})?"
_ARRIVAL = re.compile(
    rf"(?:(?P<before>{_MORNING})\s*[,，]?\s*(?P<who>{_PERSON})|"
    rf"(?P<first>{_PERSON})\s*(?P<after>{_MORNING}))\s*"
    r"(?P<estimate>[應应][該该]|可能|大概|也[許许])\s*(?P<still>[還还]是|仍然?)?\s*[會会]\s*"
    r"(?P<action>[進进][來来]|[過过][來来]|[來来])")
_MACHINE = r"(?P<process>[拋抛]光|研磨)(?P<object>[機机](?:[台臺])?|[設设][備备])"
_WATCH = re.compile(
    rf"(?P<day>今天|今日|昨天|昨日)?{_MACHINE}(?:已[經经]?)?被"
    r"(?:[緊紧]迫盯(?:人)?|[緊紧][緊紧]?盯(?:著|着)?|[嚴严]密(?:[監监]看|[監监]控))了"
    r"(?:一?整[個个]?|一[個个]?)(?:早上|上午)")
_CLOCK = r"(?:(?:[01]\d|2[0-3]):?|\d:)[0-5]\d"
_WARNING = re.compile(
    rf"(?P<day>{_MORNING}|今[天日]|明[天日]|[後后][天日])?[ \t]*"
    rf"(?P<start>{_CLOCK})[ \t]*(?P<sep>[~～〜–—-]|至|到)[ \t]*(?P<end>{_CLOCK})[ \t]*[,，]?[ \t]*{_MACHINE}"
    r"(?:不要|[別别]|不[可准]|不能)被(?:看到|看[見见])停[機机]")
_PARTS = re.compile(r"[\s,，;；。.！!]+")
_MARK = re.compile(r"[會会]\s*(?:[進进過过])?[來来]|被(?:[緊紧嚴严]|看)")
_DATE = {"今": "hari ini", "明": "besok", "昨": "kemarin", "後": "lusa", "后": "lusa"}
_TIME = {"hari ini": "pagi ini", "besok": "besok pagi", "lusa": "lusa pagi", "": "pada pagi hari"}


@dataclass(frozen=True)
class _Fact:
    kind: str
    text: str
    pattern: str
    name: str = ""


def _actor(value):
    roles, _ = factory_notice_roles._lexicon()
    role = roles.get(value.translate(str.maketrans("厂长经级领组们处课", "廠長經級領組們處課")))
    if role:
        return role, ""
    if factory_terminology.is_scoped_person(value):
        return value, value
    return "", ""


def _arrival(match, tomorrow):
    actor, name = _actor(match["who"] or match["first"])
    if not actor:
        return None
    day = _DATE.get((match["before"] or match["after"])[0], "")
    when = _TIME[day or ("besok" if tomorrow else "")]
    estimate = "Mungkin" if match["estimate"] in ("可能", "也許", "也许") else "Sepertinya"
    action = "masuk" if match["action"].startswith(("進", "进")) else "datang"
    future = ("tetap " if match["still"] else "") + "akan " + action
    text = f"{estimate} {actor} {future} {when}"
    # Name identity and the space on both sides survive target validation.
    subject = rf"(?-i:{re.escape(name)})" if name else re.escape(actor)
    modal = r"(?:sepertinya|tampaknya|mungkin|kemungkinan(?: besar)?|kelihatannya)"
    motion = rf"(?:{modal},? {subject}|{subject} {modal}) {future}"
    timing = when if day or tomorrow else r"(?:pada )?pagi(?: hari| nanti)?"
    return _Fact("arrival", text, rf"(?:{motion} {timing}|{timing},? {motion})", name)


def _process(match):
    return "grinding" if match["process"] == "研磨" else "polishing"


def _equipment(match):
    noun = "mesin" if match["object"].startswith(("機", "机")) else "peralatan"
    return noun + " " + _process(match)


def _watch(match):
    day = _DATE.get((match["day"] or "")[:1], "")
    machine = _equipment(match)
    text = (day + ", " if day else "") + machine + " sudah diawasi dengan ketat sepanjang pagi"
    passive = rf"{machine} (?:(?:sudah|telah) )?(?:diawasi|dipantau) (?:dengan |secara )?ketat"
    span = r"(?:sepanjang pagi|sepanjang pagi hari|selama satu pagi penuh)"
    main = (day + ",? " if day else "") + passive + " " + span
    if day:
        span += " " + (r"(?:ini|tadi)" if day == "hari ini" else "kemarin")
    return _Fact("monitoring", text[0].upper() + text[1:], rf"(?:{main}|{span},? {passive}|{passive} {span})")


def _minutes(clock):
    digits = clock.replace(":", "")
    return int(digits[:-2]) * 60 + int(digits[-2:])


def _morning_window(window):
    return 5 * 60 <= _minutes(window["start"]) < _minutes(window["end"]) <= 12 * 60


def _warning(match, tomorrow):
    marker = match["day"] or ""
    day = _DATE.get(marker[:1], "")
    morning = bool(re.fullmatch(_MORNING, marker))
    if morning and not _morning_window(match):
        return None
    when = _TIME[day] if morning else day
    if tomorrow and not day:
        when = "besok pagi"
    start, end = match["start"], match["end"]
    sep = "–" if match["sep"] in ("至", "到") else match["sep"]
    machine = _equipment(match)
    time = (when + " " if when else "") + f"pukul {start}{sep}{end}"
    text = f"{time}, jangan sampai {machine} terlihat dalam keadaan berhenti"
    clock = rf"(?:pukul|jam) {start} *(?:[~～〜–—-]|sampai|hingga) *{end}"
    if when:
        clock = rf"{when},? {clock}"
    # A direction not to be seen halted does not authorize a broader ban on
    # stopping, an instruction to restart, or an invented person watching.
    stop = r"(?:terlihat|tampak) (?:(?:dalam keadaan |sedang )?berhenti(?: beroperasi)?|tidak beroperasi)"
    command = rf"jangan sampai {machine} {stop}"
    return _Fact("stop_window", text[0].upper() + text[1:], rf"(?:{clock},? {command}|{command} (?:pada )?{clock})")


def source_clock(source):
    """Return only the original event's Taiwan time for the whole turn."""
    if not _MARK.search(str(source or "")):
        return ""
    clock = conversation_context.event_clock(conversation_context.current_for(source))
    return clock["sent_at"] if clock else ""


def _next_morning(source, parts, sent_at):
    if tuple(kind for kind, _, _ in parts) != ("arrival", "monitoring", "stop_window"):
        return False
    (_, arrival, _), (_, watch, _), (_, window, _) = parts
    if (watch["day"] not in ("今天", "今日") or not _morning_window(window)
            or _process(watch) != _process(window)):
        return False
    for marker in (arrival["before"] or arrival["after"], window["day"] or ""):
        if _DATE.get(marker[:1]) not in (None, "besok"):
            return False
    # A message sent while it is still morning conflicts with this reading.
    # Only the original LINE event may supply that evidence, never retry time.
    if sent_at is None:
        sent_at = source_clock(source)
    return not sent_at or datetime.fromisoformat(sent_at).hour >= 12


def _frame(source, src, tgt, sent_at=None):
    if ((str(src).lower()[:2], str(tgt).lower()[:2]) != ("zh", "id")
            or not source or len(source) > 380 or not _MARK.search(source)):
        return None
    prefix, body, tail = translation_mentions.split_message(source)
    if prefix:
        sep = re.match(r"[,，:：]?\s*", body).group()
        prefix += sep
        body = body[len(sep):]
        if not prefix[-1].isspace():
            prefix += " "
    # Consume every character. A condition, question, second actor or extra
    # instruction outside the grammar must stay with the full translator.
    parts = []
    pos = 0
    while pos < len(body):
        for kind, parser in (("arrival", _ARRIVAL), ("monitoring", _WATCH), ("stop_window", _WARNING)):
            match = parser.match(body, pos)
            if match:
                break
        else:
            return None
        boundary = _PARTS.match(body, match.end())
        if (not boundary and match.end() != len(body)) or any(old == kind for old, _, _ in parts):
            return None
        sep = boundary.group() if boundary else ""
        parts.append((kind, match, "!" if re.search("[!！]", sep) else "."))
        pos = match.end() + len(sep)
    if not parts:
        return None
    tomorrow = _next_morning(source, parts, sent_at)
    facts = []
    for kind, match, mark in parts:
        fact = (_arrival(match, tomorrow) if kind == "arrival" else
                _watch(match) if kind == "monitoring" else _warning(match, tomorrow))
        if not fact:
            return None
        facts.append((fact, mark))
    return prefix, facts, tail


def arrival_name(source):
    """Only a source-owned identity in the arrival role, never an addressee."""
    frame = _frame(str(source or ""), "zh", "id")
    return next((f.name for f, _ in frame[1] if f.name), "") if frame else ""


def direct(source, src, tgt, *, sent_at=None):
    frame = _frame(str(source or ""), src, tgt, sent_at)
    if not frame:
        return ""
    prefix, facts, tail = frame
    return prefix + " ".join(f.text + mark for f, mark in facts) + tail


def hints(source, src, tgt, *, sent_at=None):
    frame = _frame(str(source or ""), src, tgt, sent_at)
    if not frame:
        return []
    return ["Preserve each stated time and modality. Never add a watcher, causal link or operational instruction."] + [
                f.text + mark for f, mark in frame[1]]


def issues(source, candidate, src, tgt, *, sent_at=None):
    frame = _frame(str(source or ""), src, tgt, sent_at)
    if not frame:
        return []
    prefix, facts, tail = frame
    text = str(candidate or "").strip()
    if not text.startswith(prefix) or not text.endswith(tail):
        return ["monitoring_notice:boundary"]
    body = text[len(prefix):len(text)-len(tail)].strip()
    clauses = [s.strip() for s in re.split(r"[。！!;；\n]+|\.(?:\s+|$)", body) if s.strip()]
    if len(clauses) != len(facts):
        return ["monitoring_notice:clauses"]
    return ["monitoring_notice:" + f.kind for (f, _), clause in zip(facts, clauses)
            if not re.fullmatch(f.pattern, clause, re.I)]


def repair(source, candidate, src, tgt):
    if candidate and issues(source, candidate, src, tgt):
        return direct(source, src, tgt) or candidate
    return candidate
