"""Draw LINE Flex Messages as HTML, so a card can be looked at before it is sent.

Sizes follow LINE's own Flex simulator stylesheet. The page is a development
tool: it needs no network, no LINE account and is never served by the bot.

    python tests/flex_preview.py out.html cards.json [--width 360] [--scale 1.0]

``cards.json`` is a list of ``{"name": ..., "contents": <bubble or carousel>}``.
"""
from __future__ import annotations

import html
import json
import re
import sys

TEXT = dict(xxs=11, xs=13, sm=14, md=16, lg=19, xl=22, xxl=29, **{"3xl": 35, "4xl": 48, "5xl": 74})
SPACE = dict(none=0, xs=2, sm=4, md=8, lg=12, xl=16, xxl=20)
BORDER = dict(none=0, light=0.5, normal=1, medium=2, **{"semi-bold": 3}, bold=4)
IMAGE = dict(xxs=40, xs=60, sm=80, md=100, lg=120, xl=140, xxl=160, **{"3xl": 180, "4xl": 200, "5xl": 220})
WIDTH = dict(nano=120, micro=160, deca=220, hecto=241, kilo=260, mega=300, giga=386)
# header, body, body above a footer, footer
PADDING = dict(mega=("20px", "19px 20px 20px", "19px 20px 10px", "10px"),
               giga=("20px", "19px 20px 20px", "19px 20px 10px", "10px"),
               kilo=("13px", "13px", "13px 13px 17px", "10px"),
               hecto=("11px 14px 13px", "11px 14px 13px", "11px 14px 17px", "10px"),
               deca=("11px 14px 13px", "11px 14px 13px", "11px 14px 17px", "10px"),
               micro=("10px",) * 4, nano=("10px",) * 4)
ALIGN = {"start": "left", "end": "right", "center": "center"}

CSS = """
*{box-sizing:border-box;margin:0;padding:0}
body{background:#8ea6c8;font-family:Roboto,'Noto Sans TC','Noto Sans CJK TC',sans-serif;
 font-size:16px;line-height:1.4;color:#111;-webkit-font-smoothing:antialiased}
.chat{padding:14px 8px 26px;display:flex;flex-direction:column;gap:18px}
.name{font-size:11px;color:#22324d;margin:0 0 5px 44px;opacity:.75}
.msg{display:flex;gap:8px;align-items:flex-start}
.face{flex:none;width:34px;height:34px;border-radius:50%;background:linear-gradient(140deg,#25356e,#0c0b3d)}
.slider{display:flex;gap:8px;overflow:hidden;min-width:0;align-items:stretch}
.bubble{overflow:hidden;background:#fff;display:flex;flex-direction:column;flex:none}
.box{display:flex;position:relative;overflow:hidden;min-width:0;max-width:100%}
.t{min-width:0;max-width:100%;position:relative}
.t p{overflow:hidden;text-overflow:ellipsis;white-space:pre}
.t.w p{white-space:pre-wrap;overflow-wrap:anywhere;text-overflow:clip}
.btn{display:flex;align-items:center;justify-content:center;border-radius:8px;font-size:16px;
 padding:0 16px;min-width:0;max-width:100%}
.btn div{white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.img{position:relative;min-width:0;max-width:100%;display:flex}
.img span{display:block;background-repeat:no-repeat;background-position:center}
"""

# LINE shrinks "shrink-to-fit" labels where the phone supports it.
SHRINK = """document.querySelectorAll('.t[data-fit="1"]:not(.w)').forEach(function(t){var p=t.firstChild,s=parseFloat(t.dataset.size);
t.dataset.full=s;while(p.scrollWidth>p.clientWidth&&s>8){s-=.5;t.style.fontSize=s+'px';}t.dataset.shrunk=s;});"""


def _px(value, table):
    if value is None:
        return None
    value = str(value)
    if value.endswith("px"):
        return float(value[:-2])
    return float(table[value])


def _css(**rules):
    return ";".join(k.replace("_", "-") + ":" + str(v) for k, v in rules.items() if v is not None)


class Renderer:
    def __init__(self, asset=None, scale=1.0):
        self.asset = asset or (lambda url: url)
        self.scale = scale

    # -- placing a component inside its parent ------------------------------
    def _place(self, node, parent, spacing, first):
        rules = {}
        row = parent in ("horizontal", "baseline")
        flex = node.get("flex")
        if node.get("position") == "absolute":
            rules["position"] = "absolute"
            for side, key in (("top", "offsetTop"), ("bottom", "offsetBottom"),
                              ("left", "offsetStart"), ("right", "offsetEnd")):
                if key in node:
                    rules[side] = "%gpx" % _px(node[key], SPACE)
            return rules
        if any(k in node for k in ("offsetTop", "offsetBottom", "offsetStart", "offsetEnd")):
            for side, key in (("top", "offsetTop"), ("bottom", "offsetBottom"),
                              ("left", "offsetStart"), ("right", "offsetEnd")):
                if key in node:
                    rules[side] = "%gpx" % _px(node[key], SPACE)
        fixed = node.get("width") if node["type"] == "box" else None
        if flex is None and fixed and row:
            flex = 0
        if flex is None:
            flex = 1 if row and node["type"] not in ("separator", "icon") else 0
        if node["type"] == "separator":
            flex = 0
        rules["flex"] = "none" if flex == 0 else ("%s 0 0" % flex if row else "%s 0 auto" % flex)
        gap = _px(node["margin"], SPACE) if "margin" in node else (0 if first else spacing)
        if gap:
            rules["margin-left" if row else "margin-top"] = "%gpx" % gap
        return rules

    def node(self, node, parent, spacing=0, first=True):
        return getattr(self, "_" + node["type"])(node, self._place(node, parent, spacing, first), parent)

    # -- components ---------------------------------------------------------
    def _box(self, node, rules, parent, padding=None):
        rules = dict(rules)
        rules["padding"] = padding
        for css, key in (("padding", "paddingAll"), ("padding-top", "paddingTop"), ("padding-bottom", "paddingBottom"),
                         ("padding-left", "paddingStart"), ("padding-right", "paddingEnd")):
            if key in node:
                rules[css] = "%gpx" % _px(node[key], SPACE)
        for css, key in (("width", "width"), ("height", "height"), ("max-width", "maxWidth"), ("max-height", "maxHeight")):
            if key in node:
                rules[css] = node[key]
        if "backgroundColor" in node:
            rules["background-color"] = node["backgroundColor"]
        if node.get("background"):
            g = node["background"]
            stops = [g["startColor"] + " 0%"]
            if g.get("centerColor"):
                stops.append(g["centerColor"] + " " + g.get("centerPosition", "50%"))
            rules["background-image"] = "linear-gradient(%s,%s)" % (g["angle"], ",".join(stops + [g["endColor"] + " 100%"]))
        if "borderWidth" in node:
            rules["border"] = "%gpx solid %s" % (_px(node["borderWidth"], BORDER), node.get("borderColor", "#000"))
        if "cornerRadius" in node:
            rules["border-radius"] = "%gpx" % _px(node["cornerRadius"], SPACE)
        layout = node["layout"]
        rules["flex-direction"] = "column" if layout == "vertical" else "row"
        if layout == "baseline":
            rules["align-items"] = "baseline"
        for css, key in (("justify-content", "justifyContent"), ("align-items", "alignItems")):
            if key in node:
                rules[css] = node[key]
        spacing = _px(node.get("spacing", "none"), SPACE)
        inner, first = [], True
        for child in node.get("contents", []):
            inner.append(self.node(child, layout, spacing, first))
            first = first and child.get("position") == "absolute"
        return '<div class="box" style="%s">%s</div>' % (_css(**{k: v for k, v in rules.items()}), "".join(inner))

    def _text(self, node, rules, parent):
        size = _px(node.get("size", "md"), TEXT)
        if node.get("scaling"):
            size *= self.scale
        rules = dict(rules, **{"font-size": "%gpx" % size, "color": node.get("color")})
        rules["font-weight"] = "700" if node.get("weight") == "bold" else None
        rules["font-style"] = "italic" if node.get("style") == "italic" else None
        rules["text-align"] = ALIGN.get(node.get("align"))
        if node.get("gravity") in ("center", "bottom"):
            rules["align-self"] = {"center": "center", "bottom": "flex-end"}[node["gravity"]]
        line = size * 1.4 + (_px(node["lineSpacing"], SPACE) if "lineSpacing" in node else 0)
        rules["line-height"] = "%gpx" % line
        para = {}
        if node.get("maxLines") and node.get("wrap"):
            para = {"display": "-webkit-box", "-webkit-line-clamp": node["maxLines"], "-webkit-box-orient": "vertical"}
        if node.get("contents"):
            body = "".join(self._span(s, size) for s in node["contents"])
        else:
            body = html.escape(node.get("text", ""))
        return '<div class="t%s" data-size="%g" data-fit="%d" style="%s"><p style="%s">%s</p></div>' % (
            " w" if node.get("wrap") else "", size, node.get("adjustMode") == "shrink-to-fit", _css(**rules), _css(**para), body)

    def _span(self, node, size):
        own = _px(node["size"], TEXT) * (self.scale if node.get("scaling") else 1) if "size" in node else None
        return '<span style="%s">%s</span>' % (_css(**{
            "font-size": "%gpx" % own if own else None, "color": node.get("color"),
            "font-weight": {"bold": "700", "regular": "400"}.get(node.get("weight")),
            "font-style": node.get("style"), "text-decoration": node.get("decoration")}), html.escape(node.get("text", "")))

    def _button(self, node, rules, parent):
        style = node.get("style", "link")
        color = node.get("color")
        rules = dict(rules, height={"sm": "40px"}.get(node.get("height"), "52px"))
        if style == "link":
            rules["color"] = color or "#42659a"
        else:
            rules["background-color"] = color or {"primary": "#17c950", "secondary": "#dcdfe5"}[style]
            rules["color"] = "#ffffff" if style == "primary" else "#111111"
        return '<div class="btn" data-label="1" style="%s"><div>%s</div></div>' % (
            _css(**rules), html.escape(node["action"].get("label", "")))

    def _image(self, node, rules, parent):
        size = node.get("size", "md")
        width = size if re.search(r"(px|%)$", size) else ("100%" if size == "full" else "%dpx" % IMAGE[size])
        a, b = (float(x) for x in node.get("aspectRatio", "1:1").split(":"))
        rules = dict(rules)
        if rules.get("position") == "absolute":
            rules["width"] = "100%" if width.endswith("%") else width
        rules["justify-content"] = {"start": "flex-start", "end": "flex-end"}.get(node.get("align"), "center")
        if node.get("gravity") == "center":
            rules["align-self"] = "center"
        inner = _css(**{"width": width, "aspect-ratio": "%g/%g" % (a, b), "background-color": node.get("backgroundColor"),
                        "background-image": "url('%s')" % self.asset(node["url"]),
                        "background-size": "cover" if node.get("aspectMode") == "cover" else "contain"})
        return '<div class="img" style="%s"><span style="%s"></span></div>' % (_css(**rules), inner)

    def _icon(self, node, rules, parent):
        size = _px(node.get("size", "md"), TEXT)
        rules = dict(rules, flex="none")
        return '<div class="img" style="%s"><span style="%s"></span></div>' % (_css(**rules), _css(**{
            "width": "%gpx" % size, "height": "%gpx" % size, "background-size": "contain",
            "background-image": "url('%s')" % self.asset(node["url"])}))

    def _separator(self, node, rules, parent):
        color = node.get("color", "#d4d6da")
        side = {"width": "1px"} if parent in ("horizontal", "baseline") else {"height": "1px"}
        return '<div style="%s"></div>' % _css(**dict(rules, **side, **{"background-color": color, "align-self": "stretch"}))

    def _filler(self, node, rules, parent):
        return '<div style="%s"></div>' % _css(**dict(rules, flex="%s 0 0" % node.get("flex", 1)))

    # -- containers ---------------------------------------------------------
    def bubble(self, bubble, limit=None):
        size = bubble.get("size", "mega")
        width = min(WIDTH[size], limit or 10000)
        pads = PADDING[size]
        parts = []
        for key in ("header", "hero", "body", "footer"):
            block = bubble.get(key)
            if not block:
                continue
            if block["type"] == "box":
                pad = {"header": pads[0], "hero": "0", "footer": pads[3],
                       "body": pads[2] if bubble.get("footer") else pads[1]}[key]
                rules = {"flex": "1 0 auto" if key == "body" else "none"}
                drawn = self._box(block, rules, "vertical", pad)
            else:
                drawn = self.node(block, "vertical")
            background = (bubble.get("styles", {}).get(key) or {}).get("backgroundColor")
            parts.append('<div style="display:flex;flex-direction:column;%s%s">%s</div>' % (
                "flex:1 0 auto;" if key == "body" else "flex:none;",
                "background-color:%s" % background if background else "", drawn))
        return '<div class="bubble" style="width:%dpx;border-radius:%dpx">%s</div>' % (
            width, 17 if size in ("mega", "giga") else 10, "".join(parts))

    def message(self, contents, limit=None):
        bubbles = contents["contents"] if contents["type"] == "carousel" else [contents]
        return '<div class="slider">%s</div>' % "".join(self.bubble(b, limit) for b in bubbles)

    def page(self, cards, width=360):
        rows = []
        for card in cards:
            rows.append('<section data-card="%s"><div class="name">%s</div><div class="msg"><div class="face"></div>%s</div></section>' % (
                html.escape(card["name"]), html.escape(card["name"]), self.message(card["contents"], width - 60)))
        return ('<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width">'
                "<style>%s</style><div class=chat>%s</div><script>%s</script>" % (CSS, "".join(rows), SHRINK))


def main(argv):
    out, source = argv[0], argv[1]
    width = int(argv[argv.index("--width") + 1]) if "--width" in argv else 360
    scale = float(argv[argv.index("--scale") + 1]) if "--scale" in argv else 1.0
    with open(source, encoding="utf-8") as handle:
        cards = json.load(handle)
    with open(out, "w", encoding="utf-8") as handle:
        handle.write(Renderer(scale=scale).page(cards, width))


if __name__ == "__main__":
    main(sys.argv[1:])
