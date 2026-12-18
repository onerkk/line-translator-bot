"""Small, fully consumed shop-floor turns about ERP data and material arrivals.

Only a packing release request can inherit the packing destination. A record
at a station says nothing about the material until a second subject says so.
"""
from __future__ import annotations

import re
from typing import NamedTuple
import unicodedata

import conversation_context as conversation
from factory_station_catalog import STATION_NAMES, is_station_code, station_facts

BUILD_ID = "2026-12-18.2-record-followup"
_PACKING = str(STATION_NAMES["包裝站"]["no"])
_DATA = r"(?:(?:系[統统]|ERP)(?:[裡里內内]的?|的)?)?[資资]料"
_STATION = r"(?P<code>[0-9０-９]{3})(?P<packing>包[裝装])?站?"
_PENDING = r"(?:[還还]?[沒没]有?|尚未|未)"
_STATE = rf"(?:已[經经]?|{_PENDING})"
_HERE = re.compile(_DATA + rf"(?P<state>{_STATE}|目前|[現现]在)?(?P<verb>到[達达]?|在)"
                   + _STATION + r"了?", re.I)
_MATERIAL = re.compile(rf"(?:但是?|可是|而)?(?:[實实]料|[實实]物|材料|料件|棒材|料)(?:也|卻|却)?(?P<state>{_STATE})到[達达]?了?")
_RELEASE = re.compile(_DATA + _PENDING + r"放行(?:到|至|給|给)" + _STATION, re.I)
_REQUEST = re.compile(
    r"(?P<again>再)?(?P<ask>(?:(?:麻[煩烦]|拜[託托]|[請请])你?(?P<more>再)?)?(?:[幫帮](?:忙|我)?|[協协]助)?)(?P<repeat>再)?"
    r"催促?(?P<soft>一下|一催)?(?P<object>[資资]料(?:放行)?|放行[資资]料)?"
    r"(?:一下)?(?:(?:到|至|給|给)" + _STATION + r")?[喔哦啊]?")
_THANKS = re.compile(r"[,。.]?(?:[謝谢][謝谢]|[謝谢]啦|感[謝谢])$")
_CONFLICT = re.compile(
    r"貨款|款項|繳費|付款|催款|帳款|欠款|報價|廠商|寄件|快遞|外送|餐點|便當|午餐|下班|打卡|"
    r"送貨|送料|搬料|催料|叫料|派車|司機|交貨|維修|修理|出貨|請假|薪水|"
    r"\b(?:pembayaran|bayar|ongkir|kirim|pengiriman|sopir|perbaikan|makan|kurir|cuti)\b", re.I)
_ERP = re.compile(r"放行|[資资]料|工[單单]|\b(?:release|rilis|dirilis|data(?:nya)?|ERP|MES|work order)\b", re.I)
_COMPLETED = re.compile(r"(?:已[經经]?|剛|刚)放行|放行(?:完[成]?|了)|\b(?:sudah|telah) (?:di[- ]?release|dirilis)", re.I)
_PRIOR_DEST = re.compile(r"(?:到[達达]?|至|[給给在]|\b(?:ke|di)\s+(?:stasiun\s+)?)\s*(\d{3})(?!\d)", re.I)


class Record(NamedTuple):
    kind: str
    code: str
    again: bool = False
    pending: bool = False
    material: str = ""
    thanks: bool = False
    waiting_here: bool = False


def _default_destination(source, explicit_data):
    # The policy imports the notice module, so defer this import until a match.
    from factory_translation_policy import should_force_factory_pipeline
    snap = conversation.current_for(source) or {}
    prior = (snap.get("entries") or [{}])[-1]
    text = unicodedata.normalize("NFKC", conversation.body(prior.get("text", "")))
    has_erp = bool(_ERP.search(text))
    prior_status = _HERE.fullmatch(re.sub(r"\s+", "", text).rstrip("。.!"))
    if not should_force_factory_pipeline(source, "zh", "id", heuristic_match=explicit_data or has_erp):
        return ""
    # Do not let a short imperative overrule its own quoted/recent topic or a
    # different named station. A bare 490 kg is not evidence for this action.
    if text and (_CONFLICT.search(text) or _COMPLETED.search(text)
                 or (prior_status and _status(prior_status["state"]) == "here")
                 or (not explicit_data and not has_erp)):
        return ""
    if any(code != _PACKING for code in _PRIOR_DEST.findall(text)):
        return ""
    if re.search(r"\d", text) and any(fact["code"] != _PACKING
                                      for lang in ("zh", "id") for fact in station_facts(text, lang)):
        return ""
    return _PACKING


def _status(value):
    return "here" if not value or value.startswith(("已", "目前", "現在", "现在")) else "pending"


def _valid_station(match):
    code = unicodedata.normalize("NFKC", match["code"])
    return is_station_code(code) and (not match["packing"] or code == _PACKING)


def parse(body, source):
    """Parse only complete assertions and direct requests, never partial prose."""
    # Keep station glyphs verbatim for immutable-value checks (including ４２２).
    body = re.sub(r"[ \t　]+", "", body.translate(str.maketrans("，；！～", ",;!~"))).rstrip("。.!~")
    thanks = _THANKS.search(body)
    if thanks:
        body = body[:thanks.start()]
    clauses = re.split(r"[,。;]", body)
    if len(clauses) > 2:
        return None
    location = _HERE.fullmatch(clauses[0])
    if location:
        # Bare 資料到422 can be a routing instruction; 資料在422 is a status.
        if not _valid_station(location) or (not location["state"] and location["verb"] != "在"):
            return None
        kind = _status(location["state"])
        if len(clauses) == 1:
            return Record(kind, location["code"], thanks=bool(thanks))
        material = _MATERIAL.fullmatch(clauses[1])
        if material:
            return Record(kind, location["code"], material=_status(material["state"]), thanks=bool(thanks))
        if kind != "pending":
            return None
    if "催" not in body:
        return None
    waiting = (location or _RELEASE.fullmatch(clauses[0])) if len(clauses) == 2 else None
    if len(clauses) == 2 and not waiting:
        return None
    request = _REQUEST.fullmatch(clauses[-1])
    if not request or (waiting and request["code"]):
        return None
    if not waiting and not request["object"] and not (request["ask"] and request["soft"]):
        return None
    named = waiting or request
    code = named["code"]
    if code and not _valid_station(named):
        return None
    if not code:
        code = _default_destination(source, bool(request["object"]))
    if not code:
        return None
    return Record("expedite", code, again=bool(request["again"] or request["more"] or request["repeat"]),
                  pending=bool(waiting), thanks=bool(thanks), waiting_here=bool(location))


def render(record):
    if record.kind in ("here", "pending"):
        status = "sudah ada" if record.kind == "here" else "belum tersedia"
        result = f"Di sistem, datanya {status} di stasiun {record.code}"
        if record.material:
            connector = "dan" if record.kind == record.material else "tetapi"
            physical = "sudah" if record.material == "here" else "belum"
            result += f", {connector} materialnya {physical} tiba"
        result += "."
    else:
        destination = "stasiun " + record.code + (" (packing)" if unicodedata.normalize("NFKC", record.code) == _PACKING else "")
        ask = "Tolong minta lagi" if record.again else "Tolong minta"
        if record.waiting_here:
            result = f"Datanya belum tersedia di {destination}. {ask} agar segera di-release ke sana."
        elif record.pending:
            result = f"Datanya belum di-release ke {destination}. {ask} agar segera di-release."
        else:
            result = f"{ask} agar datanya segera di-release ke {destination}."
    return result + (" Terima kasih." if record.thanks else "")


# Keep 'data material' together. A second, independent subject starts a new
# scope, so 'belum' for material cannot negate 'sudah' for the system record.
_PHYSICAL = r"(?:material|barang|bahan|bundel|batang)(?:nya)?"
_SUBJECT = re.compile(rf"\b(?P<data>(?:data(?:nya)?|catatan(?:nya)?|record)(?: +{_PHYSICAL})?)\b|\b{_PHYSICAL}\b", re.I)
_RELEASE_ID = re.compile(r"\b(?:(?:di|me)[ -]?release|release|(?:di|me)?rilis|pelepasan)\b", re.I)
_REQUEST_ID = re.compile(r"\b(?:minta|mintakan|tolong|mohon|desak|kejar|harap|pastikan|bantu|usahakan|percepat)\b", re.I)
_STATION_ID = re.compile(r"\b(ke|kepada|di|pada|dari) +(?:(?:stasiun|station|pos|bagian) +)?"
                         r"(?:packing +)?([0-9]{3})\b(?![.,/]\d| +(?:kg|buah|bungkus|batang|unit)\b)", re.I)


def _state_matches(text, expected):
    if re.search(r"\b(?:akan|tidak|jangan|bukan)\b", text):
        return False
    if expected == "pending":
        return bool(re.search(r"\b(?:belum|blm)\b", text) and not re.search(r"\b(?:sudah|telah)\b", text))
    return bool(re.search(r"\b(?:sudah|telah|ada|tersedia|berada|tiba|sampai|masuk|tercatat)\b", text)
                and not re.search(r"\b(?:belum|blm)\b", text))


def issues(record, text):
    if not record:
        return []
    text = " ".join(unicodedata.normalize("NFKC", text).lower().split())
    station = unicodedata.normalize("NFKC", record.code)
    errors = []
    subjects = list(_SUBJECT.finditer(text))
    scopes = {}
    for index, subject in enumerate(subjects):
        end = subjects[index + 1].start() if index + 1 < len(subjects) else len(text)
        scopes["data" if subject["data"] else "material"] = text[subject.end():end]
    if "data" not in scopes or ("material" in scopes) != bool(record.material):
        errors.append("record_subject")
    locations = _STATION_ID.findall(text)
    allowed = ("ke", "kepada") if record.kind == "expedite" and not record.waiting_here else ("di", "pada", "ke")
    if not locations or any(code != station or prep not in allowed for prep, code in locations):
        errors.append("record_station")
    if record.kind == "expedite":
        if (not _RELEASE_ID.search(text) or not _REQUEST_ID.search(text)
                or re.search(r"\b(?:jangan|tidak|bukan|sudah|telah)\b", text)):
            errors.append("release_request")
        if record.pending and not re.search(r"\b(?:belum|blm)\b", text):
            errors.append("release_pending")
        if record.again and not re.search(r"\b(?:lagi|kembali|sekali lagi)\b", text):
            errors.append("release_repeat")
    else:
        data = scopes.get("data", "")
        if _RELEASE_ID.search(text) or not _state_matches(data, record.kind):
            errors.append("record_status")
        if record.material:
            physical = scopes.get("material", "")
            if not _state_matches(physical, record.material) or not re.search(
                    r"\b(?:tiba|sampai|datang|masuk|ada|berada)\b", physical):
                errors.append("material_status")
            # The code belongs to the data, even when the physical clause comes first.
            if not _STATION_ID.search(data) and _STATION_ID.search(physical):
                errors.append("material_station")
    if record.thanks and not re.search(r"\b(?:terima *kasih|makasih)\b", text):
        errors.append("thanks")
    return ["factory_chat:" + error for error in errors]
