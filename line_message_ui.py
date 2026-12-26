"""Reminder and confirmation cards; builders are pure and perform no cloud reads.

The words come first, then the one button. Shared parts, colours and artwork
live in ``line_card_design``.
"""
import re
from datetime import datetime, timedelta, timezone

import line_card_design as ui
from line_card_design import short, txt

_TAIWAN = timezone(timedelta(hours=8))


def reminder_sections(record):
    """Explicit language slots; legacy mixed text is never guessed or split."""
    mode = record.get("language_mode", "original")
    if mode == "original":
        return [("original", "原文 / Teks asli", record["content"])]
    return [(lang, label, record["content_" + lang])
            for lang, label in (("zh", "繁體中文"), ("id", "BAHASA INDONESIA"))
            if mode in ("bilingual", lang) and record.get("content_" + lang)]


def scheduled_reminder_message(record, *, assets=""):
    """Content leads. The scheduled send time is always separate from the event."""
    scheduled = datetime.strptime(record["local_time"], "%Y-%m-%dT%H:%M")
    weekdays_zh = ("週一", "週二", "週三", "週四", "週五", "週六", "週日")
    weekdays_id = ("Senin", "Selasa", "Rabu", "Kamis", "Jumat", "Sabtu", "Minggu")
    mode = record["mention_mode"]
    audience = ("全體成員 / Semua anggota" if mode == "all" else
                "指定 " + str(len(record["user_ids"])) + " 位 / " + str(len(record["user_ids"])) + " anggota terpilih"
                if mode == "users" else "")
    group = short(record.get("group_name") or "群組 / Grup", 64)
    sections = reminder_sections(record)
    footer = [
        ui.meta(assets, "calendar", [
            txt("排程發送 / Jadwal kirim", "11px", "#49468D", weight="bold"),
            txt(scheduled.strftime("%Y.%m.%d  %H:%M") + " · " + weekdays_zh[scheduled.weekday()] +
                " / " + weekdays_id[scheduled.weekday()], "12px", "#334265", margin="3px"),
            txt("台灣時間 / Waktu Taiwan · UTC+8", "11px", ui.MUTED, margin="2px")]),
        {"type": "separator", "color": "#DFE3F1"},
        ui.meta(assets, "group", [
            txt(group + (" · " + audience if audience else ""), "11px", "#465471")]),
    ]
    return ui.message(
        "提醒 / Pengingat｜" + " / ".join(" ".join(content.split()) for _, _, content in sections),
        ui.bubble(head=ui.header("reminder", "提醒通知", "PENGINGAT", assets),
                  body=[ui.section(lang, content, label) for lang, label, content in sections], foot=footer))


# -- confirmations -----------------------------------------------------------
def _language_of(text):
    return "zh" if re.search(r"[\u3400-\u9fff]", str(text or "")) else "id"


def notice_sections(record):
    """The notice in every language it was written or translated into."""
    original = str(record.get("original") or "")
    source = record.get("src") or _language_of(original)
    sections = [(source, original)] if original.strip() else []
    # Several targets arrive as "[id] ...\n[vi] ..."; keep each under its own name.
    translated = str(record.get("translated") or "").strip()
    parts = re.split(r"(?:^|\n)\[([a-z]{2})\]\s+", translated)
    if parts[0].strip():
        sections.append((record.get("tgt") or ("id" if source == "zh" else "zh"), parts[0].strip()))
    sections += [(lang, body.strip()) for lang, body in zip(parts[1::2], parts[2::2]) if body.strip()]
    return sections


def _audience(record):
    if record.get("recipient_scope") == "mentioned":
        count = str(len(set(record.get("recipient_ids", [])) - {record.get("sender_id")}))
        return "追蹤：指定 " + count + " 人 / " + count + " anggota terpilih"
    return "追蹤：全群 / Seluruh grup" if record.get("recipient_scope") == "all" else ""


def notice_footer(token, buttons):
    """One large answer; managing controls stay quieter underneath."""
    answer, manage = [], []
    for label, action in buttons:
        if action == "factory_help":
            continue
        data = ui.postback(label, "action=" + action + "&token=" + token)
        if action == "factory_ack":
            answer.append(ui.primary(label, data))
        else:
            manage.append(ui.secondary(label, data, ui.ROSE if action == "factory_stop" else ui.INDIGO))
    contents = answer
    if manage:
        contents.append(ui.box(manage, "horizontal", spacing="8px"))
    return ui.box(contents, spacing="9px", paddingAll="14px", paddingStart="18px", paddingEnd="18px", backgroundColor=ui.MIST)


def _names(title, names, accent, tint, limit=24):
    """People as name tags. A long roster keeps its count and lists the rest."""
    shown = [short(name, 20) for name in names[:limit]]
    rows, width, line = [], 0, []
    for name in shown:
        size = 28 + sum(13 if ord(ch) > 0x2e80 else 7.6 for ch in name)
        if line and width + size > 246:
            rows.append(line)
            line, width = [], 0
        line.append(ui.pill(name, accent, tint))
        width += size
    if line:
        rows.append(line)
    contents = [ui.row([ui.dot(accent, "8px"), txt(title, "12px", accent, weight="bold", margin="7px")])]
    contents += [ui.box(tags, "horizontal", spacing="6px", margin="7px") for tags in rows]
    if len(names) > limit:
        rest = len(names) - limit
        contents.append(txt("另有 " + str(rest) + " 人 / " + str(rest) + " orang lagi", "11px", ui.MUTED, margin="6px"))
    return ui.box(contents)


def _tally(done, total, caption):
    share = str(round(100 * done / total) if total else 0) + "%"
    return ui.panel([
        ui.row([txt(str(done) + " / " + str(total), "32px", ui.TEAL, weight="bold", flex=1),
                txt(share, "20px", ui.TEAL, weight="bold", flex=0)]),
        txt(caption, "11px", ui.MUTED, margin="2px"),
        ui.box([ui.progress(done, total)], margin="11px")], ui.TEAL_TINT)


def receipt_parts(view):
    """Who has answered and who has not; an incomplete roster is always said."""
    done, waiting = view["understood"], view["pending"]
    parts = [_tally(len(done), len(done) + len(waiting), "已了解 / Sudah paham")]
    if waiting:
        known = "指定成員" if view.get("selected") else "已知成員"
        parts.append(_names(known + "未回覆 / Belum menjawab · " + str(len(waiting)), waiting, ui.AMBER, ui.AMBER_TINT))
    if done:
        parts.append(_names("已了解 / Sudah paham · " + str(len(done)), done, ui.TEAL, ui.TEAL_TINT))
    tones = {"info": ui.INDIGO, "warn": ui.AMBER, "ok": ui.TEAL, "stop": ui.ROSE}
    parts += [ui.box([ui.box([], width="3px", backgroundColor=tones[tone], cornerRadius="2px"), txt(line, "11px", ui.MUTED, flex=1)],
                     "horizontal", spacing="9px") for tone, line in view.get("notes", ())]
    return parts


def notice_card(token, text, record, footer, view=None, *, assets=""):
    """The notice itself. A repeated reminder adds who is still missing."""
    sections = notice_sections(record) or [(_language_of(text), text)]
    body = []
    for lang, content in sections:
        if len(content.encode("utf-16-le")) > 6800:
            body.append(ui.section(lang, short(content, 3300)))
            body.append(txt("此處為摘要，完整內容見原通知。\nLihat pesan awal untuk teks lengkap.", "11px", ui.MUTED))
        else:
            body.append(ui.section(lang, content))
    if view:
        body.append(ui.rule())
        body += receipt_parts(view)
    sender = " · ".join(filter(None, (short(str(record.get("sender_name") or ""), 40), "#" + token[:6])))
    facts = [txt(line, "11px", "#465471") for line in (_audience(record), "發起人 / Pengirim · " + sender) if line]
    footer = dict(footer, contents=[ui.meta(assets, "group", facts)] + footer["contents"])
    title, subtitle = ("作業確認提醒", "MOHON JAWABAN") if view else ("作業確認", "KONFIRMASI")
    card = ui.bubble(head=ui.header("confirm", title, subtitle, assets), body=body)
    card["footer"] = footer
    return card


def receipt_message(view, record, *, assets=""):
    """Answer to 查看回覆: the tally, then the names. It never posts the notice
    itself again; its number is enough for the sender who asked."""
    token = str(record.get("token") or "")
    foot = [ui.meta(assets, "group", [
        txt("發起人 / Pengirim · " + short(view.get("sender") or "—", 40) + " · #" + short(token[:6], 6), "11px", "#465471")])]
    return ui.message(
        "回覆狀態 " + str(len(view["understood"])) + "/" + str(len(view["understood"]) + len(view["pending"])) +
        "｜Status jawaban #" + short(token[:6], 6),
        ui.bubble(head=ui.header("confirm", "回覆狀態", "STATUS JAWABAN", assets), body=receipt_parts(view), foot=foot, gap="14px"))


def stopped_message(record, stopped_at):
    """A small, bilingual tracking receipt; no AI, image or profile request."""
    token = short(str(record.get("token") or "")[:6], 6)
    stopped = datetime.fromtimestamp(stopped_at, _TAIWAN)
    mark = ui.box([ui.box([], width="12px", height="12px", cornerRadius="3px", backgroundColor=ui.ROSE)],
                  width="38px", height="38px", cornerRadius="19px", backgroundColor=ui.ROSE_TINT,
                  justifyContent="center", alignItems="center")
    return ui.message("已停止作業追蹤｜Pemantauan dihentikan #" + token, {
        "type": "bubble", "size": "kilo",
        "header": ui.box([], height="5px", paddingAll="0px", background={
            "type": "linearGradient", "angle": "90deg", "startColor": ui.NIGHT, "endColor": ui.NIGHT_END}),
        "body": ui.box([
            ui.row([mark, ui.box([
                txt("已停止作業追蹤", "17px", ui.INK, weight="bold"),
                txt("Pemantauan dihentikan", "12px", ui.MUTED, margin="1px")], flex=1)], spacing="12px"),
            ui.rule(margin="14px"),
            txt("本次追蹤提前結束，不再提醒。", "13px", ui.INK_SOFT, margin="13px"),
            txt("Pemantauan konfirmasi diakhiri lebih awal. Tidak ada pengingat lanjutan.", "12px", ui.MUTED, margin="3px"),
            txt("確認紀錄保留 / Catatan tetap tersimpan", "11px", ui.TEAL, weight="bold", margin="11px"),
            txt("#" + token + " · " + stopped.strftime("%m/%d %H:%M") + " · UTC+8", "11px", ui.MUTED, margin="2px"),
        ], paddingAll="16px", backgroundColor=ui.PAPER)})


def completion_message(record, recipient_count, completed_at, *, assets=""):
    """A compact completion receipt; input is a committed snapshot.

    This confirms receipt of a notice, never execution of the actual work.
    All dynamic text is bounded in UTF-16 units before it reaches LINE.
    """
    token = short(str(record.get("token") or "")[:6], 6)
    completed = datetime.fromtimestamp(completed_at, _TAIWAN)
    original = short(" ".join(str(record.get("original") or "").split()), 96)
    translated = short(" ".join(str(record.get("translated") or "").split()), 150)
    count = str(recipient_count)
    summary = [txt("通知摘要 / Ringkasan", "11px", ui.INDIGO, weight="bold")]
    if original:
        summary.append(txt(original, "15px", ui.INK, weight="bold", margin="5px"))
    if translated:
        summary.append(txt(re.sub(r"(^|\s)\[[a-z]{2}\]\s+", r"\1", translated), "13px", ui.MUTED, margin="4px"))
    scope = "依本通知目標名單核對。\nBerdasarkan daftar penerima pemberitahuan ini."
    if record.get("recipient_scope") != "mentioned" and record.get("roster_basis") == "known_chat_members":
        scope = "依本通知已列入的目標名單核對，未涵蓋尚未辨識的群組成員。\nHanya penerima yang tercantum; anggota yang belum dikenali tidak termasuk."
    return ui.message(
        "目標人員已全員確認完畢（" + count + "/" + count + "）｜Semua penerima telah mengonfirmasi #" + token,
        ui.bubble(
            head=ui.header("complete", "全員確認完畢", "SUDAH LENGKAP", assets),
            body=[_tally(int(recipient_count), int(recipient_count), "已確認 / Terkonfirmasi"), ui.box(summary)],
            foot=[
                ui.meta(assets, "calendar", [
                    txt("確認完成時間 / Waktu konfirmasi", "11px", "#49468D", weight="bold"),
                    txt(completed.strftime("%Y/%m/%d  %H:%M") + " · UTC+8", "12px", "#334265", margin="3px")]),
                {"type": "separator", "color": "#DFE3F1"},
                ui.meta(assets, "group", [
                    txt("發起人 / Pengirim · " + short(record.get("sender_name") or "—", 48) + " · #" + token, "11px", "#465471"),
                    txt(scope, "11px", ui.MUTED, margin="3px")]),
            ]))
