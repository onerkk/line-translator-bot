"""Cards that appear in the chat itself: a translation, a question, a choice.

Pure builders returning Flex dictionaries. ``None`` means the content does not
fit a card and the caller should send plain text.
"""
import re

import line_card_design as ui
from line_card_design import short, txt

# What a worker checks twice: a time, a count with its unit, a machine or lot.
_KEY_FACT = re.compile(
    ui.CLOCK.pattern +
    r"|\d+(?:[.,]\d+)?\s?(?:把|支|根|捆|包|箱|張|台|噸|公斤|公尺|米|次|人|kg|KG|mm|cm|ton|bundel|batang|ikat|kotak|lembar|orang|kali|meter)(?![a-zA-Z])"
    r"|(?<![A-Za-z0-9])(?:[A-Z]{1,3}\d{1,4}|\d{5,}|\d[A-Z]\d{5,})(?![A-Za-z0-9])")


def _facts(content, *, size, color, accent, weight="regular", **options):
    """Bold the figures; the sentence itself keeps one colour."""
    marks = list(_KEY_FACT.finditer(content))[:14]
    node = txt(content, size, color, weight=weight, **options)
    if not marks:
        return node
    spans, start = [], 0
    for match in marks:
        if start < match.start():
            spans.append({"type": "span", "text": content[start:match.start()]})
        spans.append({"type": "span", "text": match.group(), "weight": "bold", "color": accent})
        start = match.end()
    if start < len(content):
        spans.append({"type": "span", "text": content[start:]})
    del node["text"]
    node["contents"] = spans
    return node


def card_size(texts):
    """Short replies stay small; a long notice uses the whole width."""
    longest = max((ui.width(text) for text in texts), default=0)
    return "kilo" if longest <= 24 else "mega" if longest <= 330 else "giga"


def _strip(source, target):
    """A thin band from the author's language colour to the reader's."""
    return ui.box([], height="5px", paddingAll="0px", background={
        "type": "linearGradient", "angle": "90deg",
        "startColor": ui.language(source)[1], "endColor": ui.language(target)[1]})


def _quote(text, full):
    if not full:
        return txt("↩ " + short(" ".join(text.split()), 60), "12px", ui.MUTED)
    return ui.box([
        ui.box([], width="3px", backgroundColor="#A9B2D0", cornerRadius="2px"),
        ui.box([txt("回覆 / Membalas", "10px", ui.MUTED, weight="bold"),
                txt(text, "13px", ui.INK_SOFT, margin="1px", maxLines=3)], flex=1)],
        "horizontal", spacing="9px", backgroundColor=ui.MIST, cornerRadius="9px", paddingAll="9px")


def _words(lang, text, options, aside=""):
    _, accent, _ = ui.language(lang)
    latin = lang not in ("zh", "ja", "ko")
    large = options.get("emphasis", True)
    size = ("17px" if latin else "18px") if large else "15px"
    if not options.get("span", True):
        return ui.section(lang, text, aside=aside, size=size)
    block = ui.section(lang, "—", aside=aside, size=size)
    block["contents"] = block["contents"][:1] + [
        _facts(part, size=size, color=ui.INK_SOFT if latin else ui.INK, accent=accent,
               weight="regular" if latin else "bold", margin="8px", lineSpacing="5px") for part in ui.pieces(text)]
    return block


def translation_bubble(original, translations, source, *, sender="", quoted="", options=None, size=None):
    """The translated words first and large; what was typed stays below to check."""
    options = options or {}
    translations = [(lang, text) for lang, text in translations if str(text or "").strip()]
    if not translations:
        return None
    size = size or (card_size([original] + [text for _, text in translations]) if options.get("dynsize", True) else "mega")
    body = []
    if quoted:
        body.append(_quote(quoted, options.get("quote", True)))
    for index, (lang, text) in enumerate(translations):
        body.append(_words(lang, text, options, sender if index == 0 else ""))
    card = {"type": "bubble", "size": size}
    if options.get("header", True):
        card["header"] = _strip(source, translations[-1][0])
    card["body"] = ui.box(body, paddingAll="16px", spacing="14px", backgroundColor=ui.PAPER)
    card["footer"] = ui.box([txt(part, "13px" if options.get("emphasis", True) else "14px", ui.MUTED)
                             for part in ui.pieces(original)],
                            paddingAll="12px", paddingStart="16px", paddingEnd="16px", spacing="6px", backgroundColor=ui.MIST)
    return card if ui.fits(card) else None


def translation_carousel(original, translations, source, *, sender="", quoted="", options=None):
    """One page per reader language, for groups that asked to swipe."""
    pages = [translation_bubble(original, [pair], source, sender=sender, quoted=quoted, options=options, size="mega")
             for pair in translations[:12]]
    carousel = {"type": "carousel", "contents": pages}
    return carousel if pages and all(pages) and ui.fits(carousel) else None


def image_question(message_id, assets=""):
    """A photo arrived. One question, one button; silence means no."""
    return ui.bubble(
        head=ui.header("photo", "翻譯這張圖？", "TERJEMAHKAN?", assets),
        body=[ui.box([
            txt("只翻譯上面那張圖，不需要就不用按。", "14px", ui.INK_SOFT),
            txt("Hanya gambar di atas. Lewati jika tidak perlu.", "13px", ui.MUTED, margin="3px")]),
            ui.primary("翻譯圖片 / Terjemahkan", ui.postback("翻譯圖片 / Terjemahkan", "img_translate=" + str(message_id))),
            txt("1 分鐘內有效 / Berlaku 1 menit", "11px", ui.MUTED, align="center")], gap="13px")


# -- choosing languages ------------------------------------------------------
_NATIVE = {"zh": "Mandarin", "id": "Indonesia", "vi": "Tiếng Việt", "th": "ไทย", "en": "English",
           "ja": "日本語", "ko": "한국어", "hi": "हिन्दी", "tl": "Filipino"}


def _tile(flag, name, native, action, active=False):
    """A language as a large key; the chosen ones are lit."""
    ink, sub = (ui.PAPER, ui.GOLD) if active else (ui.INK, ui.MUTED)
    contents = [txt(flag, "20px", ink, flex=0),
                ui.box([ui.one_line(name, "15px", ink, weight="bold"),
                        ui.one_line("✓ " + native if active else native, "11px", sub)], flex=1)]
    look = ({"background": {"type": "linearGradient", "angle": "160deg", "startColor": "#6557E0", "endColor": "#3F34AE"},
             "backgroundColor": ui.INDIGO, "borderColor": ui.INDIGO} if active
            else {"backgroundColor": ui.PAPER, "borderColor": "#D5DAEA"})
    return ui.row(contents, spacing="7px", height="54px", flex=1, cornerRadius="13px", borderWidth="1px",
                  paddingStart="10px", paddingEnd="7px", action=action, **look)


def _grid(tiles):
    rows = []
    for index in range(0, len(tiles), 2):
        pair = tiles[index:index + 2]
        rows.append(ui.box(pair if len(pair) == 2 else pair + [ui.box([], flex=1)], "horizontal", spacing="8px"))
    return ui.box(rows, spacing="8px")


def language_panel(current, choices, names, *, banner="", good=True, speech=False, assets=""):
    """Tap to add or remove a language; the state is visible on the keys."""
    def action(code):
        verb, idn = ("移除", "Hapus") if code in current else ("加入", "Tambah")
        return ui.postback(verb + " " + names.get(code, code), "action=langtoggle&v=" + code,
                           displayText=verb + " " + names.get(code, code) + " / " + idn + " " + _NATIVE.get(code, code))
    body = []
    if banner:
        body.append(ui.panel([txt(banner, "14px", ui.TEAL if good else ui.AMBER, weight="bold")],
                             ui.TEAL_TINT if good else ui.AMBER_TINT, paddingAll="11px"))
    body += [
        ui.box([txt("點一下加入或移除（管理員）", "14px", ui.INK, weight="bold"),
                txt("Ketuk untuk menambah atau menghapus (admin)", "12px", ui.MUTED, margin="2px")]),
        _grid([_tile(ui.FLAGS.get(code, "🌐"), names.get(code, code), _NATIVE.get(code, code.upper()), action(code), code in current)
               for code in choices])]
    foot = [
        txt("目前 中文 ⇄ " + "、".join(names.get(code, code) for code in current), "12px", ui.INDIGO, weight="bold"),
        txt("朗讀譯文：" + ("開啟 / aktif" if speech else "關閉 / nonaktif") + "　更多設定：/群組設定", "11px", ui.MUTED)]
    return ui.bubble(head=ui.header("translate", "翻譯語言", "BAHASA GRUP", assets), body=body, foot=foot, gap="13px")


def welcome(names, *, assets=""):
    """First card in a new group: pick the pair and start."""
    def pair(code):
        return _tile(ui.FLAGS.get(code, "🌐"), names.get(code, code), _NATIVE[code],
                     ui.postback("中文 ⇄ " + names.get(code, code), "action=onboard_lang&v=" + code,
                                 displayText="中文 ⇄ " + names.get(code, code) + " / " + _NATIVE[code]))
    several = _tile("💬", "三種語言", "中＋印＋越", ui.postback(
        "中文＋印尼＋越南", "action=onboard_lang&v=id,vi", displayText="中文＋印尼文＋越南文 / 3 bahasa"))
    more = _tile("🌐", "更多語言", "Bahasa lain", ui.postback(
        "更多語言", "action=langpanel", displayText="開啟語言設定 / Buka pengaturan bahasa"))
    return ui.bubble(
        head=ui.header("translate", "選擇翻譯語言", "PILIH BAHASA", assets),
        body=[ui.box([txt("中文要和哪個語言互譯？管理員點一下就開始。", "15px", ui.INK, weight="bold"),
                      txt("Admin: ketuk bahasa pasangan Mandarin untuk mulai.", "13px", ui.MUTED, margin="3px")]),
              _grid([pair(code) for code in ("id", "vi", "th", "tl")] + [several, more])],
        foot=[txt("之後要改：輸入「設定」　全部功能：/說明", "11px", ui.MUTED),
              txt("Ubah nanti: ketik 設定. Semua fitur: /help", "11px", ui.MUTED)], gap="13px")


def group_status(rows, targets, names, *, assets=""):
    """What the bot does in this group, one switch per line.

    ``rows`` holds (Chinese, Indonesian, state, tone); tone is on, off or ask."""
    looks = {"on": (ui.TEAL, ui.TEAL_TINT), "off": (ui.MUTED, "#E9ECF5"), "ask": (ui.AMBER, ui.AMBER_TINT)}
    lines = []
    for chinese, indonesian, state, tone in rows:
        accent, tint = looks[tone]
        lines += [ui.rule()] if lines else []
        lines.append(ui.row([ui.box([txt(chinese, "15px", ui.INK, weight="bold"),
                                     txt(indonesian, "11px", ui.MUTED, margin="1px")], flex=1),
                             ui.pill(state, accent, tint)], paddingTop="9px", paddingBottom="9px"))
    pairs = ui.box([ui.pill("中文", ui.INDIGO, ui.INDIGO_TINT), txt("⇄", "15px", ui.MUTED, flex=0, gravity="center")] +
                   [ui.pill(names.get(code, code), *ui.language(code)[1:]) for code in targets[:3]], "horizontal", spacing="6px")
    more = [txt("另有：" + "、".join(names.get(code, code) for code in targets[3:]), "12px", ui.MUTED)] if targets[3:] else []
    return ui.bubble(head=ui.header("translate", "翻譯狀態", "STATUS GRUP", assets),
                     body=[ui.box([pairs] + more, spacing="6px"), ui.box(lines)],
                     foot=[txt("改語言：/設定　改開關：/群組設定（管理員）", "11px", ui.MUTED),
                           txt("Ubah: /panel atau /liff (admin)", "11px", ui.MUTED)], gap="8px")


# -- invitations and pictures ------------------------------------------------
def form_invitation(title_zh, title_id, fields, url, *, assets=""):
    return ui.bubble(
        head=ui.header("form", "請填寫表單", "ISI FORMULIR", assets),
        body=[ui.box([txt(short(title_zh, 200), "19px", ui.INK, weight="bold"),
                      txt(short(title_id, 200), "15px", ui.INK_SOFT, margin="4px")]),
              ui.box([ui.pill(str(fields) + " 個欄位 / " + str(fields) + " kolom", ui.INDIGO, ui.INDIGO_TINT)], "horizontal"),
              ui.primary("開始填寫 / Isi formulir", {"type": "uri", "label": "開始填寫 / Isi formulir", "uri": url})],
        gap="13px")


def context_picture(title, preview, url):
    """An illustration beside a translation; the text remains authoritative."""
    body = [txt(title, "17px", ui.INK, weight="bold")]
    if preview:
        body.append(txt(preview, "14px", ui.INK_SOFT, maxLines=6))
    body.append(txt("圖片只是輔助，以譯文為準 / Gambar hanya pelengkap", "11px", ui.MUTED))
    card = ui.bubble(body=body, gap="8px")
    card["hero"] = ui.image("", url, ratio="1200:630", aspectMode="cover")
    return card
