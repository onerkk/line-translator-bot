"""How much model does this sentence need? Decided locally, in microseconds.

Length says little: 「除非客戶同意，不然不能出」 is short and easy to get backwards,
while a long list of sizes is easy. The level comes from what makes a sentence
hard to translate - logic, omitted actors, words with several plant meanings,
chat spelling, several clauses - not from whether an old mistake looked similar.

    0  greeting / acknowledgement   -> fast model, no reasoning
    1  ordinary sentence            -> fast model, short reasoning
    2  hard sentence                -> factory model, short reasoning
    3  long or formal notice        -> notice model, short reasoning

Nothing here changes the text and nothing calls a provider.
"""
from __future__ import annotations

import re
from typing import NamedTuple, Tuple

ROUTING_BUILD_ID = "2026-12-26.1-difficulty-levels"

SIMPLE, ORDINARY, HARD, NOTICE = 0, 1, 2, 3


class Difficulty(NamedTuple):
    level: int
    score: int
    reasons: Tuple[str, ...]


_ZH_LOGIC = re.compile(
    r"除非|不然|否則|要不然|如果|要是|萬一|假如|雖然|但是|但(?!書)|可是|不過(?!來|去)|卻|反而|結果|因為|所以|既然|"
    r"寧可|與其|而是|就算|即使|只要|只有|除了|以外|不只|不但|難道|到底|怎麼可能|幹嘛|何必|"
    r"不是.{0,14}(?:嗎|是|叫|說)|又不是|才(?!能|剛)|差點|沒有?.{1,10}(?:就|也|不)|(?:沒|不).{1,8}(?:不|別)|"
    r"(?:之前|以前|之後|以後|的時候|的話)|先.{1,14}(?:再|後)|等.{1,12}(?:再|才)|一邊|順便")
_ZH_ACTOR = re.compile(r"被|讓|叫(?!做)|害|給.{1,8}(?:唸|罵|釘|盯|抓|記)|誰(?:准|叫|讓|說)|幫(?!忙|浦)|替|代替|互相|換誰")
_ZH_SENSES = re.compile(
    r"放(?!心|假)|(?<![進加收納])入(?!口|境|料)|打(?!掃|開|雷)|帳|維護|反[應映]|注意|檢討|追|[盯釘]|閃|卡|掛|抓|過(?=[了嗎嘛吧啊。，！？!?]|$)|"
    r"開(?=[兩二三四一]?站|單|的)|吊|補|抽|跑|出(?=料|貨|不|了)|到(?=站|料)|請客|算了|搞|弄|收(?!到)|頂|顧|交代")
_ZH_COLLOQUIAL = re.compile(
    r"在麻煩|在被|因該|以經|確任|再說|母湯|蛤|[欸誒]|靠[北腰杯]|三小|[啦咧喔]|很難看|皮繃|不爽|白目|擺爛|打混|摸魚|"
    r"有夠|沒差|隨便|[A-Za-z]{2,}(?:了|的話)|[ㄅ-ㄩ]")

_ID_LOGIC = re.compile(
    r"\b(?:kalau|kalo|klo|klu|jika|bila|tapi|tp|tetapi|namun|padahal|soalnya|makanya|karena|karna|krn|kecuali|"
    r"meskipun|walaupun|biar|supaya|spy|daripada|bukan|hampir|sebelum|sesudah|setelah|stlh|sblm|sampai|smp|"
    r"malah|justru|ternyata|seharusnya|harusnya|gara-gara|asal|selain|sambil|baru|dulu|dlu|atau|apa|kenapa|knp|"
    r"gimana|gmn|bagaimana|siapa|kapan|mana)\b", re.I)
_ID_CHAT = re.compile(
    r"\b(?:g|gk|ga|gak|nggak|ngga|ngak|kagak|ndak|ndk|tdk|blm|blom|udh|udah|sdh|dah|yg|dgn|dg|krn|karna|klo|kalo|jgn|tlg|"
    r"bs|hrs|lg|skrg|skr|bsk|kmrn|brp|gmn|knp|dmn|msh|smp|sampe|aja|aj|org|brg|bhn|msn|mlm|dlu|jg|tp|dr|pke|pake|mksh|"
    r"gpp|bgt|banget|gw|gue|lu|lo|ane|ente|ngene|iki|iku|wes|wis|ora|iso|opo|sopo|piye|mboten|nggih|mah|teh|teu|euy|"
    r"kang|cak|rek|lek|nek|karo|ae|cuman|doang|kaga|kudu|entar|ntar|td|tadi|trus|terus|abis|gini|gitu|kyk|kayak)\b", re.I)
_ID_SENSES = re.compile(
    r"\b(?:masuk|keluar|kecil|besar|putus|mati|lepas|jalan|naik|turun|angkat|taruh|release|rilis|ganti|sisa|tinggal|"
    r"kena|habis|abis|jatuh|bocor|nyangkut|macet|error|eror|main|ikut|bawa|kasih|ambil|pakai|ujung|depan|belakang)\b", re.I)

_SOCIAL = re.compile(
    r"^(?:收到|了解|好的?|OK|知道了|沒問題|謝謝.{0,6}|感謝.{0,6}|辛苦了?.{0,6}|早安?|午安|晚安|早上好|大家好|加油|生日快樂|恭喜.{0,6}|"
    r"哈+|呵+|嗯+|對|是|不是|沒有|有|可以|不行|不用|還沒|好了|siap.{0,12}|oke?.{0,12}|baik.{0,12}|iya?.{0,8}|ya.{0,8}|"
    r"terima ?kasih.{0,14}|makasih.{0,14}|mksh.{0,10}|selamat (?:pagi|siang|sore|malam|tidur|ulang tahun).{0,14}|"
    r"semangat.{0,12}|sama-sama.{0,8}|maaf.{0,10}|halo.{0,10}|sudah|belum|tidak|bukan|haha.*|wkwk.*)[。.!！~～\s]*$", re.I)
_TOKEN = re.compile(r"__MENTION_\d+__|\[[A-Za-z]+\d+\]|@\S+|__QG_KEEP_\d+_[0-9A-F]+__")


def assess(text: object, src: object = "", *, context: bool = False) -> Difficulty:
    """Score one message. ``context``: it leans on earlier messages."""
    body = _TOKEN.sub(" ", str(text or "")).strip()
    if not body:
        return Difficulty(SIMPLE, 0, ())
    zh = str(src or "").lower().startswith("zh") or (not src and bool(re.search(r"[\u4e00-\u9fff]", body)))
    if _SOCIAL.match(body) and not context:
        return Difficulty(SIMPLE, 0, ("social",))
    reasons: list[str] = []
    score = 0

    def add(points: int, reason: str) -> None:
        nonlocal score
        if points > 0:
            score += points
            reasons.append(reason)

    if zh:
        compact = re.sub(r"\s+", "", body)
        clauses = 1 + len(re.findall(r"[，,；;。！？!?\n]+(?=.)", body.strip()))
        add(min(4, 2 * len(set(_ZH_LOGIC.findall(body)))), "logic")
        add(2 if _ZH_ACTOR.search(body) else 0, "actor")
        add(min(3, len(set(_ZH_SENSES.findall(body)))), "plant_senses")
        add(2 if _ZH_COLLOQUIAL.search(body) else 0, "colloquial")
        add(1 if len(compact) >= 18 else 0, "length")
        add(1 if len(compact) >= 40 else 0, "long")
        add(1 if len(re.findall(r"\d+(?:[.,]\d+)?", body)) >= 3 else 0, "numbers")
    else:
        words = re.findall(r"[^\W\d_]+(?:-[^\W\d_]+)*", body)
        clauses = 1 + len(re.findall(r"[,;.!?\n]+(?=\s*\S)", body.strip()))
        add(min(4, 2 * len({m.lower() for m in _ID_LOGIC.findall(body)})), "logic")
        add(min(3, len(_ID_CHAT.findall(body))), "chat_spelling")
        add(min(2, len({m.lower() for m in _ID_SENSES.findall(body)})), "plant_senses")
        add(1 if len(words) >= 10 else 0, "length")
        add(1 if len(words) >= 18 else 0, "long")
        add(1 if len(words) >= 9 and clauses == 1 else 0, "no_punctuation")
        add(1 if len(re.findall(r"\d+(?:[.,]\d+)?", body)) >= 3 else 0, "numbers")
    add(min(2, clauses - 1), "clauses")
    add(1 if context else 0, "context")
    level = HARD if score >= 3 else ORDINARY
    return Difficulty(level, score, tuple(reasons))
