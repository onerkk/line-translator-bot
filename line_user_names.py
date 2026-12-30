"""Exact LINE profile names, derived from the existing durable user directory.

Do not infer people from sentence words, split nicknames, or treat LINE IDs as
names. The profile API is the authority; translation never needs an AI lookup.

One exception, for display only (owner, 2026-12-28): a foreman who types just the
Chinese half of "Budi 阿布" is shown to readers of other languages as the whole LINE
name, because they cannot read 阿布 and know him as Budi.
"""

import re
from functools import lru_cache


def clean_name(value, user_id=""):
    if not isinstance(value, str):
        return ""
    name = value.strip()
    if (not name or len(name) > 256 or name == user_id
            or re.fullmatch(r"[UCR][0-9a-fA-F]{32}", name)
            or any(ord(char) < 32 for char in name)):
        return ""
    return name


def known_names(groups, direct_users):
    """Union names without altering the manual list or duplicating storage."""
    names = {}
    for users in [direct_users, *groups.values()]:
        if not isinstance(users, dict):
            continue
        for user_id, value in users.items():
            name = clean_name(value, user_id)
            if name:
                names.setdefault(name, None)
    return list(names)


@lru_cache(maxsize=4096)
def name_pattern(name):
    # Latin names must not protect a substring of ordinary words: Adi/tadi,
    # Ann/announcement, or A/API. CJK names may touch Chinese sentence text.
    # Customers count as names too: until 2026-12-30 only people were read this
    # way, and the customer LE turned TIDAK BOLEH into TIDAK BO[Customer1]H.
    word = r"[A-Za-zÀ-ÖØ-öø-ÿ\u0100-\u024f\u1e00-\u1eff\u0300-\u036f0-9_]"
    left = "(?<!" + word + ")" if re.match(word, name) else ""
    right = "(?!" + word + ")" if re.search(word + "$", name) else ""
    return re.compile(left + re.escape(name) + right)


def _bilingual_names(names):
    """{"阿布": "Budi 阿布"} for members whose LINE name has one Chinese and one Latin half."""
    found = {}
    for name in names:
        chinese = re.findall(r"[\u3400-\u9fff]+", name)
        if len(chinese) == 1 and len(chinese[0]) > 1 and re.search(r"[^\W\d_\u3400-\u9fff]{2}", name):
            shown = " ".join(re.sub(r"[^\w\s.'-]", " ", name).split())      # Without decoration: "Budi 阿布🐯".
            found.setdefault(chinese[0], set()).add(shown)
    return {part: next(iter(whole)) for part, whole in found.items() if len(whole) == 1}


def with_latin_names(text, members, other_names=(), mentions=()):
    """Complete a member's Chinese half to the name LINE shows. Two people with the same half: unchanged."""
    if not re.search(r"[\u3400-\u9fff]", text or ""):
        return text
    tagged = sorted({mention for mention in mentions if mention}, key=len, reverse=True)
    if tagged:                                      # LINE needs every mention letter for letter.
        parts = re.split("(" + "|".join(map(re.escape, tagged)) + ")", text)
        return "".join(part if index % 2 else with_latin_names(part, members, other_names)
                       for index, part in enumerate(parts))
    others = set(other_names)
    for part, whole in _bilingual_names(clean_name(name) for name in members).items():
        if part in text and part not in others:
            written = r"\s*".join(map(re.escape, re.findall(r"[\u3400-\u9fff]+|[^\u3400-\u9fff\s]+", whole)))
            pattern = rf"{written}|(?<![@\u3400-\u9fff]){re.escape(part)}(?![\u3400-\u9fff])"
            text = re.sub(pattern, lambda _match, whole=whole: whole, text)
    return text


def visible_names(text, names):
    """Keep full names, spacing, emoji and spelling exactly as LINE supplied."""
    return [name for name in sorted(set(names), key=lambda n: (-len(n), n))
            if name and name in text and name_pattern(name).search(text)]
