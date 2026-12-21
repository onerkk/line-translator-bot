"""Scoped corrections for short LINE questions, physical replies and clothing notices.

A direct rendering must consume the entire message. In longer notices only
edit clearly owned spans and leave lists, numbers and unrelated clauses alone.
"""
from __future__ import annotations

import re

import conversation_context as conversation
from translation_mentions import split_message as _split_message
import factory_material_relations as material_relations
import factory_polishing_settings as polishing
import factory_record_followup as records

BUILD_ID = ("2026-12-22.1-chat-wording", records.BUILD_ID, material_relations.BUILD_ID)

_QUESTION = re.compile(
    r"(?:你|妳)?(?:有沒有|有没有|有)?(?:覺得|觉得|感覺|感觉)"
    r"(?:哪裡|哪里|哪邊|哪边|哪個地方|哪个地方|哪個部分|哪个部分)"
    r"(?:有[問问][題题]|不[對对][勁劲]?)(?:[嗎吗呢])?[?？。]*")
_STIFF_QUESTION = re.compile(
    r"\b(?:(?:kamu|anda) +)?merasa +ada +(?:bagian|tempat) +mana +yang +bermasalah\s*[?？.]?\Z", re.I)
_CLOTHES = re.compile(r"衣服|衣料|制服|工作服|布料|[襯衬]衫|上衣|外套|[褲裤]子")
_AIRFLOW = re.compile(r"(?:更|比[較较]|較|较|改|增加|加|且|又|和|薄|又更)\s*透[氣气]")
_COOL = re.compile(r"\b(?P<thin>(?:lebih +)?tipis +(?:dan|serta) +)(?:lebih +)?(?:sejuk|adem|dingin)\b", re.I)
_PROPOSAL = re.compile(r"提案|改善方案|修改如下|修改項目|修改项目|[變变]更如下")
_VELCRO_ITEM = re.compile(r"(?m)^[ \t]*(?:新?增)?加(?:上|裝|装)?魔鬼[氈毡][。.]?[ \t]*$")
_VELCRO_ORDER = re.compile(
    r"(?im)^(?P<indent>[ \t]*)tambahkan +(?P<item>(?:perekat +)?velcro)(?P<end>[. \t]*)$")
_REARRANGE = re.compile(r"(?:akan +segera +saya|saya +(?:akan +)?segera) +(?:tata|susun) +ulang[.!]*", re.I)
_PLACEMENT = re.compile(r"擺放|堆放|放在|放到|放回|放置|料架|\b(?:menaruh|taruh|ditaruh|meletakkan|diletakkan)\b", re.I)
_ABSTRACT = re.compile(r"排程|班表|資料|[檔档]案|文件|\b(?:data|jadwal|dokumen|file|sistem|laporan|arsip)\b", re.I)
# The omitted U-rack and bundle are confirmed only for the shop's
# placement shorthand. Ordinary "penyimpanan", a large diameter, or a
# different container never establishes either of those facts.
_RACK_SHORT = (r"(?:tidak|tak|nggak|gak|ga|tdk) +ada +tempat +(?:untuk +|buat +)?"
               r"(?:menaruh|taruh|meletakkan|letakkan) +penyimpanan +(?:yang +)?"
               r"(?:ukuran(?:nya)?|berukuran) +besar")
_RACK_EXPLICIT = (r"(?:tidak|tak|nggak|gak|ga|tdk) +ada +rak +(?:berbentuk +)?u +(?:ukuran +)?besar"
                  r" +(?:untuk|buat) +(?:(?:menaruh|taruh|meletakkan) +)?(?:bundel|bendel|ikatan) +besar")
_RACK_REPLY = re.compile(
    r"(?P<apology>(?:mohon +)?maaf[, ]+)?(?P<time>tadi +)?(?P<reason>" +
    _RACK_SHORT + "|" + _RACK_EXPLICIT + r")"
    r"(?:[, ]+(?:jadi|makanya|sehingga) +(?P<who>saya|aku|kami) +(?:taruh|letakkan|meletakkan|menaruh)(?:nya)?"
    r" +di *(?P<where>situ|sana|sini))?(?P<punct>[.!]?)", re.I)
_RACK_ZH = re.compile(r"(?:大型|大[號号]|大尺寸|大的?)\s*[UＵ]\s*[型形]?架", re.I)
_BUNDLE_ZH = re.compile(r"大(?:[捆綑]|束)|[捆綑](?:得|的)很大")
_BUNDLE = re.compile(r"大[捆綑](?:的)?(?:料|材料|棒材)?")
_BIG_RACK = re.compile(r"(?:大型|大[號号]|大尺寸|大的?)\s*[UＵ]\s*[型形]架", re.I)
_NO_RACK = re.compile(r"大[捆綑](?:的)?(?:料|材料|棒材)[沒没]有?" +
                      _BIG_RACK.pattern + r"(?:(?:可以|可|能|來|来)?放(?:置)?)?[。.!！]?", re.I)
_CRANE = re.compile(
    r"[圓圆]棒(?:[區区])?[這这]排(?:的)?天[車车](?:[請请])?先(?:不要|[別别]|勿)"
    r"(?:[開开](?:動|动)?|操作|使用)[，,。](?:要|需要|即[將将])?[斷断][電电][維维]修[。！!.]?")
_CRANE_NOTICE = ("Untuk sementara, jangan operasikan crane di jalur batang bulat ini. "
                 "Aliran listriknya harus diputus untuk perbaikan.")


def _crane_notice(text):
    if len(text) > 320 or "棒" not in text or "天" not in text:
        return None
    prefix, body, tail = _split_message(text)
    if _CRANE.fullmatch(re.sub(r"[ \t]", "", body)):
        return prefix + _CRANE_NOTICE + tail


def _crane_issues(source, candidate):
    if not _crane_notice(source):
        return []
    text = " ".join(candidate.lower().split())
    errors = []
    if (not re.search(r"\b(?:crane|derek|tian ?che)\b", text)
            or not re.search(r"\b(?:batang bulat|round bar)\b", text)
            or not re.search(r"\b(?:jangan|dilarang|tidak boleh|belum boleh) "
                             r"(?:(?:dulu|dahulu|sementara) )?(?:di|meng|men|me)?"
                             r"(?:operasikan|gunakan|pakai|jalankan|nyalakan)\b", text)
            or not re.search(r"\b(?:dulu|dahulu|sementara|untuk saat ini)\b", text)
            or re.search(r"\b(?:sudah|kembali) (?:boleh|bisa) (?:dioperasikan|digunakan)\b", text)):
        errors.append("factory_chat:crane_prohibition")
    if (not re.search(r"\b(?:listrik(?:nya)?|daya(?:nya)?)\b", text)
            or not re.search(r"\b(?:(?:di)?(?:putus|mati)(?:kan)?|memutuskan|mematikan|pemutusan)\b", text)
            or not re.search(r"\b(?:perbaikan|diperbaiki|servis|maintenance)\b", text)
            or re.search(r"\b(?:sudah|telah|jangan|tidak(?: perlu| harus| boleh)?) "
                         r"(?:(?:di)?(?:putus|mati)|memutus|memati)", text)):
        errors.append("factory_chat:planned_power_cut")
    return errors


def _record(source):
    if not ("催" in source or "資料" in source or "资料" in source) or len(source) > 320 or "\n" in source:
        return None
    prefix, body, tail = _split_message(source)
    record = records.parse(body, source)
    return (prefix, record, tail) if record else None


def validation_scope(source):
    """A short request can refer to a different task in a different conversation."""
    if "催" in source:
        frame = _record(source)
        return tuple(frame[1]) if frame else ()
    if "@" in source or "__MENTION_" in source:
        return _split_message(source)[0] if len(source) <= 320 else ""
    return None


def _question(body):
    if re.search(r"有沒|有没|有覺|有觉|有感|[嗎吗]", body):
        return "Menurutmu, ada bagian yang bermasalah?"
    return "Menurutmu, bagian mana yang bermasalah?"


def _rack_match(text):
    if len(text) > 320 or "\n" in text or not re.search(r"\b(?:penyimpanan|rak)\b", text, re.I):
        return None
    return _RACK_REPLY.fullmatch(_split_message(text)[1])


def is_rack_label(source, candidate, start):
    """License only this U in U 型架, never an unrelated Latin word."""
    if not re.match(r"U\s*[型形]架", candidate[start:], re.I):
        return False
    return bool(re.search(r"\brak +(?:berbentuk +)?u\b", source, re.I) or _rack_match(source))


def _rack_issues(source, candidate):
    if not _rack_match(source):
        return []
    errors = []
    rack = _RACK_ZH.search(candidate)
    if not rack:
        errors.append("factory_chat:large_u_rack_missing")
    elif not (re.search(r"(?:沒|没|無|无|缺乏|找不到|不夠|不够)[^，。！？,]{0,8}$", candidate[:rack.start()])
              or re.match(r"\s*(?:不夠|不够|不足|沒有|没有|用完)", candidate[rack.end():])):
        errors.append("factory_chat:rack_availability")
    if not _BUNDLE_ZH.search(candidate):
        errors.append("factory_chat:large_bundle_missing")
    return errors


def _rack_reply(match):
    answer = ("抱歉，" if match["apology"] else "") + ("剛才" if match["time"] else "")
    answer += "沒有大型 U 型架可以放大捆的料"
    if match["where"]:
        speaker = "我們" if match["who"].lower() == "kami" else "我"
        place = "這裡" if match["where"].lower() == "sini" else "那裡"
        answer += f"，所以{speaker}就放在{place}了"
    return answer + ("！" if match["punct"] == "!" else "。")


def _placement_context(source):
    # Use only the last original linked to this reply. A generic group photo,
    # an unrelated speaker or an older placement task is not enough evidence.
    snap = conversation.current_for(source)
    if not snap or not snap.get("entries"):
        return False
    prior = snap["entries"][-1]
    author = snap.get("author")
    if not (snap.get("selection") == "quoted_original" or
            (author and (author == prior.get("author") or author in (prior.get("recipients") or [])))):
        return False
    text = conversation.body(prior.get("text"))
    return bool(_PLACEMENT.search(text) and not _ABSTRACT.search(text))


def _direction(src, tgt):
    return str(src).lower()[:2], str(tgt).lower()[:2]


def direct(source, src, tgt):
    """Closed short turns only. Do not consume additional requests or conditions."""
    text = str(source or "")
    if not text or len(text) > 320 or "\n" in text:
        return ""
    prefix, body, tail = _split_message(text)
    direction = _direction(src, tgt)
    if direction == ("zh", "id"):
        crane = _crane_notice(text)
        if crane:
            return crane
        setting = polishing.direct(body)
        if setting:
            return prefix + setting + tail
        if _QUESTION.fullmatch(body):
            return prefix + _question(body) + tail
        if _NO_RACK.fullmatch(body):
            return prefix + "Tidak ada rak berbentuk U ukuran besar untuk menaruh bundel besar." + tail
        record = records.parse(body, text)
        if record:
            rendered = records.render(record)
            if body.endswith(("!", "！")):
                rendered = rendered.rstrip(".") + "!"
            return prefix + rendered + tail
    if direction == ("id", "zh"):
        mark = material_relations.incoming_mark_translation(body)
        if mark:
            return prefix + mark + tail
        if _REARRANGE.fullmatch(body) and _placement_context(text):
            return prefix + "我馬上重新擺好" + ("！" if body.endswith("!") else "。") + tail
        rack = _RACK_REPLY.fullmatch(body)
        if rack:
            return prefix + _rack_reply(rack) + tail
    return ""


def _clothing_facts(source):
    if not _CLOTHES.search(source):
        return False, False
    breathable = bool(_AIRFLOW.search(source) and not re.search(
        r"涼|凉|冷|不透[氣气]|悶熱|闷热", source))
    addition = bool(_PROPOSAL.search(source) and _VELCRO_ITEM.search(source)
                    and not re.search(r"請|请|麻[煩烦]|記得|记得|務必|务必", source))
    return breathable, addition


def hints(source, src, tgt):
    text = str(source or "")
    direction = _direction(src, tgt)
    lines = []
    if direction == ("zh", "id"):
        if _crane_notice(text):
            lines.append("Preserve the temporary prohibition and the planned power cut for repair. "
                         "Do not imply power has already been disconnected or operation is allowed.")
        question = _QUESTION.fullmatch(_split_message(text)[1])
        if question:
            lines.append("Preserve the question and addressee: " + _question(question.group()))
        record = _record(text)
        if record:
            lines.append("Preserve the ERP record, state and destination: " + records.render(record[1]))
        elif re.search(r"[資资]料(?:已[經经]?|尚未|[還还][沒没]|未)(?:在|到) *[0-9]{3}(?![0-9]|支|公斤|件|kg)", text):
            lines.append("Preserve whether the system data has reached the stated station. "
                         "Do not infer physical arrival. Keep any separate material status.")
        if not record and re.search(r"催(?:一下)?(?:[資资]料|放行)|[資资]料.{0,12}放行.{0,12}催", text):
            lines.append("催資料 concerns following up on data release, not moving material. Preserve the stated "
                         "destination, negation and any pending status; do not guess a different station.")
        breathable, addition = _clothing_facts(text)
        if breathable:
            lines.append("透氣 means air circulates through the fabric (sirkulasi udara yang baik), not merely sejuk.")
        if addition:
            lines.append("加魔鬼氈 is a proposed design change (penambahan perekat velcro), not an order. "
                         "Keep any conditions and optional choices.")
        if _BUNDLE.search(text):
            lines.append("大捆的料 means bundel besar; no change of rod diameter is implied.")
        if _BIG_RACK.search(text):
            lines.append("大型 U 型架 means rak berbentuk U ukuran besar. Preserve the rack separately from the bundle.")
    elif direction == ("id", "zh") and _rack_match(text):
        lines.append("Confirmed placement shorthand: 沒有大型 U 型架可以放大捆的料. "
                     "The rack and bundle are separate, not large-diameter material or storage parts. "
                     "Keep speaker, time, location, apology and emoji when present.")
    elif direction == ("id", "zh") and re.search(r"\b(?:tata|susun) +ulang\b", text, re.I):
        lines.append("tata ulang means 重新擺好 for physical placement or 重新安排 for schedules. "
                     "Keep the current tense. Do not infer the object without evidence.")
    return lines


def _edits(source, candidate, src, tgt):
    """Yield non-overlapping, high-confidence substitutions and their reason."""
    if _direction(src, tgt) != ("zh", "id"):
        return
    question = _QUESTION.fullmatch(_split_message(source)[1]) if _QUESTION.search(source) else None
    if question:
        hit = _STIFF_QUESTION.search(candidate)
        if hit and not re.search(r"\b(?:tidak|tak|belum|bukan|dia|saya|mereka|kami|kita)\s*$", candidate[:hit.start()], re.I):
            yield hit, _question(question.group()), "question_order"
    breathable, addition = _clothing_facts(source)
    if breathable and not re.search(r"sirkulasi|aliran udara|berpori|dilalui udara|menyerap keringat dan", candidate, re.I):
        matches = list(_COOL.finditer(candidate))
        if len(matches) == 1:
            hit = matches[0]
            yield hit, hit["thin"] + "lebih mudah dilalui udara", "fabric_ventilation"
    if addition:
        for hit in _VELCRO_ORDER.finditer(candidate):
            yield hit, hit["indent"] + "Penambahan " + hit["item"] + hit["end"], "proposal_as_order"


def repair(source, candidate, src, tgt):
    source, result = str(source or ""), str(candidate or "")
    if _direction(src, tgt) == ("id", "zh") and result.strip():
        result = material_relations.repair_incoming_marks(source, result)
    if _direction(src, tgt) == ("id", "zh") and result.strip() and _rack_issues(source, result):
        return direct(source, src, tgt) or result
    if _direction(src, tgt) == ("zh", "id") and result.strip():
        if _crane_issues(source, result):
            return _crane_notice(source)
        frame = _record(source)
        if frame and records.issues(frame[1], result):
            return direct(source, src, tgt)
    for hit, replacement, _ in sorted(_edits(source, result, src, tgt), key=lambda edit: -edit[0].start()):
        result = result[:hit.start()] + replacement + result[hit.end():]
    if _direction(src, tgt) == ("id", "zh") and "重新整理" in result:
        rendered = direct(source, src, tgt)
        if rendered and "重新擺好" in rendered:
            result = re.sub(r"我(?:會|会)?(?:馬上|马上|立刻|立即|盡快|尽快)重新整理", "我馬上重新擺好", result, count=1)
    return result


def issues(source, candidate, src, tgt):
    source, candidate = str(source or ""), str(candidate or "")
    problems = ["factory_chat:" + code for _, _, code in _edits(source, candidate, src, tgt)]
    if _direction(src, tgt) == ("zh", "id"):
        problems.extend(_crane_issues(source, candidate))
        frame = _record(source)
        if frame:
            problems.extend(records.issues(frame[1], candidate))
    if _direction(src, tgt) == ("id", "zh"):
        problems.extend(_rack_issues(source, candidate))
    return problems
