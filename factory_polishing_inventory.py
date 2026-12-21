"""Check stock, production order and supervision as separate notice clauses."""
from __future__ import annotations

import re
import unicodedata
from typing import NamedTuple

from translation_request_cache import memoize

BUILD_ID = "2026-12-22.1-production-inventory"

_STATION = re.compile(
    r"(?:(?<![a-z0-9_.#])(?P<code>[0-9]{2,4})站?)?(?P<process>[拋抛]光|包[裝装])站?的?"
    r"(?:(?P<high>[庫库]存量?(?:非常|很|[過过]|偏|太)高)|缺料|[物材]料不足)")
_STOCK = re.compile(
    r"(?P<size>[大小])(?:尺寸|[規规]格)(?:的?(?:材料|物料|料|棒材))?的?[庫库]存量?"
    r"(?:[為为有]|剩下?)?(?P<before>大?[約约])?(?P<value>\d+(?:\.\d+)?)[噸吨](?P<after>左右|上下)?")
_ORDER = re.compile(r"(?:[從从由]|按(?:照)?)(?:尺寸)?([大小])(?:尺寸)?(?:到|至|往)(?:尺寸)?([大小])")
_ALL = re.compile(r"(?:各|每[台部]?|所有|全部)(?:[設设][備备]|[機机]台|[機机]器)")
_WATCH = re.compile(r"主管(?:正在|正|在)?(?:[緊紧]?盯[著着]?|[關关]注|[監监]看)[拋抛]光(?:[產产]出|生[產产])?效率")
_CAMERA = re.compile(r"(?:[監监][視视]器|[監监]控|cctv)(?:下|前|[範范][圍围][內内])"
                     r"(?:請|请)?(?:不要|不得|禁止|不可以?|勿|[別别])(?:有|做出)?[違违][規规]")
_UNCERTAIN = re.compile(r"是否|[嗎吗?]|不是|[並并]非|未必|不一定|如果|假如|[萬万]一|若|要是|不要|禁止|不得|[別别]|不能|不可")

_SIZE = {"小": "kecil", "大": "besar"}
_PROCESS = {"拋": r"\b(?:polishing|pemolesan)\b", "包": r"\b(?:packing|packaging|pengemasan)\b"}
_STOCK_ID = r"\b(?:stok|persediaan|inventori|inventory)(?:nya)?\b"
_PRODUCTION = r"\b(?:produksi|memproduksi|diproduksi|proses|diproses|memproses|pengerjaan|dikerjakan)\b"
_PRIORITY = r"\b(?:(?:mem|di)?prioritas(?:kan|nya)?|(?:men|di)?dahulukan|(?:meng|di)?utamakan|terlebih dahulu|lebih dulu)\b"
_MACHINES = r"\b(?:(?:se)?tiap|semua|seluruh|masing-masing) +(?:mesin|peralatan|alat)\b|\bmesin +masing-masing\b"
_WEAKENED = r"\b(?:boleh|bisa|dapat|tidak|jangan|dilarang|tak|sebaiknya|mungkin)\b(?=.{0,35}" + _PRIORITY + ")"
_BAN = (r"\b(?:jangan|tidak boleh|tidak diperbolehkan|dilarang|hindari|pastikan tidak) "
        r"(?:(?:keras|pernah|sampai|ada|(?:me)?lakukan|terjadi|berbuat|tindakan|hal|apa|pun|yang|segala|bentuk) +){0,8}"
        r"(?:melanggar|pelanggaran|menyalahi)\b")
_DIRECTION = re.compile(
    r"\b(?:ter|paling +)?(?P<first>besar|kecil) +(?:ke|hingga|sampai(?: +ke)?|menuju|lalu|kemudian) +"
    r"(?:(?:ukuran|diameter|yang|berukuran|paling) +)*(?:ter)?(?P<last>besar|kecil)\b", re.I)
_BREAK = re.compile(r"[。;!?\r\n]+|(?<!\d)\.|\.(?!\d)|\b(?:sedangkan|sementara itu|tetapi|namun|padahal)\b|"
                    r",(?= *(?:target|rencana|stasiun|atasan|pimpinan)\b)", re.I)


class _Relation(NamedTuple):
    kind: str
    hint: str
    required: tuple[str, ...]
    forbidden: str = ""
    first_size: str = ""

    def matches(self, clause):
        if self.forbidden and re.search(self.forbidden, clause):
            return False
        return all(re.search(pattern, clause) for pattern in self.required)


@memoize
def _relations(source, src, tgt):
    if not (str(src).lower().startswith("zh") and str(tgt).lower().startswith("id")
            and re.search(r"存|缺料|不足|[優优]先|效率|[違违][規规]", source)):
        return []
    text = re.sub(r"[ \t]+", "", unicodedata.normalize("NFKC", source).lower())
    facts = []
    for clause in re.split(r"[,;。!\n\r]|(?<!\d)\.|\.(?!\d)", text):
        if not clause or re.search(r"[?嗎吗]|是否|不是|[並并]非", clause):
            continue
        if _CAMERA.search(clause):
            facts.append(_Relation("camera_prohibition",
                "Keep the rule and the camera together (jangan melanggar aturan di area yang diawasi CCTV).",
                (r"\b(?:kamera|cctv)\b", _BAN), r"\b(?:ketahuan|tertangkap basah|di luar jangkauan)\b"))
        if _UNCERTAIN.search(clause):
            continue
        station = _STATION.search(clause)
        if station and not re.search(r"(?:工[單单]|[數数]量|共|[約约]|[規规]格|[料爐炉][號号])[:=]?$", clause[:station.start()]):
            process = "包" if station["process"].startswith("包") else "拋"
            code = station["code"]
            required = (_PROCESS[process],) + ((rf"\b{code}\b",) if code else ())
            if station["high"]:
                attention = bool(re.search(r"注意|留意", clause))
                facts.append(_Relation("high_stock",
                    f"{station[0]} means stok tinggi at this station." +
                    (" Keep the reminder to pay attention." if attention else ""),
                    required + (_STOCK_ID, r"\b(?:tinggi|banyak|menumpuk|berlimpah)\b") +
                    ((r"\b(?:mem|di)?(?:perhati\w*|waspada\w*|cermati)\b",) if attention else ()),
                    r"\b(?:tidak|tak|belum|rendah)\b"))
            else:
                facts.append(_Relation("material_shortage",
                    f"{station[0]} means kekurangan material at this station.",
                    required + (r"\b(?:kekurangan|kurang|kehabisan|habis|tidak cukup|tidak ada|menipis|minim)\b",
                                r"\b(?:material|bahan|barang)(?:nya)?\b"),
                    r"\b(?:tidak|tak|belum) +(?:lagi +)?(?:kurang|kekurangan|habis|kehabisan)\b"))
        stock = _STOCK.search(clause)
        if stock:
            size = _SIZE[stock["size"]]
            amount = stock["value"]
            approximate = bool(stock["before"] or stock["after"])
            value = re.escape(amount).replace(r"\.", r"[.,]")
            weight = rf"(?<![\d.,]){value} *ton\b"
            if approximate:
                weight = r"(?:\b(?:sekitar|kira-kira|kurang lebih|berkisar)\b *|± *)" + weight
            facts.append(_Relation("size_stock",
                f"{stock[0]} means stok material ukuran {size} {'sekitar ' if approximate else ''}{amount} ton.",
                (_STOCK_ID, rf"\b(?:ber)?(?:ukuran|diameter|dimensi) +{size}\b", weight),
                r"\b(?:minimal|maksimal|setidaknya|paling sedikit|paling banyak)\b"))
        order = _ORDER.search(clause)
        if (order and order[1] != order[2] and re.search(r"[優优]先", clause)
                and re.search(r"生[產产]|加工|排[產产]", clause)):
            first, last = _SIZE[order[1]], _SIZE[order[2]]
            all_machines = bool(_ALL.search(clause))
            facts.append(_Relation("production_order",
                ("For every machine, " if all_machines else "") +
                f"prioritaskan produksi dari ukuran {first} ke {last}. Both sizes remain in the sequence.",
                (_PRODUCTION, _PRIORITY) + ((_MACHINES,) if all_machines else ()), _WEAKENED, first))
        if _WATCH.search(clause):
            facts.append(_Relation("supervision",
                "Keep the supervision target (atasan memantau efisiensi produksi di bagian polishing).",
                (r"\b(?:atasan|pimpinan|supervisor|manajemen|pengawas)\b",
                 r"\b(?:memantau|dipantau|mengawasi|diawasi|memperhatikan|mengamati|menyoroti|memeriksa)\b",
                 r"\b(?:efisiensi|produktivitas)\b", _PROCESS["拋"]), r"\b(?:tidak|tak|belum)\b"))
    return facts


def hints(source, src, tgt) -> list[str]:
    return [fact.hint for fact in _relations(str(source or ""), src, tgt)]


def issues(source, candidate, src, tgt) -> list[str]:
    facts = _relations(str(source or ""), src, tgt)
    if not facts:
        return []
    text = unicodedata.normalize("NFKC", str(candidate or "")).lower()
    clauses = [re.sub(r"[ \t]+", " ", part) for part in _BREAK.split(text)]
    result = []
    for fact in facts:
        relevant = [part for part in clauses if fact.matches(part)]
        if fact.first_size:
            relevant = [m for part in relevant for m in _DIRECTION.finditer(part)
                        if m["first"] == fact.first_size and m["last"] != fact.first_size]
        if not relevant:
            result.append("factory_inventory:" + fact.kind)
    return list(dict.fromkeys(result))


def repair(source, candidate, src, tgt) -> str:
    """Swap only the two reversed size adjectives in an unambiguous command."""
    text = str(candidate or "")
    orders = [fact for fact in _relations(str(source or ""), src, tgt) if fact.first_size]
    if (len(orders) != 1 or len(_ORDER.findall(str(source))) != 1
            or re.search(r'[?"“”「」？]|(?:如果|若|除非|假如|改為|改为)', str(source))
            or re.search(r'[?"“”]|\b(?:jika|bila|kalau|bukan|kecuali|tetapi|tapi|namun)\b', text, re.I)):
        return text
    matches = list(_DIRECTION.finditer(text))
    if len(matches) != 1:
        return text
    match = matches[0]
    if match["first"].lower() == orders[0].first_size or match["last"].lower() != orders[0].first_size:
        return text
    clause = next(part for part in _BREAK.split(text) if match[0] in part)
    if not orders[0].matches(clause.lower()):
        return text
    return (text[:match.start("first")] + match["last"] + text[match.end("first"):match.start("last")]
            + match["first"] + text[match.end("last"):])
