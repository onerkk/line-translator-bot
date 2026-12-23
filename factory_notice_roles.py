"""Resolve the time subject, addressee and scope of a rest exception separately.

In 主管沒下班前 the supervisor is the one who has not left. A following
imperative is addressed to the reader. An isolated 主管下班前 without an
explicit addressee can instead be an instruction to the supervisor. Leave it
to the normal translator. The rest clause is an independent assertion.
"""
from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
import re
import unicodedata

from translation_mentions import split_message

BUILD_ID = "2026-12-24.1-notice-roles"


@lru_cache(maxsize=1)
def _lexicon():
    # Reuse the factory's organization and conduct vocabulary. Import lazily
    # because the message semantics module itself dispatches short notices.
    from factory_message_semantics import _ZH_HUMAN_CONDUCT_ID, _ZH_SUPERVISOR_ROLE_ID

    roles = {**_ZH_SUPERVISOR_ROLE_ID, "廠長": "kepala pabrik", "經理": "manajer",
             "副廠長": "wakil kepala pabrik", "上級": "atasan", "領班": "mandor",
             "組長": "ketua tim", "主管們": "para atasan"}
    conduct = {**_ZH_HUMAN_CONDUCT_ID, "玩手機": "bermain ponsel", "玩手机": "bermain ponsel",
               "抽煙": "merokok", "吸煙": "merokok"}
    conduct.pop("休息", None)
    return roles, conduct


_TIME = re.compile(
    r"(?P<link>只要|如果|假如|若是?|在|[當当])?(?P<role>[\u3400-\u9fff]{2,8}?)"
    r"(?:(?P<pending>尚未|(?:[還还]|仍然?)?(?:[沒没]有?|未))?"
    r"(?P<leave>下班|收工|[離离][開开][現现][場场]|[離离][開开]|走)"
    r"|(?:[還还]|仍然?)在(?P<stay>上班|工作|[現现][場场]|[廠厂][裡里內内]))"
    r"(?P<end>[之以]?前|的?[時时]候?|期[間间]|的[話话])?,*")
_REQUEST = (
    r"(?:就)?(?:[請请]|麻[煩烦])?"
    r"(?P<who>大家|各位(?:同仁|同事)?|所有人|你[們们]|[現现][場场]人[員员]|[員员]工|同仁|同事|操作[員员]|作[業业][員员])?"
    r"(?:都)?(?:[請请]|麻[煩烦])?(?P<must>[務务]必|必[須须]|一定要|要)?(?:再|多|稍微|[記记]得)?")
_ACTION = r"(?P<verb>注意|留意|遵守|[維维]持|保持)(?:一下|一[點点]|些)?"
_TOPIC_ZH = r"(?P<object>(?:工作|基本|[現现][場场])?[紀纪]律|(?:工作|作[業业])?安全|品[質质])"
_ORDER = re.compile(_REQUEST + _ACTION + _TOPIC_ZH + r"[喔哦啊]?")
_FRONTED = re.compile(_TOPIC_ZH + _REQUEST + _ACTION + r"[喔哦啊]?")
_REST = re.compile(
    r"(?P<items>[\u3400-\u9fff、,]{2,32}?),?(?:也|都|[並并])?"
    r"(?:不[屬属][於于]|不算是?|不是|[並并]非|不能算是?|不包括在|不包含在)"
    r"(?:(?:跟|和|[與与]|向)(?P<party>上面|上[級级]|高[層层]|管理[層层]|公司|主管)"
    r"(?P<talk>[談谈]判|[協协]商|[討讨][論论]|[溝沟]通|[談谈]好|[談谈]妥|[談谈])(?:[過过])?的)?"
    r"合理的?休息(?P<period>[時时][間间])?(?:[裡里內内]|之[內内])?")
_JOIN = re.compile(r"(或者|或是|或|和|跟|[與与]|以及|[還还]有|[、,])")
_SUBJECT = {"你們": "kalian", "你们": "kalian", "現場人員": "petugas di lapangan",
            "现场人员": "petugas di lapangan", "員工": "karyawan", "员工": "karyawan",
            "操作員": "operator", "操作员": "operator", "作業員": "operator", "作业员": "operator"}
_OBJECT = {"基本紀律": "disiplin dasar", "紀律": "disiplin", "工作紀律": "disiplin kerja",
           "現場紀律": "disiplin di area kerja", "安全": "keselamatan",
           "工作安全": "keselamatan kerja", "作業安全": "keselamatan kerja", "品質": "kualitas"}
_TO_TW = str.maketrans("纪现场业质厂长经级领组们处课", "紀現場業質廠長經級領組們處課")


@dataclass(frozen=True)
class _Reminder:
    actor: str
    event: str
    link: str
    audience: str
    must: bool
    action: str
    topic: str

    def render(self):
        if self.must:
            request = (self.audience + " " if self.audience else "") + "wajib"
        else:
            request = "harap" + (" " + self.audience if self.audience else "")
        return f"{self.link} {self.actor} {self.event}, {request} {self.action} {self.topic}"


@dataclass(frozen=True)
class _Exclusion:
    activities: tuple[str, ...]
    join: str
    period: bool
    party: str
    agreed: bool

    def render(self):
        items = self.activities[0]
        if len(self.activities) > 1:
            items = ", ".join(self.activities[:-1]) + f" {self.join} " + self.activities[-1]
        noun = "waktu istirahat" if self.period else "istirahat"
        result = f"{items} tidak termasuk dalam kategori {noun} wajar"
        if self.party:
            relation = "disepakati" if self.agreed else "dibahas"
            result += f" yang {relation} dengan {self.party}"
        return result[0].upper() + result[1:]


def _reminder(time, order):
    roles, _ = _lexicon()
    actor = roles.get(time["role"].translate(_TO_TW))
    if not actor:
        return None
    before = (time["end"] or "").endswith("前")
    conditional = time["link"] in ("如果", "假如", "若", "若是") or time["end"] in ("的話", "的话")
    if time["stay"]:
        if before:
            return None
        stay = time["stay"]
        event = ("masih bekerja" if stay in ("上班", "工作") else
                 "masih berada di area kerja" if stay.startswith(("現", "现")) else "masih berada di pabrik")
    else:
        # A bare 主管下班前要... may assign a duty to the supervisor. A
        # vocative ("主管，下班前...") cannot match _TIME in the first place.
        if not time["pending"] and not (before and (time["link"] == "在" or order["who"])):
            return None
        leave = time["leave"]
        event = ("belum pulang" if leave in ("下班", "收工") else
                 "belum meninggalkan area kerja" if len(leave) == 4 else "belum pergi")
    topic = _OBJECT[order["object"].translate(_TO_TW)]
    action = "memperhatikan"
    if topic.startswith("disiplin"):
        action = "mematuhi" if order["verb"] == "遵守" else "tetap menjaga"
    elif order["verb"] not in ("注意", "留意"):
        return None
    who = order["who"]
    return _Reminder(actor, event, "Jika" if conditional else "Selama",
                     _SUBJECT.get(who, "semua" if who else ""), bool(order["must"]), action, topic)


def _exclusion(text):
    rest = _REST.fullmatch(text)
    if not rest:
        return None
    _, actions = _lexicon()
    items = _JOIN.split(rest["items"])
    if any(item not in actions for item in items[::2]):
        return None
    connections = {"atau" if word.startswith("或") else "dan" for word in items[1::2]}
    if len(connections) > 1:
        return None
    party = rest["party"]
    target = {"主管": "atasan", "上級": "atasan", "上级": "atasan", "公司": "perusahaan"}
    return _Exclusion(tuple(actions[item] for item in items[::2]), next(iter(connections), ""),
                      bool(rest["period"]), target.get(party, "pihak manajemen") if party else "",
                      rest["talk"] in ("談好", "谈好", "談妥", "谈妥"))


def _parse(source, src, tgt):
    text = str(source or "")
    if (not str(src).lower().startswith("zh") or not str(tgt).lower().startswith("id")
            or not re.search(r"[紀纪]律|安全|品[質质]|休息", text)):
        return "", [], "", False
    prefix, body, tail = split_message(text)
    if prefix:
        separator = re.match(r"[,，:：]?\s*", body).group()
        prefix += separator
        body = body[len(separator):]
        if not prefix[-1].isspace():
            prefix += " "
    body = re.sub(r"[ \t]+", "", unicodedata.normalize("NFKC", body))
    body = re.sub(r"[\r\n]+", ",", body)
    if re.search(r'[「」『』“”"？?]', body):
        return "", [], "", False
    parts = []
    complete = True
    for segment in re.split(r"([。.⋯!;]+)", body):
        if not segment:
            continue
        if segment[0] in "。.⋯!;":
            if parts and "!" in segment:
                parts[-1] = (parts[-1][0], "!")
            continue
        segment = segment.strip(",")
        time = _TIME.match(segment)
        order = (_ORDER.match(segment, time.end()) or _FRONTED.match(segment, time.end())) if time else None
        if order:
            reminder = _reminder(time, order)
            remainder = segment[order.end():]
            if reminder and (not remainder or remainder.startswith(",") or _exclusion(remainder)):
                parts.append((reminder, "."))
                segment = remainder.lstrip(",")
        if segment:
            exception = _exclusion(segment)
            if exception:
                parts.append((exception, "."))
            else:
                complete = False
    return prefix, parts, tail, bool(parts) and complete


def direct(source, src, tgt) -> str:
    prefix, parts, tail, complete = _parse(source, src, tgt)
    if not complete:
        return ""
    return prefix + " ".join(part.render() + mark for part, mark in parts) + tail


def hints(source, src, tgt) -> list[str]:
    lines = []
    for part, _ in _parse(source, src, tgt)[1]:
        if isinstance(part, _Reminder):
            lines.append(f"{part.actor} is the subject of the time condition. The reminder is addressed "
                         f"to the readers, not to that supervisor. {part.render()}.")
        else:
            lines.append(f"Keep these activities outside the stated scope of reasonable rest. {part.render()}.")
            if part.party and not part.agreed:
                lines.append("The rest arrangement was discussed. Do not imply approval or a future negotiation.")
    return lines


# Validate each relation within a single target statement. Seeing "atasan" in
# the following discussion must never satisfy a missing time-clause subject.
_ACTOR = {"atasan": r"(?:atasan|supervisor|pengawas|pimpinan)",
          "kepala regu": r"(?:kepala|ketua) (?:regu|shift)",
          "kepala divisi": r"kepala (?:divisi|departemen)"}
_EVENT = {"belum pulang": r"belum (?:pulang|selesai (?:bekerja|kerja))|masih (?:bekerja|bertugas|(?:berada )?di tempat kerja)",
          "masih bekerja": r"masih (?:bekerja|bertugas)|belum pulang",
          "belum pergi": r"belum (?:pergi|pulang|berangkat)"}
_CONDUCT = {"bermain ponsel": r"(?:ponsel|hp|handphone|telepon genggam|smartphone)",
            "tidur": r"(?:tidur|tertidur)", "merokok": "merokok", "mengobrol": "(?:mengobrol|ngobrol)"}
_CONDUCT["menggunakan ponsel"] = _CONDUCT["bermain ponsel"]
_DISCUSS = (r"(?:di(?:bahas|bicarakan|diskusikan|negosiasikan|rundingkan|musyawarahkan)"
            r"|(?:kami|kita) (?:bahas|bicarakan|diskusikan|negosiasikan|rundingkan))")
_APPROVE = r"(?:disepakati|disetujui|diizinkan|diperbolehkan|disahkan|kesepakatan|persetujuan)"
_MANAGEMENT = r"(?:(?:pihak )?(?:manajemen|atasan|pimpinan|supervisor))"
_TOPIC = r"(?:(?:ke)?disiplin(?:an)?|keselamatan|keamanan|kualitas|mutu)"
_CARE = (r"(?:(?:men|di)?jaga(?:lah)?|patuhi|mematuhi|dipatuhi|taati|menaati|ditaati|"
         r"(?:mem|di)?perhatikan(?:lah)?|memerhatikan|(?:mem|di)?pertahankan|tegakkan|menegakkan)")
_IGNORE = (r"(?:(?:meng|di)?abaikan(?:lah)?|(?:me|di)?lalaikan|(?:me|di)?langgar|(?:me|di)?lupakan|"
           r"mengesampingkan|kesampingkan|membiarkan|abai|lengah)")
_INSTRUCTION = rf"(?:harap|tolong|mohon|diminta|wajib|harus|tetap|jangan|{_CARE}|{_IGNORE})"
_VERBS = re.compile(rf"\b(?:(?P<ignore>{_IGNORE})|{_CARE})\b")
_NEGATED = re.compile(r"\b(?:jangan|dilarang|hindari|tanpa|(?:tidak|tak)(?: boleh| usah| perlu| diperbolehkan)?) "
                      r"(?:(?:lagi|sampai|pernah|tetap|terus|lebih|terlalu|sekali-kali) )*$")
_NEGATION = re.compile(r"\b(?:bukan(?:lah)?|(?:tidak|tak) (?:termasuk|tergolong|dianggap|dihitung|"
                       r"mencakup|meliputi|bisa dianggap|dapat dianggap|masuk|dikategorikan))\b")
_ROLE_ID = (r"(?:(?:para )?(?:atasan|supervisor|pimpinan|pengawas|manajer|mandor|ketua tim|"
            r"kepala (?:regu|bagian|divisi|seksi|pabrik)))")


def _positive_instruction(command):
    # A polite marker alone cannot establish the action. In "jangan abaikan"
    # the prohibition applies to neglect, reversing its negative sense.
    verbs = list(_VERBS.finditer(command))
    if not verbs:
        # Also allow the adjectival expression "tetap disiplin".
        return bool(re.search(r"\b(?:harap|tetap|harus|wajib|lebih) (?:ber)?disiplin\b", command)
                    and not re.search(r"\b(?:jangan|tidak|tak|dilarang)\b", command))
    for verb in verbs:
        negated = bool(_NEGATED.search(command[:verb.start()]))
        if negated != bool(verb["ignore"]):
            return False
    return True


def _reminder_issues(part, text):
    actor = r"(?:para )?" + _ACTOR.get(part.actor, re.escape(part.actor.lower()))
    event = _EVENT.get(part.event, part.event)
    relation = rf"(?:jika|kalau|apabila|bila) {actor} (?:{event})"
    if part.link == "Selama":
        relation = rf"(?:selama|selagi|sepanjang|ketika|saat|semasa) {actor} (?:{event})"
        if part.event.startswith("belum "):
            action = part.event.removeprefix("belum ")
            relation += rf"|(?:sebelum|hingga|sampai) {actor} {action}"
    condition = re.search(rf"\b(?:{relation})\b", text)
    if not condition or re.search(r"\b(?:bukan|tidak|kecuali) $", text[:condition.start()]):
        yield "time_subject"
    command = text[:condition.start()] + text[condition.end():] if condition else text
    if re.search(rf"\b{_ROLE_ID},? (?:untuk )?{_INSTRUCTION}\b|\b{_INSTRUCTION} {_ROLE_ID}\b", command):
        yield "supervisor_as_recipient"
    if not _positive_instruction(command):
        yield "instruction"
    if part.must and not re.search(r"\b(?:harus|wajib|pastikan|mesti)\b", command):
        yield "requirement"
    topic = part.topic.replace("disiplin", r"(?:ke)?disiplin(?:an)?").replace("kualitas", "(?:kualitas|mutu)")
    if part.topic == "disiplin kerja":
        topic = r"(?:ke)?disiplin(?:an)? (?:kerja|dalam bekerja|saat bekerja)"
    if not re.search(rf"\b{topic}\b", command):
        yield "topic"
    if part.audience and part.audience != "semua" and not re.search(rf"\b{part.audience}\b", command):
        yield "audience"


def _conduct_in(text):
    return {term for term in _CONDUCT.values() if re.search(rf"\b{term}\b", text)}


def _rest_issues(part, text):
    # The two sides of the exclusion can be inverted in Indonesian. A
    # contrastive second clause cannot supply a missing item to the first.
    negative = _NEGATION.search(text)
    activities, rest = text, text
    if negative:
        activities, rest = text[:negative.start()], text[negative.end():]
        if "istirahat" in activities and "istirahat" not in rest:
            activities, rest = rest, activities
        activities = re.split(r"\b(?:tetapi|tapi|namun|sedangkan|melainkan)\b", activities)[0]
    if _conduct_in(activities) != {_CONDUCT[item] for item in part.activities}:
        yield "rest_activities"
    if part.join == "atau" and not re.search(r"\batau(?:pun)?\b", activities):
        yield "rest_alternative"
    if not (negative and re.search(r"\bistirahat\b", rest)
            and re.search(r"\b(?:wajar|layak|pantas|normal)\b", rest)):
        yield "rest_exclusion"
    if bool(re.search(rf"\b{_APPROVE}\b", text)) != part.agreed:
        yield "rest_agreement"
    if part.party:
        party = "perusahaan" if part.party == "perusahaan" else _MANAGEMENT
        verb = _APPROVE if part.agreed else _DISCUSS
        if (not re.search(rf"\b{verb} (?:dengan|bersama|oleh) {party}\b", rest)
                or re.search(rf"\b(?:untuk|akan|perlu|dapat|harus|bisa|belum|tidak) (?:pernah )?{verb}\b", rest)):
            yield "rest_discussion"
    elif re.search(rf"\b(?:{_DISCUSS}|{_MANAGEMENT})\b", rest):
        yield "rest_discussion"


def _scopes(text, prefix, tail):
    start = len(prefix) if text.startswith(prefix) else 0
    end = len(text) - len(tail) if text.endswith(tail) else len(text)
    for match in re.compile(r"[^.!?;。！？；⋯…\n]+").finditer(text, start, end):
        value = match.group().strip()
        if value:
            pos = match.start() + len(match.group()) - len(match.group().lstrip())
            yield pos, pos + len(value), " ".join(value.lower().split())


def _check(part, value):
    validator = _reminder_issues if isinstance(part, _Reminder) else _rest_issues
    return list(validator(part, value))


def issues(source, candidate, src, tgt) -> list[str]:
    prefix, parts, tail, _ = _parse(source, src, tgt)
    if not parts:
        return []
    scopes = [value for _, _, value in _scopes(str(candidate or ""), prefix, tail)]
    errors = []
    for part, _ in parts:
        # A correct equivalent can change sentence order. Never assemble an
        # apparently valid statement by pooling words from multiple sentences.
        problems = min((_check(part, value) for value in scopes or [""]), key=len)
        errors.extend("factory_notice_roles:" + error for error in problems)
    return list(dict.fromkeys(errors))


# Corrections require a second, bounded parse of the target. Unknown material,
# numbers, extra instructions and competing matches cannot be safely replaced.
_TIME_ID = (rf"(?:(?:sebelum|setelah|sesudah|jika|selama|selagi|saat|ketika|kalau|apabila) "
            rf"(?:(?:{_ROLE_ID}|kalian|anda|semua) )?(?:(?:sudah|telah|belum|masih|tidak lagi) )?"
            rf"|{_ROLE_ID} (?:sudah|telah|belum|masih) )"
            r"(?:pulang(?: kerja)?|pergi|bekerja|selesai bekerja|(?:berada di|meninggalkan) (?:area|tempat|lokasi) kerja)")
_OBJECT_ID = rf"{_TOPIC}(?: kerja| dasar| dalam bekerja| di area kerja)?"
_MODIFIER = (r"(?:semua|kalian|anda|untuk|para|pekerja|karyawan|operator|lebih|tidak|tak|"
             r"perlu|usah|boleh|dilarang|sampai|pernah|lagi|terhadap)")
_COMMAND_ID = re.compile(
    rf"(?:{_TIME_ID},? )?(?:(?:(?:harap|mohon|tolong) )?{_ROLE_ID},? )?"
    rf"(?:(?:(?:{_INSTRUCTION}|{_MODIFIER}) ){{1,8}}{_OBJECT_ID}|"
    rf"{_OBJECT_ID}(?: (?:{_INSTRUCTION}|{_MODIFIER})){{1,8}})(?: {_TIME_ID})?")
_ITEM_ID = rf"(?:(?:(?:bermain|main|menggunakan|memakai) ){_CONDUCT['bermain ponsel']}|tidur|mengobrol|merokok)"
_REST_ID = re.compile(
    rf"{_ITEM_ID}(?:(?:,| dan| serta| atau| maupun) {_ITEM_ID}){{0,4}} "
    r"(?:(?:bukan(?:lah)?|tidak|adalah|termasuk|merupakan|dianggap|dalam|bagian|dari|kategori|waktu|bentuk) ){0,8}"
    r"istirahat(?: yang)? (?:wajar|layak|pantas|normal)"
    rf"(?: (?:yang |untuk )?(?:sudah |telah |akan |bisa |dapat |perlu )?(?:{_DISCUSS}|{_APPROVE})"
    rf" (?:dengan|bersama|oleh) (?:{_MANAGEMENT}|perusahaan))?")


def _owns_target(part, value, complete):
    if isinstance(part, _Reminder):
        # An independent safety instruction may use exactly the same verb.
        # Require both a corresponding topic and, in prose, a time cue.
        return (_COMMAND_ID.fullmatch(value)
                and re.search(rf"\b{part.topic.split()[0]}\w*\b", value)
                and (complete or re.search(_TIME_ID, value)))
    if not _REST_ID.fullmatch(value):
        return False
    expected = {_CONDUCT[item] for item in part.activities}
    found = _conduct_in(value)
    return bool(expected & found) if complete else expected == found


def repair(source, candidate, src, tgt) -> str:
    text = str(candidate or "")
    prefix, parts, tail, complete = _parse(source, src, tgt)
    if not text.strip() or not parts:
        return text
    scopes = list(_scopes(text, prefix, tail))
    edits = []
    for part, _ in parts:
        if sum(isinstance(other, type(part)) for other, _ in parts) != 1:
            continue
        matches = [item for item in scopes if _owns_target(part, item[2], complete)]
        if len(matches) != 1 or any(not _check(part, value) for _, _, value in scopes):
            continue
        start, end, _ = matches[0]
        edits.append((start, end, part.render()))
    for start, end, corrected in sorted(edits, reverse=True):
        text = text[:start] + corrected + text[end:]
    return text
