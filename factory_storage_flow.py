"""Short shop-floor reports about available space and material movement.

A storage code can name the full location or the destination of a completed
placement. Neither code identifies the object being moved. Only a complete
report with a different destination licenses the implicit capacity reading
of 不能放了. Questions, prohibitions and plans stay with the normal translator.
"""
from __future__ import annotations

from dataclasses import dataclass
import re
import unicodedata

from factory_station_catalog import STATION_NAMES
from translation_mentions import split_message


BUILD_ID = "2026-12-24.1-storage-flow"

# Families in storage_data.json and storage_reference.json. A customer lookup
# would incorrectly constrain which alternative location an operator can name.
_ZONE = r"[EＥ][CGHIＣＧＨＩ][0-9０-９]{2}"
_LOCATION = r"(?:[儲储][位區区]|[庫库]位)?"
_CAPACITY = re.compile(
    rf"{_LOCATION}(?P<full>{_ZONE})(?:[區区]|那[邊边])?(?:已[經经]?)?"
    r"(?:(?:放|堆)?[滿满]了?|(?:放|塞)不下了?|[沒没]有?(?:空[間间]|位子?|位置)了?"
    r"|(?P<implicit>(?:不能|[沒没][辦办]法|[無无]法)再?放了))", re.I)
_OBJECT = r"(?:材料|物料|棒材|料|它)"
_PUT = re.compile(
    rf"(?:[,，。.;；!！]\r?\n?|\r?\n)?(?P<link>所以|因此)?我(?:就)?(?:已[經经]?)?"
    rf"(?:把(?P<object>{_OBJECT}))?(?:就)?(?:改[為为]?)?(?:[擺摆]放|放|[擺摆])"
    rf"(?:在|到|去)?{_LOCATION}(?P<dest>{_ZONE})[區区]?了?", re.I)
_CORNER = re.compile(
    rf"(?P<ack>好(?:的)?[,，。.]?)?(?:把(?P<object>{_OBJECT}))?集中"
    r"(?:[擺摆]?放[到在]?一[個个]?角落|[到在]?一[個个]?角落[擺摆]?放)")
_MATERIAL = {"料": "materialnya", "材料": "materialnya", "物料": "materialnya", "棒材": "batangnya"}
_NOUN = r"(?:material|barang|bahan|batang)(?:nya)?"
_AREA = r"(?:(?:lokasi|tempat|area|zona|ruang)(?: penyimpanan)? )?"
_DONE = r"(?:sudah|telah|udah|sdh)"
_NO_SPACE = r"(?:tidak|tak) (?:ada|tersisa) (?:lagi )?(?:tempat|ruang|spasi)(?: kosong)?(?: lagi)?"
_FULL_ID = re.compile(
    rf"(?:karena )?(?:(?:di )?{_AREA}(?P<full>e[cghi][0-9]{{2}}),? (?:{_DONE} )?"
    rf"(?:penuh|{_NO_SPACE}|(?:tidak|tak) muat lagi)"
    rf"|(?:{_DONE} )?{_NO_SPACE} di {_AREA}(?P<where>e[cghi][0-9]{{2}}))\b")
_PLACED_ID = re.compile(
    rf"(?:(?:jadi|maka|makanya|karena itu|sebagai gantinya),? )?(?:{_NOUN}(?: itu)? )?"
    rf"(?:(?:saya|aku) {_DONE}|{_DONE} (?:saya|aku)) "
    rf"(?:menaruh|taruh|(?:me)?letakkan|menempatkan|tempatkan|menyimpan|simpan)(?:nya)?"
    rf"(?: {_NOUN}(?: itu)?)? (?:di|ke) {_AREA}(?P<dest>e[cghi][0-9]{{2}})(?: sebagai gantinya)?")

# Station aliases are licensed only as the two endpoints of this transfer.
# A peeling machine/process, a department or the product 削皮棒 cannot match.
_STATION = r"(?:[削剝剥]皮|[圓圆][型形棒]|[異异]型)(?:包[裝装]站|站)?(?:[那這这][邊边])?"
_ROUTE = re.compile(
    rf"(?P<origin>{_STATION})(?:[還还尚]?有(?:一些|一部[分份])?|的)"
    r"(?:(?:尚?待|[還还]?[沒没]|尚未)包[裝装]的?)?(?:材料|物料|料)[，,。.;；\n]?"
    r"(?:(?P<optional>可以|可|能)|(?:[請请]|麻[煩烦])?(?:[幫帮]忙|[協协]助)?)"
    r"分流(?:一些|一部[分份])?(?:[給给]|到|至)"
    rf"(?P<destination>{_STATION})(?:[幫帮]忙)?(?:包[裝装])?")
_TRANSFER = re.compile(r"\b(?:di)?(?:alihkan|pindahkan|salurkan|kirim(?:kan)?|bagikan)\b")
_PENDING = re.compile(
    r"\b(?:belum (?:selesai )?di[- ]?(?:kemas|packing)|"
    r"(?:menunggu|menanti) (?:untuk )?(?:di[- ]?(?:kemas|packing)|packing|pengemasan)|"
    r"(?:perlu|harus) di[- ]?(?:kemas|packing))\b")
_PURPOSE = re.compile(r"\b(?:di[- ]?(?:kemas|packing)|(?:untuk|guna) (?:packing|pengemasan))\b")


def _station_name(alias):
    if alias[0] in "削剝剥":
        return "削皮包裝站"
    if alias[0] in "異异":
        return "異型包裝站"
    return "圓型包裝站"


def _station_id(name):
    return STATION_NAMES[name]["id"].lower()


def _station_pattern(name):
    term = re.escape(_station_id(name)).replace("packing", "(?:packing|pengemasan|pengepakan)")
    return r"\b" + term + r"\b"


def _norm(text):
    return " ".join(unicodedata.normalize("NFKC", text).casefold().split())


def _object_ok(obj, text):
    if obj == "棒材":
        return bool(re.search(r"\bbatang(?:nya)?\b", text))
    return obj not in _MATERIAL or bool(re.search(r"\b" + _NOUN + r"\b", text))


@dataclass(frozen=True)
class _Placement:
    full: str
    destination: str = ""
    obj: str = ""
    causal: bool = False

    def render(self):
        report = f"{self.full} sudah penuh"
        if self.destination:
            obj = _MATERIAL.get(self.obj)
            verb = "menaruh " + obj if obj else "menaruhnya"
            link = ", jadi saya" if self.causal else ". Saya"
            report += f"{link} sudah {verb} di {self.destination}"
        return report

    def errors(self, text):
        status = _FULL_ID.match(text)
        if not status or (status["full"] or status["where"]) != _norm(self.full):
            return ["capacity"]
        rest = text[status.end():].strip(" .,;!")
        if not self.destination:
            return ["extra_placement"] if rest else []
        placed = _PLACED_ID.fullmatch(rest)
        if not placed or placed["dest"] != _norm(self.destination) or not _object_ok(self.obj, rest):
            return ["completed_placement"]
        return []


@dataclass(frozen=True)
class _Corner:
    acknowledged: bool
    obj: str

    def render(self):
        obj = " " + _MATERIAL[self.obj] if self.obj in _MATERIAL else ""
        start = "Baik, kumpulkan" if self.acknowledged else "Kumpulkan"
        return f"{start}{obj} di satu sudut"

    def errors(self, text):
        if (not re.search(r"\b(?:kumpulkan|satukan|taruh|letakkan|tempatkan|ditaruh|diletakkan|dikumpulkan)(?:nya)?\b", text)
                or not re.search(r"\bdi (?:satu|1|salah satu|sebuah) (?:sudut|pojok)\b|"
                                 r"\bdi (?:sudut|pojok) yang sama\b", text)
                or re.search(r"\b(?:tidak|jangan|dilarang|terpisah|area|gudang|zona|stasiun|[a-z]+[0-9]+)\b", text)
                or (self.acknowledged and not re.match(r"(?:baik(?:lah)?|ok(?:e|ay)?|siap|ya)\b", text))
                or not _object_ok(self.obj, text)):
            return ["one_corner"]
        return []


@dataclass(frozen=True)
class _Routing:
    origin: str
    destination: str
    optional: bool

    def render(self):
        available = f"Di {_station_id(self.origin)} masih ada material yang belum dikemas."
        action = "Sebagian bisa dialihkan" if self.optional else "Tolong alihkan sebagian"
        return f"{available} {action} ke {_station_id(self.destination)} untuk dikemas di sana"

    def errors(self, text):
        transfers = list(_TRANSFER.finditer(text))
        if len(transfers) != 1:
            return ["material_transfer"]
        verb = transfers[0]
        before, after = text[:verb.start()], text[verb.end():]
        errors = []
        if (not re.search(_station_pattern(self.origin), before)
                or not re.search(r"\b(?:ke|kepada|di) " + _station_pattern(self.destination), after)
                or re.search(_station_pattern(self.destination), before)
                or re.search(_station_pattern(self.origin), after)):
            errors.append("packing_endpoints")
        if (not re.search(r"\b" + _NOUN + r"\b", before) or not _PENDING.search(before)
                or re.search(r"\b(?:tidak ada|belum ada|habis|sudah dikemas)\b", before)):
            errors.append("awaiting_packing")
        if not _PURPOSE.search(after):
            errors.append("packing_purpose")
        if (not re.search(r"\b(?:sebagian(?:nya)?|beberapa)\b", text)
                or re.search(r"\b(?:semua|seluruh)(?:nya)?\b", text)):
            errors.append("partial_transfer")
        modal = re.search(r"\b(?:bisa|dapat|boleh) $", before)
        if (bool(modal) != self.optional
                or re.search(r"\b(?:tidak|tak|jangan|dilarang|sudah|telah|akan|wajib|segera|jika|kalau)\b", text)
                or (self.optional and re.search(r"\b(?:tolong|mohon|harap|harus)\b", before))
                or (not self.optional and verb[0].startswith("di") and not re.search(r"\b(?:tolong|mohon|harap)\b", before))):
            errors.append("transfer_intent")
        return errors


def _parse(body):
    if re.search(r"[0-9０-９][ \t　]+[0-9０-９]", body):
        return None
    body = re.sub(r"[ \t　]", "", body).rstrip("。.!！")
    status = _CAPACITY.match(body)
    if status:
        if status.end() == len(body) and not status["implicit"]:
            return _Placement(status["full"])
        put = _PUT.fullmatch(body, status.end())
        if put and _norm(put["dest"]) != _norm(status["full"]):
            return _Placement(status["full"], put["dest"], put["object"], bool(put["link"]))
    corner = _CORNER.fullmatch(body)
    if corner:
        return _Corner(bool(corner["ack"]), corner["object"])
    route = _ROUTE.fullmatch(body)
    if route:
        origin, destination = _station_name(route["origin"]), _station_name(route["destination"])
        if origin != destination:
            return _Routing(origin, destination, bool(route["optional"]))
    return None


def _frame(source, src, tgt):
    text = str(source or "")
    if (not str(src).lower().startswith("zh") or not str(tgt).lower().startswith("id")
            or len(text) > 320 or not re.search(_ZONE + r"|角落|分流", text, re.I)):
        return None
    prefix, body, tail = split_message(text)
    parsed = _parse(body)
    if parsed:
        return prefix, parsed, "!" if body.endswith(("!", "！")) else ".", tail
    return None


def capacity_report(source) -> bool:
    """True only when the complete turn describes space, with no other command."""
    frame = _frame(source, "zh", "id")
    return bool(frame and isinstance(frame[1], _Placement))


def direct(source, src, tgt) -> str:
    frame = _frame(source, src, tgt)
    if not frame:
        return ""
    prefix, parsed, end, tail = frame
    return prefix + parsed.render() + end + tail


def hints(source, src, tgt) -> list[str]:
    frame = _frame(source, src, tgt)
    if not frame:
        return []
    parsed = frame[1]
    if isinstance(parsed, _Placement):
        return ["Storage capacity. Codes identify locations. Keep any completed placement by the speaker. "
                + parsed.render()]
    if isinstance(parsed, _Routing):
        return ["Preserve the two packing stations, pending material, direction, purpose and modality. "
                + parsed.render()]
    return ["Keep the objects together in one corner. Do not infer a storage area. " + parsed.render()]


def issues(source, candidate, src, tgt) -> list[str]:
    frame = _frame(source, src, tgt)
    if not frame:
        return []
    prefix, parsed, _, tail = frame
    text = str(candidate or "").strip()
    if not text.startswith(prefix.rstrip()) or not text.endswith(tail.strip()):
        return ["factory_storage:message_boundary"]
    text = text[len(prefix.rstrip()):len(text) - len(tail.strip())]
    if re.search(r"[?？@]", text):
        return ["factory_storage:changed_intent"]
    return ["factory_storage:" + code for code in parsed.errors(_norm(text))]


def repair(source, candidate, src, tgt) -> str:
    text = str(candidate or "")
    if text.strip() and issues(source, text, src, tgt):
        return direct(source, src, tgt) or text
    return text
