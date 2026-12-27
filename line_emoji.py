"""LINE's own emoji inside a text message.

LINE delivers them as a name in parentheses within ``text``: a thumbs-up arrives as
"(jempol)" or "(讚)". ``emojis`` says where they are, except for the default emoji sent
from LINE for Android, which are never listed (Messaging API reference, webhook text
message). They are pictures the whole group can see, not words the author typed: on
2026-12-27 a lone thumbs-up was sent to the model and answered with 「（讚）」.

A default Android emoji inside a sentence cannot be told from ordinary parentheses here;
plant_handbook asks the model to leave those out.
"""

import re

# Stands for one character of an emoji name, so LINE's mention positions still fit.
OBJECT = "\ufffc"
_NAMES_ONLY = re.compile(r"\s*(?:\([^()\n\d]{1,24}\)\s*)+")
_MARKED = re.compile(rf"[ \t]*{OBJECT}(?:[ \t]*{OBJECT})*[ \t]*")


def _field(item, name):
    return item.get(name) if isinstance(item, dict) else getattr(item, name, None)


def _units(text, index):
    """Python index of a UTF-16 position (LINE counts an astral character as two)."""
    return len(text.encode("utf-16-le")[:index * 2].decode("utf-16-le", "ignore"))


def names_only(text):
    """True for a message that is nothing but names in parentheses, "(jempol)"."""
    return bool(_NAMES_ONLY.fullmatch(text or ""))


def mark(message):
    """The message text, same length, with every LINE emoji name replaced by U+FFFC."""
    text = str(_field(message, "text") or "")
    if names_only(text):
        return OBJECT * len(text)
    for emoji in _field(message, "emojis") or []:
        index, length = _field(emoji, "index"), _field(emoji, "length")
        if not isinstance(index, int) or not isinstance(length, int) or index < 0 or length < 2:
            continue
        for start, end in ((index, index + length), (_units(text, index), _units(text, index + length))):
            if text[start:end].startswith("(") and text[start:end].endswith(")"):
                text = text[:start] + OBJECT * (end - start) + text[end:]
                break
    return text


def drop(text):
    """The words around the marked emoji, joined as the author would without them."""
    def gap(match):
        before, after = match.string[:match.start()][-1:], match.string[match.end():][:1]
        if not before or not after or "\n" in before + after or after in ",.;:!?)，。；：！？、）":
            return ""
        return " " if " " in match[0] or (before + after).isascii() else ""
    return _MARKED.sub(gap, text)
