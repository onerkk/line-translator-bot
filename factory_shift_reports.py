"""Typed short reports for the two translation directions.

Keep an observation separate from a request. The product determines the
consumable name, the predicate supplies its state. For notices, the service
window, choice of actions and deadline are independent fields.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date
import re

from translation_mentions import split_message
from translation_request_cache import memoize

BUILD_ID = "2026-12-24.1-shift-reports"


@dataclass(frozen=True)
class Fact:
    kind: str
    text: str
    required: tuple[str, ...]
    forbidden: str = r"(?!)"

    def supported(self, value):
        return (all(re.search(p, value, re.I) for p in self.required)
                and not re.search(self.forbidden, value, re.I))


# Only the named shop-floor consumable has this meaning. Do not turn bare
# minyak, lubricants or cleaning oil for a different use into cleaning agent.
_PRODUCT = r"(?:minyak|cairan) pembersih(?:nya)?"
_STOCK = re.compile(rf"(?:stok )?{_PRODUCT} (?P<state>(?:(?:sudah|udah|sdh|hampir|belum|mau) )?habis|tinggal sedikit)")
_STATES = {
    "habis": ("用完了", r"用完|沒了|沒有了|耗盡|已完", r"快|差點|差不多|幾乎|即將|還有|未|沒(?:有)?(?:完全)?用完|剩|將近|還沒"),
    "hampir habis": ("快用完了", r"(?:快|幾乎|即將|差不多).{0,3}(?:完|沒了|耗盡)", r"已經|未"),
    "mau habis": ("快用完了", r"(?:快|即將).{0,3}(?:完|沒了)", r"已經|未"),
    "belum habis": ("還沒用完", r"還沒(?:有)?用完|尚未用完|還有", r"快|即將"),
    "tinggal sedikit": ("只剩一點了", r"剩.{0,3}(?:點|少|一些)", r"沒有了|用完了"),
}
_ACTIONS = {"dibersihkan": ("清理", r"清理|清潔|打掃"), "dicuci": ("清洗", r"清洗|洗")}
_ASPECTS = {
    "tidak": ("沒有", r"沒(?:有)?|未", r"還|尚|不用|不必|不要|禁止|不需|無需|已|先別"),
    "belum": ("還沒", r"還沒|尚未", r"不要|不必|不用|已"),
    "sudah": ("已經", r"已|好了", r"沒|未|別|不|禁止"),
    "jangan": ("不要", r"不要|禁止|別", r"沒|已|未|不必|不用"),
    "tidak perlu": ("不用", r"不用|不必|無需|不需", r"沒|已|未|禁止"),
}
_CLEAN = re.compile(r"(?P<aspect>tidak perlu|tidak|belum|sudah|jangan) (?P<action>dibersihkan|dicuci)")


def _id_report(body):
    body = " ".join(body.lower().split())
    stock = _STOCK.fullmatch(body)
    if stock:
        state = re.sub(r"^(?:sudah|udah|sdh) ", "", stock["state"])
        text, required, forbidden = _STATES[state]
        return Fact("consumable", "清洗劑" + text, ("清洗劑", required), forbidden + r"|油|請|補充|[?？]")
    clean = _CLEAN.fullmatch(body)
    if clean:
        action, verb = _ACTIONS[clean["action"]]
        aspect, polarity, forbidden = _ASPECTS[clean["aspect"]]
        suffix = "過了" if clean["aspect"] == "sudah" else ""
        return Fact("cleaning", aspect + action + suffix, (verb, polarity),
                    forbidden=forbidden + r"|[?？]|你|他|我|油槽|機台|棒材")
    return None


_PHOTO = re.compile(
    r"(?:照片(?:中|[裡里])?)?(?:(?P<first>裡面|里面|內部|内部|外面|外部|正面|背面))?"
    r"(?P<yet>[還还])?(?:[沒没]有?|未)(?:拍|照)到(?P<last>裡面|里面|內部|内部|外面|外部|正面|背面)?")
_SIDES = {"裡面": "dalam", "里面": "dalam", "內部": "dalam", "内部": "dalam",
          "外面": "luar", "外部": "luar", "正面": "depan", "背面": "belakang"}
_LATER = re.compile(r"(?:等(?:等|一下|會[兒儿]?|会[兒儿]?)|稍[後后]|晚[點点])再?[處处]理")


def _observation(body):
    photo = _PHOTO.fullmatch(body)
    if photo and bool(photo["first"]) != bool(photo["last"]):
        side = _SIDES[photo["first"] or photo["last"]]
        neg = "belum" if photo["yet"] else "tidak"
        return Fact("photo", f"Bagian {side}nya {neg} terlihat di foto",
                    (rf"\b{side}(?:nya)?\b", rf"\b{neg}\b", r"\b(?:ter|di)?foto(?:nya)?\b"),
                    r"\b(?:tolong|harap|jangan|ulang|harus|perlu|lagi|ambil|kirim|sudah|bukan)\b|[?？]")
    if _LATER.fullmatch(body):
        return Fact("later", "Nanti akan ditangani",
                    (r"\b(?:nanti|sebentar lagi)\b", r"\b(?:ditangani|diurus|dibereskan)\b"),
                    r"\b(?:sudah|tolong|harap|jangan|sekarang|jam|pukul|tidak|tak|belum|bukan|batal|saya|kamu)\b|\d|[?？]")
    return None


_BRING = re.compile(r"(?:如果|若)?(?P<item>新?制服|新?工作服)(?:需要?|要)?(?:更[換换]|[換换])"
                    r"(?:的[話话]|[時时])?[,，]?(?:來|来)?上班(?:[時时])?(?:[請请])?(?:[記记]得|別忘了|别忘了)"
                    r"[帶带](?:[過过來来]{1,2}|到公司)")
_TIME = r"(?:[01]\d|2[0-3]):?[0-5]\d"
_SERVICE = re.compile(
    rf"(?P<start>{_TIME})(?P<sep>[~～–-]|至|到)(?P<end>{_TIME})(?:可以|可)(?:去|到|前往)[廠厂][務务]"
    r"(?:更[換换]|[換换])(?:制服|工作服)?(?:或是?|或者)登[記记](?:尺寸|尺[碼码])")
_DEADLINE = re.compile(r"(?P<day>今天|明天|後天|后天)?(?P<date>\d{1,2}/\d{1,2})截[止至]")
_DAYS = {"今天": "hari ini", "明天": "besok", "後天": "lusa", "后天": "lusa"}


def _uniform(body):
    if not re.search(r"制服|工作服|[廠厂][務务]", body):
        return ()
    parts = re.split(r"[,，。;；\n]+", re.sub(r"[ \t]", "", body))
    facts = []
    # A comma after 的話 belongs to the introductory condition.
    if len(parts) >= 2 and parts[0].endswith(("的話", "的话")):
        parts[:2] = ["".join(parts[:2])]
    if parts and (bring := _BRING.fullmatch(parts[0])):
        parts.pop(0)
        item = "seragam" + (" kerja" if "工作服" in bring["item"] else "")
        if bring["item"].startswith("新"):
            item += " baru"
        facts.append(Fact("bring", f"Jika perlu menukar {item}, jangan lupa membawanya saat masuk kerja",
                          (r"\b(?:jika|kalau|bila)\b", item, r"bawa", r"kerja", r"(?:tukar|menukar)"),
                          r"\btidak perlu membawa"))
    if parts and (service := _SERVICE.fullmatch(parts[0])):
        parts.pop(0)
        start, end = service["start"], service["end"]
        span = start + (service["sep"] if service["sep"] not in ("至", "到") else "–") + end
        exchange = "menukar seragam" if facts else "melakukan penukaran"
        facts.append(Fact("window", f"Pukul {span}, kalian bisa ke Bagian Umum Pabrik untuk {exchange} atau mendaftarkan ukuran",
                          (re.escape(start) + r"\s*(?:[~～–-]|sampai|hingga)\s*" + re.escape(end),
                           r"\b(?:bisa|dapat|boleh)\b", r"bagian umum pabrik", r"(?:tukar|menukar|penukaran)[^.]*\batau\b[^.]*daftar\w* ukuran"),
                          r"\b(?:tidak|wajib|harus|jangan)\b"))
    if facts and parts and (deadline := _DEADLINE.fullmatch(parts[0])):
        parts.pop(0)
        literal = deadline["date"]
        try:
            date(2000, *map(int, literal.split("/")))
        except ValueError:
            return ()
        day = _DAYS.get(deadline["day"], "")
        facts.append(Fact("deadline", "Batas waktunya " + (day + ", " if day else "") + literal,
                          (r"\b(?:batas|terakhir|paling lambat|tenggat)", rf"(?<!\d){re.escape(literal)}(?!\d)", day),
                          "|".join(x for x in set(_DAYS.values()) if x != day)))
    return tuple(facts) if not parts else ()


@memoize
def _frame(source, src, tgt):
    if (len(source) > 380 or not source
            or not re.search(r"pembersih|dibersihkan|dicuci|[拍照]|[處处]理|制服|工作服|[廠厂][務务]", source, re.I)):
        return None
    src, tgt = str(src).lower()[:2], str(tgt).lower()[:2]
    prefix, body, tail = split_message(source)
    end = body[-1:]
    if end in (".", "。", "!", "！"):
        body = body[:-1].rstrip()
    if (src, tgt) == ("id", "zh"):
        facts = (_id_report(body),)
    elif (src, tgt) == ("zh", "id"):
        facts = _uniform(body) or (_observation(re.sub(r"[ \t]", "", body)),)
    else:
        return None
    if not all(facts):
        return None
    separator = "。" if tgt == "zh" else ". "
    final = ("！" if tgt == "zh" else "!") if end in ("!", "！") else separator.strip()
    return prefix, facts, separator, final, tail


def direct(source, src, tgt):
    frame = _frame(str(source or ""), src, tgt)
    if not frame:
        return ""
    prefix, facts, separator, end, tail = frame
    return prefix + separator.join(f.text for f in facts) + end + tail


def hints(source, src, tgt):
    frame = _frame(str(source or ""), src, tgt)
    return [f"Preserve {f.kind} and its modality: {f.text}" for f in frame[1]] if frame else []


def issues(source, candidate, src, tgt):
    frame = _frame(str(source or ""), src, tgt)
    if not frame:
        return []
    prefix, facts, _, _, tail = frame
    value = str(candidate or "").strip()
    if not value.startswith(prefix.strip()) or not value.endswith(tail.strip()):
        return ["shift_report:boundary"]
    content = value[len(prefix.strip()):len(value)-len(tail.strip())].strip()
    clauses = [c for c in re.split(r"\.(?:\s+|$)|。|[;；\n]", content) if c.strip()]
    if len(clauses) > len(facts) or re.search(r"[?？@]", content):
        return ["shift_report:additional_claim"]
    return ["shift_report:" + f.kind for f in facts if not any(f.supported(c) for c in clauses)]


def repair(source, candidate, src, tgt):
    if candidate and issues(source, candidate, src, tgt):
        return direct(source, src, tgt) or candidate
    return candidate
