"""One visual language for every LINE card this bot sends.

A card opens with a gold object on a night sky that says what kind of message
it is, then shows the one thing to read and the one thing to press. The scheme
is the reminder card the owner approved on 2026-12-22, carried to every card.

Builders are pure: no network, no clock and no bot state. Every colour, size
and label row used by a card comes from here, so a change is made once.
Look at the result with ``python tests/flex_preview.py``.
"""
from __future__ import annotations

import json
import os
import re

DESIGN_BUILD_ID = "2026-12-26.1-night-and-gold"

# -- palette ---------------------------------------------------------------
NIGHT, NIGHT_END = "#0C0B3D", "#5147CF"
GOLD, HAZE = "#FFCB68", "#D4D7FF"
PAPER, MIST, LINE = "#FFFFFF", "#F4F6FD", "#E2E6F1"
INK, INK_SOFT, MUTED = "#171F3A", "#25304B", "#586481"
INDIGO, INDIGO_TINT = "#4F42C5", "#EEECFF"
TEAL, TEAL_TINT = "#007668", "#E1F7F2"
AMBER, AMBER_TINT = "#9A5B00", "#FFF3DA"
ROSE, ROSE_TINT = "#B02A4C", "#FDEBEF"

# Each language keeps one colour everywhere: chip, highlighted times, tile.
LANGUAGES = {
    "zh": ("繁體中文", INDIGO, INDIGO_TINT),
    "id": ("BAHASA INDONESIA", TEAL, TEAL_TINT),
    "vi": ("TIẾNG VIỆT", "#B4480C", "#FFEEE2"),
    "th": ("ภาษาไทย", "#1F5FBF", "#E5EFFF"),
    "en": ("ENGLISH", "#2F4E86", "#E6EDF8"),
    "ja": ("日本語", "#B02A4C", "#FDEBEF"),
    "ko": ("한국어", "#0B6785", "#E0F3F9"),
    "hi": ("हिन्दी", "#9A5B00", "#FFF3DA"),
    "tl": ("FILIPINO", "#83399F", "#F6E9FB"),
}
FLAGS = {"zh": "🇹🇼", "id": "🇮🇩", "vi": "🇻🇳", "th": "🇹🇭", "en": "🇬🇧",
         "ja": "🇯🇵", "ko": "🇰🇷", "hi": "🇮🇳", "tl": "🇵🇭"}

ART = {
    "reminder": "reminder-orbit-v1.jpg",
    "confirm": "card-confirm-v1.jpg",
    "complete": "card-complete-v1.jpg",
    "workorder": "card-workorder-v1.jpg",
    "translate": "card-translate-v1.jpg",
    "help": "card-help-v1.jpg",
    "photo": "card-photo-v1.jpg",
    "form": "card-form-v1.jpg",
}

# LINE refuses a bubble over 30 KB, a carousel over 50 KB and a text component
# over 2,000 characters, and a refused card is a message nobody receives.
BUBBLE_BYTES, CAROUSEL_BYTES, TEXT_UNITS = 28_000, 46_000, 1_900


def asset_base():
    """HTTPS address of the bundled artwork, or "" when none is configured."""
    for key in ("RENDER_EXTERNAL_URL", "PUBLIC_URL"):
        origin = os.environ.get(key, "").strip().rstrip("/")
        if len(origin) <= 273 and re.fullmatch(
                r"https://(?:[a-z0-9][a-z0-9-]{0,62}\.)+[a-z]{2,63}(?::443)?", origin, re.I):
            return origin + "/static/"
    return ""


# -- text ------------------------------------------------------------------
def short(value, units):
    """Cut to LINE's UTF-16 length without splitting a character."""
    raw = str(value or "").encode("utf-16-le")
    return str(value or "") if len(raw) <= units * 2 else raw[:(units - 1) * 2].decode("utf-16-le", errors="ignore") + "…"


def pieces(value, units=TEXT_UNITS):
    """Split long content into components LINE accepts; nothing is dropped."""
    text, result = str(value or ""), []
    while text:
        head = text.encode("utf-16-le")[:units * 2].decode("utf-16-le", errors="ignore")
        if len(head) < len(text):
            cut = max(head.rfind(mark) + 1 for mark in ("\n", "。", ". ", "！", "？", "，", " "))
            head = head[:cut] if cut > len(head) // 2 else head
        result.append(head.strip("\n") or " ")
        text = text[len(head):]
    return result


def txt(text, size="sm", color=INK_SOFT, **options):
    return dict(type="text", text=text or "—", size=size, color=color, wrap=True, **options)


def width(text):
    """Rough length in full-width characters, for choosing a size that fits."""
    return sum(1 if ord(ch) > 0x2e80 else 0.58 for ch in str(text or ""))


def fitted(text, pixels, sizes):
    """The largest listed size at which the words stay on one line."""
    return next((size for size in sizes if width(text) * float(size[:-2]) <= pixels), sizes[-1])


def one_line(text, size, color, **options):
    """A label that never breaks onto a second line. LINE may shrink it on
    phones with large lettering, but only as a best effort, so the given size
    must already fit."""
    return dict(type="text", text=text or "—", size=size, color=color, adjustMode="shrink-to-fit", **options)


# Times decide whether people arrive; they are the only words given a colour.
# Unpunctuated numbers and decimals need an explicit time cue. The pattern is
# repeated in static/admin_reminders.js for the editor preview.
CLOCK = re.compile(
    r"(?<![a-zA-Z0-9:：])(?:[01]?[0-9]|2[0-3])[:：][0-5][0-9](?![a-zA-Z0-9:：])"
    r"|(?:(?<=\bpukul )|(?<=\bjam ))(?:[01]?[0-9]|2[0-3])\.[0-5][0-9](?![a-zA-Z0-9])"
    r"|(?:(?<=早上)|(?<=上午)|(?<=下午)|(?<=晚上))(?:[01][0-9]|2[0-3])[0-5][0-9](?![a-zA-Z0-9])",
    re.I)


def paragraph(content, *, size, color, accent, weight="regular", clocks=True, **options):
    node = txt(content, size, color, weight=weight, **options)
    marks = list(CLOCK.finditer(content)) if clocks else []
    # Bound the number of spans for long schedules. Keep every character even
    # when styling a time-dense notice would exceed the Flex JSON budget.
    if 0 < len(marks) <= 8:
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


# -- small parts -----------------------------------------------------------
def box(contents, layout="vertical", **style):
    return dict(type="box", layout=layout, contents=contents, **style)


def row(contents, **style):
    return box(contents, "horizontal", **{"alignItems": "center", **style})


def dot(color, size="6px"):
    return box([], width=size, height=size, cornerRadius="%gpx" % (float(size[:-2]) / 2), backgroundColor=color)


def rule(**style):
    return dict(type="separator", color=LINE, **style)


def chip(label, accent, tint, **style):
    return row([dot(accent), txt(label, "11px", accent, flex=0, margin="6px", weight="bold")],
               flex=0, backgroundColor=tint, cornerRadius="16px", paddingAll="4px",
               paddingStart="9px", paddingEnd="9px", **style)


def pill(label, accent, tint, **style):
    return box([txt(label, "13px", accent, weight="bold")], flex=0, backgroundColor=tint, cornerRadius="8px",
               paddingAll="5px", paddingStart="10px", paddingEnd="10px", **style)


def image(name, assets, size="full", ratio="1:1", **options):
    return dict(type="image", url=assets + name, size=size, aspectRatio=ratio, animated=False, **options)


# -- the header ------------------------------------------------------------
def header(kind, title, subtitle, assets="", note=""):
    """Artwork plus a native title, readable even when no picture can load."""
    size = "23px" if kind == "reminder" else fitted(title, 150, ("23px", "21px", "19px", "17px", "15px"))
    room = {} if kind == "reminder" else {"paddingEnd": "130px"}
    # The reminder's text nodes stay exactly as approved; newer titles must also
    # survive a phone with large lettering, so they shrink instead of wrapping.
    line = txt if kind == "reminder" else one_line
    lines = [line(title, size, PAPER, weight="bold"),
             row([box([], width="15px", height="3px", cornerRadius="2px", backgroundColor=GOLD),
                  line(subtitle, "12px", HAZE, weight="bold", margin="6px")], margin="4px")]
    if note:
        lines.append(txt(note, "11px", HAZE, margin="7px"))
    label = box(lines, justifyContent="center", paddingStart="20px", **room)
    frame = box([], paddingAll="0px", backgroundColor=NIGHT)
    if assets:
        frame["contents"].append(image(ART[kind], assets, ratio="3:1", aspectMode="cover", backgroundColor=NIGHT))
        label.update(position="absolute", offsetStart="0px", offsetEnd="0px", offsetTop="0px", offsetBottom="0px")
    else:
        frame["background"] = {"type": "linearGradient", "angle": "115deg", "startColor": NIGHT, "endColor": NIGHT_END}
        label.update(paddingTop="16px", paddingBottom="16px")
        label.pop("paddingEnd", None)
    frame["contents"].append(label)
    return frame


# -- body parts ------------------------------------------------------------
def language(code):
    return LANGUAGES.get(code, (str(code or "").upper() or "—", INDIGO, INDIGO_TINT))


def section(lang, content, label=None, *, aside="", size=None, clocks=True, **style):
    """A language chip, a hairline and the words. Chinese is set heavier
    because its strokes carry less weight at the same size."""
    name, accent, tint = language(lang)
    latin = lang not in ("zh", "ja", "ko", "original")
    top = [chip(label or name, accent, tint),
           box([], height="1px", margin="10px", backgroundColor=LINE, flex=1)]
    if aside:
        top.append(txt(short(aside, 24), "11px", MUTED, flex=0, margin="8px"))
    words = [paragraph(part, size=size or ("17px" if latin else "18px"), color=INK_SOFT if latin else INK,
                       accent=accent, weight="regular" if latin else "bold", clocks=clocks, margin="8px", lineSpacing="5px")
             for part in pieces(content)]
    return box([row(top)] + words, **style)


def meta(assets, icon, lines):
    """A quiet footer fact with its icon."""
    contents = [box(lines, flex=1)]
    if assets:
        contents.insert(0, box([image("reminder-" + icon + "-v1.png", assets)], width="16px"))
    return row(contents, alignItems="flex-start", spacing="9px")


def progress(done, total, color=TEAL):
    """One segment per person up to twelve, a continuous bar beyond that."""
    done, total = max(0, int(done)), max(1, int(total))
    if total <= 12:
        return row([box([], height="7px", flex=1, cornerRadius="4px",
                        backgroundColor=color if index < done else LINE) for index in range(total)], spacing="4px")
    filled = round(100 * min(done, total) / total)
    parts = [box([], height="7px", flex=weight, cornerRadius="4px", backgroundColor=paint)
             for weight, paint in ((filled, color), (100 - filled, LINE)) if weight]
    return row(parts, spacing="2px")


def panel(contents, tint=MIST, **style):
    return box(contents, **{"backgroundColor": tint, "cornerRadius": "12px", "paddingAll": "14px", **style})


# -- actions ---------------------------------------------------------------
def primary(label, action, color=TEAL, glow="#0AA08C", **style):
    """The one thing to press: full width, 52 px high, text never cut."""
    return box([one_line(label, "18px", PAPER, weight="bold", align="center")],
               height="52px", justifyContent="center", cornerRadius="13px", paddingStart="12px", paddingEnd="12px",
               backgroundColor=color, background={"type": "linearGradient", "angle": "180deg",
                                                  "startColor": glow, "endColor": color},
               action=action, **style)


def secondary(label, action, color=INDIGO, **style):
    """A quieter button. "中文/Indonesia" becomes two lines, so a phone never cuts it."""
    upper, slash, lower = str(label or "").partition("/")
    lines = [one_line(upper.strip(), "15px", color, weight="bold", align="center")]
    if slash and lower.strip():
        lines.append(one_line(lower.strip(), "11px", MUTED, align="center"))
    return box(lines, height="48px", justifyContent="center", flex=1, cornerRadius="13px", paddingStart="6px",
               paddingEnd="6px", backgroundColor=PAPER, borderWidth="1px", borderColor="#CFD5E8", action=action, **style)


def postback(label, data, **extra):
    return dict(type="postback", label=short(label, 20), data=data, **extra)


# -- whole cards -----------------------------------------------------------
def bubble(size="mega", *, head=None, body=(), foot=None, gap="17px"):
    card = {"type": "bubble", "size": size}
    if head:
        card["header"] = head
    card["body"] = box(list(body), paddingAll="18px", spacing=gap, backgroundColor=PAPER)
    if foot:
        card["footer"] = box(list(foot), paddingAll="14px", paddingStart="18px", paddingEnd="18px",
                             spacing="9px", backgroundColor=MIST)
    return card


def weight(contents):
    return len(json.dumps(contents, ensure_ascii=False).encode("utf-8"))


def fits(contents):
    return weight(contents) <= (CAROUSEL_BYTES if contents.get("type") == "carousel" else BUBBLE_BYTES)


def words(node):
    """Every visible word of a card, one component per line."""
    if isinstance(node, list):
        return "\n".join(filter(None, map(words, node)))
    if not isinstance(node, dict):
        return ""
    if node.get("type") == "text":
        return "".join(span["text"] for span in node["contents"]) if node.get("contents") else node.get("text", "")
    return "\n".join(filter(None, (words(value) for key, value in node.items() if key != "action")))


def message(alt, contents):
    return {"type": "flex", "altText": short(" ".join(str(alt or "").split()), 350) or "LINE", "contents": contents}
