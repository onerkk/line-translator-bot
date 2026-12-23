"""Clause roles for automatic inventory posting and one-day packing plans.

A running computer, an outstanding queue and a request to pack more are
different assertions. Only a linked posting context licenses the omitted
object of 移到剩. Likewise, bare 入 + product in a shift packing plan has
a different object from 入 + tonnage, 入庫 or 入帳.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
import re
import unicodedata

import factory_quantity_semantics as quantities
from translation_mentions import split_message
from translation_request_cache import memoize

BUILD_ID = "2026-12-24.2-warehouse-posting"

_DIGIT = r"[一二兩两三四五六七八九]"
_COUNT = rf"(?:[1-9]\d{{0,2}}|{_DIGIT}?十{_DIGIT}?|{_DIGIT})"
_CLOCK_PART = rf"(?:\d{{1,2}}|零{_DIGIT}|零|{_DIGIT}?十{_DIGIT}?|{_DIGIT})"
_NOW = r"(?:目前|現在|现在|已經|已经|已|正在|在)"
_POLITE = r"(?:[請请]|麻[煩烦]|[幫帮]忙|[協协]助)"
_COMPUTERS = re.compile(
    rf"(?P<request>{_POLITE}{{1,2}}先?|先)?(?P<state>{_NOW}{{1,2}})?"
    r"(?P<start>(?:[開开](?:到|了|啟|启)?|啟用|启用))?"
    rf"(?P<n>{_COUNT})[台臺][電电][腦脑](?P<running>(?:已[經经]?|正在|在|都|有){{1,3}})?"
    r"(?:做|進行|进行|用來|用来|來|来)?自[動动](?:入|[過过])[帳账](?P<done>了)?")
_PENDING = re.compile(
    rf"(?:{_NOW})?(?P<system>系[統统](?:[裡裏里內内上]面?)?)?"
    r"(?P<moved>(?:移|[轉转])(?:到|得))?(?:[還还]|只|僅|仅)?剩(?:下|[餘余])?"
    rf"(?P<n>{_COUNT})[捆把](?P<out>(?:待|尚未|未|[還还][沒没]|要)(?:移|[轉转])出)?了?")
_TRIAL = r"(?:(?:看(?:看|一下)?)?(?:能不能|可不可以|是否能|是否可以)|[嘗尝][試试]|[試试][試试]看)"
_PACK = re.compile(
    rf"(?P<polite>{_POLITE}{{1,2}})?(?P<trial>{_TRIAL})?"
    rf"(?:再多|再|多|另外再)包(?:[裝装])?(?P<n>{_COUNT}|[幾几])[把捆]")
_GOAL = re.compile(
    r"(?:好|以便)?(?:[讓让]|使)(?:系[統统])?(?:可以|能|能[夠够])?"
    r"(?:(?:持[續续]|[繼继][續续]|一直|自[動动])?(?:[帳账]入|入[帳账]|[過过][帳账]))"
    r"(?:能|可以)?(?:持[續续]|[繼继][續续]|一直)?(?:到|至)"
    rf"(?P<period>早上|上午|下午|晚上)?(?P<h>{_CLOCK_PART})"
    rf"(?:[點点時时](?:(?P<half>半)|(?P<m>{_CLOCK_PART})分?)?|[:.](?P<mm>\d{{2}}))")
_PERIOD = {"早上": "pagi", "上午": "pagi", "下午": "sore", "晚上": "malam"}
_SHIFTS = {"早班": "pagi", "中班": "tengah", "小夜班": "sore", "大夜班": "malam", "夜班": "malam", "晚班": "malam"}
_PRODUCT = r"[異异]型棒"
_PRIORITY = re.compile(
    rf"(?:{_POLITE})?(?P<shift>{'|'.join(_SHIFTS)}){_POLITE}{{0,2}}"
    rf"(?:(?:[優优]先|先)(?:安排)?(?:入|包[裝装]?){_PRODUCT}|{_PRODUCT}(?:[優优]先|先)(?:入|包[裝装]?))")
_ESTIMATE = r"(?:抓在?|大概|大[約约]|[約约]|[預预][計计]|估[計计])"
_REACH = r"(?:入[到至]|[達达]到)"
_TOTAL = re.compile(
    rf"(?P<preface>{_POLITE}{{1,2}})?(?:[當当]天|今天|今日|日)[總总]?入[庫库]量(?P<request>{_POLITE}{{1,2}})?"
    rf"(?:(?P<exact>{_REACH})|{_ESTIMATE}(?:{_REACH})?|{_REACH}{_ESTIMATE})"
    r"(?P<lo>\d{1,4})(?:[噸吨])?(?:[~〜至到–—-](?P<hi>\d{1,4})[噸吨]?)?")
# The tool is named in a time condition. It does not order a computer
# startup or describe an automatic posting already in progress.
_BEFORE_TOOL = re.compile(
    r"在?(?:(?:[開开]始)?使用|[啟启]用)(?:包[裝装])?[輔辅]助"
    r"(?:工具(?:[協协]助)?(?:系[統统])?)?入[帳账]之?前")
_OPERATORS = (r"(?:各|每一?)(?:[個个])?站的?[電电][腦脑]"
              r"(?:手|操作[員员]|操作人[員员])")
_WHEN = r"入[庫库][時时][間间]"
_INTERVAL = rf"(?:每(?:隔)?)?(?P<n>{_COUNT})(?:[個个])?小[時时]的?入[庫库]量"
_AND = r"(?:跟|和|與|与|以及|及|、)"
_ATTENTION = rf"(?:再{_POLITE}{{0,2}}|{_POLITE}{{0,2}}再?)(?:注意|留意)(?:一下)?"
# 注意 can precede or follow the pair, and either metric can be first.
# The two conditionals require one action and both metrics exactly once.
_MONITOR = re.compile(
    rf"(?:(?:[請请]|麻[煩烦])?(?P<operators>{_OPERATORS}))?"
    rf"(?P<action_first>{_ATTENTION})?"
    rf"(?P<time_first>{_WHEN}{_AND})?{_INTERVAL}(?(time_first)|{_AND}{_WHEN})"
    rf"(?(action_first)|{_ATTENTION})")
_CUT = re.compile(
    r"[,。;!\r\n]+|(?<!\d)\.|\.(?!\d)"
    r"|(?<=[帳账])(?=(?:目前|系[統统]|移到|[轉转]到))"
    r"|(?<=[把捆了出])(?=(?:看看?|再多|[嘗尝][試试]))")
_TARGET_CUT = re.compile(
    r"[。;!?\r\n]+|(?<!\d)\.|\.(?!\d)|,\s*(?=(?:coba|tolong kemas|di sistem)\b)"
    r"|(?:(?<=khusus)|(?<=dulu)|(?<=dahulu)),\s*(?=(?:usahakan|total|jumlah|target|perkiraan|tolong pastikan)\b)")
_BUNDLE = r"(?:bundel|bendel|ikat|ikatan)"
_POSTING = r"\b(?:pencatatan|mencatat|tercatat|dicatat|input|diinput|menginput|posting|pembukuan)\b"
# Belum dikeluarkan is pending. Tidak akan dikeluarkan denies the transfer.
_DENIAL = r"\b(?:tidak|jangan|bukan|dilarang|tak|tanpa (?!henti)|gagal|batal|dibatalkan)\b"
_NEGATIVE = _DENIAL + r"|\bbelum\b"
_STOPPED = (r"\b(?:berhenti|terhenti|dihentikan|menghentikan|hentikan|mati|dimatikan|"
            r"selesai|macet|rusak|nonaktif|offline|terputus|ditunda|dijeda)\b")
_PHYSICAL_MOVE = (r"\b(?:secara fisik|diangkut|dikirim|dibawa|diangkat|dimuat|forklift|"
                  r"(?:dari|ke|keluar) (?:dalam |luar |area )?(?:gudang|warehouse|truk|rak|lokasi penyimpanan))\b")
_LIMIT = (r"\b(?:maksimal|maksimum|minimal|minimum|batas(?:nya)?|dibatasi|"
          r"paling (?:banyak|sedikit)|setidaknya|sekurang-kurangnya|kuota|jatah)\b")
_APPROX = r"\b(?:sekitar|kira-kira|kurang lebih|berkisar|perkiraan|kira kira)\b|±"
_WRONG_SCOPE = (r"\b(?:(?:per|setiap|tiap|masing-masing) (?:hari|orang|stasiun)|harian|jam)\b"
                r"|(?<!semua )(?<!seluruh )\b(?:shift|shif|sif)\b"
                r"|\bbatang (?:ber)?(?:profil|bentuk) khusus\b")
_START = r"\b(?:nyalakan|hidupkan|aktifkan|buka|jalankan|gunakan|menyalakan|mengaktifkan)\b"


@dataclass(frozen=True)
class _Claim:
    kind: str
    hint: str
    target: str
    required: tuple[str, ...]
    forbidden: str = _NEGATIVE
    separator: str = " "

    def supported(self, clause):
        return (not re.search(self.forbidden, clause)
                and all(re.search(pattern, clause) for pattern in self.required))


def _count(match):
    """Use the quantity grammar's Chinese numeral and Indonesian word forms."""
    value = quantities._parse_zh_integer(match["n"])
    return str(value), quantities._value_pattern(str(value))


def _computer_claim(match, following):
    n, pattern = _count(match)
    count = (quantities._number_words(int(n)) if int(n) <= 10 and not match["n"].isdigit() else n)
    required = (rf"\b{pattern} (?:buah |unit )?(?:komputer|pc)\b", r"\botomatis\b", _POSTING)
    if match["request"]:
        if not match["start"] or match["state"] or match["done"] or match["running"]:
            return None
        return _Claim("start", f"Request to enable automatic stock entry on {n} computers.",
                      f"Tolong nyalakan {count} komputer agar data stok diinput secara otomatis.",
                      required + (_START,))
    # 正在開 describes startup in progress. In 兩台電腦正在自動入帳
    # the progressive marker instead modifies the posting itself.
    if match["start"] and re.search(r"(?<![現现])在$", match["state"] or ""):
        return None
    # 開到 has a result reading here because the next clause reports progress.
    # Bare 開 or a target number without status evidence remains ambiguous.
    active = (re.search(r"已|正在", match["state"] or "") or match["running"] or match["done"]
              or match["start"] in ("開了", "开了")
              or (match["start"] in ("開到", "开到") and following and (following["moved"] or following["out"])))
    if not active:
        return None
    return _Claim("running", f"{n} computers are already posting stock automatically. Report ongoing operation.",
                  f"{count.capitalize()} komputer sudah mencatat stok secara otomatis.",
                  required + (r"\b(?:sudah|sedang|telah|tengah|masih|berjalan|berlangsung)\b",),
                  _NEGATIVE + "|" + _START + "|" + _STOPPED + r"|\b(?:tolong|harap|akan|mohon)\b")


def _pending_claim(match, previous):
    if not ((previous == "running" and (match["moved"] or match["out"]))
            or (match["system"] and match["out"])):
        return None
    n, pattern = _count(match)
    return _Claim("pending", f"Only {n} bundles remain pending outbound transfer in the system.",
                  f"Di sistem, hanya tersisa {n} bundel yang datanya masih perlu dipindahkan keluar.",
                  (rf"\b{pattern} {_BUNDLE}\b", r"\b(?:tinggal|tersisa|sisa)\b",
                   r"\b(?:sistem|mes|erp)\b",
                   r"\b(?:belum|perlu|menunggu|harus|akan|untuk|masih) (?:untuk |segera |proses )?"
                   r"(?:dikeluarkan|(?:dipindahkan|ditransfer|pemindahan|transfer) (?:ke luar|keluar))\b"),
                  _DENIAL + "|" + _PHYSICAL_MOVE
                  + r"|\b(?:sudah|telah|selesai|belum (?:perlu|harus|akan|boleh|bisa))\b")


def _packing_claim(pack, goal):
    hour = quantities._parse_zh_integer(goal["h"])
    minute = 30 if goal["half"] else quantities._parse_zh_integer(goal["m"] or goal["mm"] or "0")
    period = _PERIOD.get(goal["period"])
    if hour > 23 or minute > 59 or (period and not 1 <= hour <= 12):
        return None
    when = f"{hour}.{minute:02d}" + (" " + period if period else "")
    time = rf"\b(?:hingga|sampai)(?: dengan)? (?:pukul |jam )?0?{hour}[.:]{minute:02d}\b"
    if period:
        time += " " + period + r"\b"
    else:
        time += r"(?!\s*(?:pagi|siang|sore|malam|am|pm)\b)"
    n, pattern = ("beberapa", "beberapa") if pack["n"] in "幾几" else _count(pack)
    verb = "Coba kemas" if pack["trial"] else "Tolong kemas"
    required = (r"\b(?:kemas|mengemas|dikemas|packing|mengemasnya|bungkus|membungkus)\b",
                rf"\b{pattern} {_BUNDLE}\b", r"\b(?:lagi|tambahan|lebih banyak)\b",
                r"\b(?:supaya|agar|biar|sehingga)\b.*" + _POSTING,
                r"\b(?:terus|tetap|berlanjut|berlangsung|berjalan|dilanjutkan)\b", time)
    if pack["trial"]:
        required += (r"\b(?:coba|usahakan|apakah bisa|kalau bisa|jika bisa)\b",)
    return _Claim("pack_until", f"{verb} {n} bundel lagi. Keep system posting running until {when}."
                  + ("" if period else " No AM/PM supplied."),
                  f"{verb} {n} bundel lagi agar pencatatan stok di sistem bisa terus berjalan sampai pukul {when}.",
                  required, _NEGATIVE + "|" + _STOPPED)


def _monitor_claim(monitor, before):
    n, number = _count(monitor)
    count = quantities._number_words(int(n)) if int(n) <= 10 and not monitor["n"].isdigit() else n
    required = (
        r"\b(?:perhatikan|memperhatikan|pantau|memantau|awasi|mengawasi)\b",
        r"\bwaktu (?:pencatatan|input|entri)(?: data)? (?:pemasukan|masuk) (?:ke )?gudang\b",
        r"\b(?:tonase|jumlah|total|berat) (?:yang )?(?:(?:tercatat|dicatat) )?"
        r"(?:pemasukan|masuk) (?:ke )?gudang (?:per|setiap|tiap) " + number + r" jam\b",
    )
    forbidden = (_NEGATIVE + "|" + _LIMIT + r"|\b(?:otomatis|akuntansi|keuangan|truk|bongkar|muat)\b"
                 r"|\b(?:stasiun|dari|ke) (?:490|801)\b")
    if monitor["operators"]:
        action = "para operator komputer di setiap stasiun diminta memperhatikan"
        hint = "Computer operators at every station should watch"
        required += (r"\b(?:petugas|operator) komputer (?:di )?(?:setiap|tiap|masing-masing|semua|seluruh) stasiun\b",)
    else:
        action = "tolong perhatikan"
        hint = "Watch"
        forbidden += r"|\b(?:komputer|operator|stasiun)\b"
    instruction = (f"{action} waktu pencatatan masuk gudang dan tonase yang tercatat "
                   f"masuk gudang setiap {count} jam.")
    hint += f" warehouse entry recording times and the tonnage recorded in each {n}-hour interval."
    if before:
        hint = ("Before using the packing aid to record inventory in the system. "
                "Keep this as a time condition, not an activation order. " + hint)
        instruction = "Sebelum mulai menggunakan alat bantu pengemasan untuk mencatat stok di sistem, " + instruction
        required += (
            r"\bsebelum (?:mulai )?(?:menggunakan|memakai|penggunaan) alat bantu (?:pengemasan|packing)\b"
            r".{0,30}\b(?:mencatat|pencatatan|menginput|input) (?:data |stok |persediaan )+(?:di|ke) sistem\b",
        )
    else:
        instruction = instruction.capitalize()
        forbidden += r"|\balat bantu\b"
    return _Claim("entry_monitor", hint, instruction, required, forbidden)


def _priority_claim(priority):
    period = _SHIFTS[priority["shift"]]
    return _Claim("packing_priority", f"Shift {period} should prioritize packing the special-profile bars.",
                  f"Shift {period}, tolong prioritaskan pengemasan batang profil khusus.",
                  (rf"\bshift {period}\b", r"\b(?:\w*prioritas\w*|\w*utamakan|\w*dahulukan|lebih dulu|dulu)\b",
                   r"\b(?:kemas|pengemasan|mengemas|dikemas|packing|pembungkusan)\b",
                   r"\bbatang (?:ber)?(?:profil|bentuk) khusus\b"), _NEGATIVE + "|" + _POSTING)


def _total_claim(total, separator=" "):
    # 達到 alone can report an achieved result. A request marker makes
    # this alternative a target like the local shorthand 入到.
    if total["exact"] in ("達到", "达到") and not (total["preface"] or total["request"]):
        return None
    low, high = total["lo"], total["hi"]
    amount = low + ("–" + high if high else "")
    value = low + (rf"\s*(?:ton\s*)?(?:[~–—-]|sampai|hingga|s/d)\s*{high}" if high else "")
    required = (rf"(?<![\d.,~–—-]){value}\s*ton\b", r"\b(?:hari (?:ini|itu|tersebut)|seharian)\b",
                r"\b(?:total|jumlah|keseluruhan)\b", r"\b(?:pemasukan|penerimaan|masuk)\b.{0,30}\bgudang\b")
    forbidden = _NEGATIVE + "|" + _LIMIT + "|" + _WRONG_SCOPE
    if not high:
        forbidden += r"|\d+\D+\d+"  # No second endpoint or additional numeric scope.
    if total["exact"]:
        hint = f"Reach {amount} ton of total warehouse intake today across all shifts. This is a target."
        target = f"Tolong pastikan total pemasukan gudang hari ini untuk semua shift mencapai {amount} ton."
        required += (r"\b(?:target(?:nya|kan)?|capai|mencapai|tercapai)\b",)
        forbidden += "|" + _APPROX + r"|\b(?:sudah|telah|melebihi|lebih dari|kurang dari)\b"
    else:
        hint = f"The approximate total warehouse intake for this one day across all shifts is {amount} ton."
        target = f"Usahakan total pemasukan gudang hari ini sekitar {amount} ton."
        required += (_APPROX,)
    return _Claim("day_total", hint, target, required, forbidden, separator)


def _parse(source, src, tgt):
    if (not str(src).lower().startswith("zh") or not str(tgt).lower().startswith("id")
            or not re.search(r"[帳账]|入[庫库]量|系[統统]", source)):
        return "", (), ""
    prefix, body, tail = split_message(source)
    if prefix:
        separator = re.match(r"[,，:：]?\s*", body).group()
        prefix += separator
        body = body[len(separator):]
        if not prefix[-1].isspace():
            prefix += " "
    return prefix, _claims(body), tail


@memoize
def _claims(body):
    body = unicodedata.normalize("NFKC", body)
    if re.search(r"[?「」“”\"]|如果|假如|除非|是否要|\d[ \t]+\d", body):
        return ()
    compact = re.sub(r"[ \t]+", "", body)
    compact = re.sub(r"(?<=班),(?=[幫帮優优先請请])", "", compact)
    compact = re.sub(rf"({_OPERATORS}),", r"\1", compact)
    compact = re.sub(rf"({_WHEN}|入[庫库]量),(?={_ATTENTION})", r"\1", compact)
    # Keep line breaks on the claims they introduce. A single instruction
    # can still span multiple source fragments, e.g. a condition and request.
    parts = [(p, re.sub(r"[^\r\n]", "", sep) or " ")
             for p, sep in zip(_CUT.split(compact), ["", *_CUT.findall(compact)]) if p]
    rows = []
    i = 0
    while i < len(parts):
        part, separator = parts[i]
        following, next_sep = parts[i + 1] if i + 1 < len(parts) else ("", " ")
        previous = rows[-1].kind if rows and rows[-1] else ""
        offset = len(rows)
        i += 1
        if before := _BEFORE_TOOL.match(part):
            monitor = _MONITOR.fullmatch(part[before.end():] or following)
            rows.append(_monitor_claim(monitor, True) if monitor else None)
            if monitor and before.end() == len(part):
                i += 1
        elif monitor := _MONITOR.fullmatch(part):
            rows.append(_monitor_claim(monitor, False))
        elif (priority := _PRIORITY.match(part)) and (total := _TOTAL.fullmatch(part[priority.end():] or following)):
            separate = priority.end() == len(part)
            rows.extend((_priority_claim(priority), _total_claim(total, next_sep if separate else " ")))
            if separate:
                i += 1
        elif (total := _TOTAL.fullmatch(part)) and total["exact"]:
            rows.append(_total_claim(total))
        elif pc := _COMPUTERS.fullmatch(part):
            rows.append(_computer_claim(pc, _PENDING.fullmatch(following)))
        elif pending := _PENDING.fullmatch(part):
            rows.append(_pending_claim(pending, previous))
        elif pack := _PACK.match(part):
            # A comma may separate the request and its purpose.
            goal = _GOAL.fullmatch(part[pack.end():] or following)
            rows.append(_packing_claim(pack, goal) if goal else None)
            if goal and pack.end() == len(part):
                i += 1
        else:
            rows.append(None)
        if offset and separator != " " and rows[offset]:
            rows[offset] = replace(rows[offset], separator=separator)
    return tuple(rows)


def hints(source, src, tgt) -> list[str]:
    _, rows, _ = _parse(str(source or ""), src, tgt)
    return [row.hint for row in rows if row]


def direct(source, src, tgt) -> str:
    prefix, rows, tail = _parse(str(source or ""), src, tgt)
    if not rows or not all(rows):
        return ""
    return prefix + "".join((row.separator if i else "") + row.target for i, row in enumerate(rows)) + tail


def issues(source, candidate, src, tgt) -> list[str]:
    prefix, rows, tail = _parse(str(source or ""), src, tgt)
    if not any(rows):
        return []
    # An Indonesian count next to a Latin display name can look like part
    # of that name. Only the source knows the actual mention boundary.
    text = str(candidate or "").strip()
    start, end = prefix.rstrip(), tail.strip()
    if not text.startswith(start) or not text.endswith(end):
        return ["warehouse_posting:message_boundary"]
    body = text[len(start):len(text) - len(end)]
    if all(rows) and re.search(r"[?？@]", body):
        return ["warehouse_posting:changed_intent"]
    text = re.sub(r"[ \t]+", " ", unicodedata.normalize("NFKC", body).lower())
    if prefix and re.match(r"\s*[,，:：]?\s*(?:dan|and|bersama|dengan)\b", text):
        return ["warehouse_posting:mention_as_actor"]
    clauses = [c.strip() for c in _TARGET_CUT.split(text) if c.strip()]
    if all(rows) and len(clauses) == len(rows):
        return list(dict.fromkeys("warehouse_posting:" + row.kind for row, clause in zip(rows, clauses)
                                  if not row.supported(clause)))
    if all(rows) and len(clauses) > len(rows):
        return ["warehouse_posting:unsupported_clause"]
    return list(dict.fromkeys("warehouse_posting:" + row.kind for row in rows
                              if row and not any(row.supported(c) for c in clauses)))


def repair(source, candidate, src, tgt) -> str:
    """A partial parse is useful for advice, never authority to rewrite prose."""
    text = str(candidate or "")
    replacement = direct(source, src, tgt)
    if not replacement or not text.strip() or not issues(source, text, src, tgt):
        return text
    return replacement
