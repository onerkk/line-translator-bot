"""What the model needs to know about THIS message, and nothing else.

The core of the handbook (plant_handbook.core) carries everything that is always
true. This module adds what belongs to one message: what its words mean at the
plant (plant_handbook.lines), glossary terms, the owner's reviewed notes that
match, similar messages that were corrected before, and the original messages it
answers. It replaces eleven overlapping hint blocks whose text was often longer
than the message, sometimes repeated the same rule three times and occasionally
guessed wrong.

The private-name tokens are also made readable here. The provider used to see
``__QG_KEEP_900_DBB44B60__今天請假``; it now sees ``[Person1]今天請假``.
"""
from __future__ import annotations

import re
from typing import Any, Callable, Iterable, Mapping, Sequence, Tuple

import factory_station_catalog
import factory_terminology
import glossary_enforcement
import plant_handbook
import translation_privacy

BRIEF_BUILD_ID = "2026-12-30.1-looked-up-in-what-the-model-reads"

# A reference must be about the same kind of statement. Below this similarity
# the audit found only accidental overlaps (a broken bar -> a crate notice).
MIN_EXAMPLE_SCORE = 0.45
MAX_EXAMPLES = 3
MAX_NOTES = 3
MAX_NOTE_LINES = 3


def _one_line(value: Any, limit: int = 400) -> str:
    text = re.sub(r"[ \t]+", " ", str(value or "")).strip()
    return text if len(text) <= limit else text[:limit].rstrip() + "…"


def terms_block(text: str, src: str, tgt: str, glossary: Mapping[str, Any] | None) -> str:
    """Glossary rows that occur in this message."""
    src, tgt = plant_handbook._lang(src), plant_handbook._lang(tgt)
    glossary = glossary or {}
    rows: list[str] = []
    seen: set[str] = set()
    # The glossary is written in traditional characters; a row shows the word as it was typed.
    typed, text = text, plant_handbook.traditional(text) if src == "zh" else text
    as_typed = lambda word: typed[text.find(word):][:len(word)] if word in text else word
    if src == "zh" and tgt == "id":
        for alias in factory_station_catalog.station_aliases(typed):
            if alias["original"] not in seen and alias["original"] != alias["canonical_zh"]:
                seen.add(alias["original"])
                rows.append(f"{alias['original']} = {alias['canonical_id']}")
        matches = list(factory_terminology.collect_organization_matches(text, src, tgt, glossary))
        matches += list(factory_terminology.get_engine(glossary).match_zh(text, limit=30))
        for match in matches:
            source, target = as_typed(match.matched_text.strip()), match.target_term.strip()
            if not source or not target or source.casefold() in seen:
                continue
            seen.add(source.casefold())
            if match.mode == "hard" or match.category == "organization":
                rows.append(f"{source} = {target}")
            else:
                note = _one_line(match.note, 90)
                rows.append(f"{source} ≈ {target}" + (f" ({note})" if note else ""))
    elif src == "id" and tgt == "zh":
        for source, target in glossary_enforcement.collect_applicable_pairs(text, glossary, src, tgt)[:30]:
            if not source or not target or source.casefold() in seen:
                continue
            seen.add(source.casefold())
            rows.append(f"{source} = {target}")
    elif src == "zh":
        # Other target languages receive the meaning, never the Indonesian word.
        for match in factory_terminology.get_engine(glossary).match_zh(text, limit=12):
            note = _one_line(match.note, 60)
            source = as_typed(match.matched_text)
            if note and source not in seen:
                seen.add(source)
                rows.append(f"{source}: {note}")
    if not rows:
        return ""
    return "<terms>\n" + "\n".join(rows[:24]) + "\n</terms>"


# Some reviewed notes end with a remark for the validators, not for a translator.
_VALIDATOR_REMARK = re.compile(r"驗證器|驗證規則|validator|相鄰字序|同一個語意", re.I)


def notes_block(cards: Sequence[Mapping[str, Any]], facts: Sequence[str] = ()) -> str:
    """Reviewed plant notes whose trigger matches this message."""
    rows: list[str] = ["- " + fact for fact in facts if fact]
    seen: set[str] = set()
    for card in (cards or ())[:MAX_NOTES]:
        lines = [_one_line(line) for line in (card.get("context") or ())
                 if not _VALIDATOR_REMARK.search(str(line))][:MAX_NOTE_LINES]
        avoid = card.get("_active_forbidden_phrases", card.get("forbidden_target_phrases", [])) or []
        for line in lines:
            if line and line not in seen:
                seen.add(line)
                rows.append("- " + line)
        if avoid:
            rows.append("- Wrong here: " + " / ".join(_one_line(item, 80) for item in list(avoid)[:4]))
    if not rows:
        return ""
    return ("<notes>\nConfirmed by the plant owner. Use a note only where it fits this message.\n"
            + "\n".join(rows) + "\n</notes>")


def relevant_cases(text: str, cases: Iterable[Mapping[str, Any]],
                   cards: Sequence[Mapping[str, Any]] = ()) -> list[Mapping[str, Any]]:
    """Keep references that teach something about this message."""
    card_ids = {str(card.get("id") or "") for card in cards or ()}
    size = max(1, len(str(text or "")))
    kept: list[Mapping[str, Any]] = []
    for case in cases or ():
        source, target = str(case.get("source") or ""), str(case.get("target") or "")
        if not source.strip() or not target.strip():
            continue
        score = float(case.get("score") or 0.0)
        owned = bool(card_ids) and str(case.get("case_id") or "") in card_ids
        if score < MIN_EXAMPLE_SCORE and not owned:
            continue
        # A long notice sharing one word with a short message only distracts.
        if len(source) > max(110, 4 * size) and score < 0.7:
            continue
        kept.append(case)
        if len(kept) >= MAX_EXAMPLES:
            break
    return kept


def similar_block(text: str, cases: Iterable[Mapping[str, Any]],
                  cards: Sequence[Mapping[str, Any]] = ()) -> str:
    rows: list[str] = []
    for case in relevant_cases(text, cases, cards):
        row = "S: " + str(case["source"]).strip() + "\nT: " + str(case["target"]).strip()
        bad = str(case.get("bad_target") or "").strip()
        reason = _one_line(case.get("reason"), 160)
        if bad and reason:
            row += "\nEarlier mistake: " + reason
        rows.append(row)
    if not rows:
        return ""
    return ("<similar_messages>\nCorrected earlier. Learn the meaning; the names, numbers and requests are theirs, "
            "not this message's.\n" + "\n".join(rows) + "\n</similar_messages>")


def _quoted_line(value: Any, limit: int) -> str:
    """Another person's words as data: one line, unable to close our own tags."""
    text = re.sub(r"\s*\n\s*", " / ", str(value or "").strip())
    text = text.replace("<", "‹").replace(">", "›")
    return text if len(text) <= limit else text[:limit].rstrip() + "…"


def _ago(seconds: Any) -> str:
    try:
        minutes = int(round(max(0.0, float(seconds)) / 60))
    except (TypeError, ValueError):
        return "earlier"
    return "just before" if minutes < 1 else f"{minutes} min before"


def context_block(snapshot: Mapping[str, Any] | None, quoted: str = "",
                  clock: Mapping[str, Any] | None = None) -> str:
    """Original messages this one may be answering, oldest first."""
    snapshot = snapshot or {}
    entries = list(snapshot.get("entries") or ())
    author = str(snapshot.get("author") or "")
    others: dict[str, str] = {}
    rows = []
    for row in entries:
        uid = str(row.get("author") or "")
        if uid and uid == author:
            who = "same writer"
        elif uid:
            who = others.setdefault(uid, "another person" if not others else f"person {chr(65 + len(others))}")
        else:
            who = "unknown writer"
        when = _ago(float(snapshot.get("timestamp") or row.get("ts") or 0) - float(row.get("ts") or 0))
        if snapshot.get("selection") == "quoted_original":
            when = "the message being answered"
        rows.append(f"[{when}, {who}] " + _quoted_line(row.get("text"), 400))
    if not entries and str(quoted or "").strip():
        rows.append("[the message being answered] " + _quoted_line(quoted, 700))
    if not rows and not clock:
        return ""
    if clock:
        # The minute the worker pressed send decides 2點 = 14:00 or 02:00.
        rows.append("[this message was sent at " + str(clock.get("sent_at") or "")[11:16]
                    + " Taiwan time; use it only to tell morning from afternoon or night]")
    return ("<context>\nOriginal chat messages, not translations. Use them only to understand who or what an "
            "omitted word means; what the message itself says wins.\n" + "\n".join(rows) + "\n</context>")


def tons_note(requirements: Iterable[Mapping[str, Any]]) -> str:
    """Quantities whose unit the writer stated once and then left out."""
    values = [str(row.get("value") or "").strip() for row in requirements or ()]
    values = [value for value in dict.fromkeys(values) if value]
    return "Tons in this message (write ton): " + ", ".join(values) if values else ""


_VARIANTS = {
    "natural": "Sound like a native colleague; same facts and force.",
    "literal": "Stay as close to the source wording and order as grammar allows.",
    "formal": "Use formal, polite announcement wording; do not add authority or a title.",
    "backcheck": "Translate conservatively so the result can be checked against the source.",
}


def style_block(tone: str, preset: str = "", custom: str = "", variant: str = "default") -> str:
    """Only deviations from the handbook's own style are worth sending."""
    rows = []
    if str(tone or "factory").lower() != "factory" and preset:
        rows.append(_one_line(preset, 600))
    if str(custom or "").strip():
        rows.append(_one_line(custom, 800))
    extra = _VARIANTS.get(str(variant or "default").lower())
    if extra:
        rows.append(extra)
    return "<style>\n" + "\n".join(rows) + "\n</style>" if rows else ""


# --------------------------------------------------------------------------
# Readable tokens for masked names
# --------------------------------------------------------------------------

_KIND_LABEL = {
    "customer_name": "Customer", "person_name": "Person", "protected_name": "Name",
    "email": "Email", "phone": "Phone", "identity": "IdNumber", "labelled_identifier": "Number",
}
_KEEP_TOKEN = re.compile(r"__QG_KEEP_\d{3}_[0-9A-F]{8}__")


def mask_brief(brief: str, envelope: Any, names: Iterable[str], kinds: Mapping[str, str]) -> Tuple[str, Any]:
    """Hide names in the brief; a name that is also in the message shares its token."""
    brief = translation_privacy.mask_known_literals(brief, envelope)
    extra = translation_privacy.mask_sensitive_text(
        brief, extra_literals=[name for name in names or () if name in brief], literal_kinds=kinds)
    return extra.masked, extra


def readable_tokens(*envelopes: Any) -> dict[str, str]:
    """Map each internal placeholder to a token that shows what it stands for."""
    counts: dict[str, int] = {}
    mapping: dict[str, str] = {}
    taken = "\n".join(str(getattr(envelope, "original", "") or "") for envelope in envelopes)
    for envelope in envelopes:
        for placeholder in getattr(envelope, "mapping", {}) or {}:
            if placeholder in mapping:
                continue
            label = _KIND_LABEL.get((getattr(envelope, "categories", {}) or {}).get(placeholder, ""), "Name")
            while True:
                counts[label] = counts.get(label, 0) + 1
                token = f"[{label}{counts[label]}]"
                if token not in taken:
                    break
            mapping[placeholder] = token
    return mapping


def show_tokens(value: str, tokens: Mapping[str, str]) -> str:
    for placeholder, token in tokens.items():
        value = value.replace(placeholder, token)
    return value


def hide_tokens(value: str, tokens: Mapping[str, str]) -> str:
    """Put internal placeholders back, tolerating harmless bracket/space drift."""
    result = str(value or "")
    for placeholder, token in tokens.items():
        label, number = re.fullmatch(r"\[([A-Za-z]+)(\d+)\]", token).groups()
        result = re.sub(r"[\[【［(]\s*" + label + r"\s*" + number + r"\s*[\]】］)]", placeholder, result, flags=re.I)
        if placeholder not in result:
            # A bare "Customer1" is unmistakable; it cannot be plant data.
            result = re.sub(r"(?<![A-Za-z0-9])" + label + number + r"(?![A-Za-z0-9])", placeholder, result)
    return result


def with_hidden_tokens(validate: Callable, tokens: Mapping[str, str], source: str, *,
                       structured: bool = False) -> Callable:
    """Validators read internal placeholders: convert the reply before they run."""
    def run(response: Any, provider: str):
        try:
            message = response.choices[0].message
            if isinstance(message.content, str):
                value = hide_tokens(message.content, tokens)
                message.content = value if structured else clean_output(value, source)
        except (AttributeError, IndexError, TypeError):
            pass
        return validate(response, provider)
    return run


def readable_messages(messages: Sequence[Mapping[str, Any]], tokens: Mapping[str, str]) -> list[dict]:
    rows = []
    for message in messages:
        copied = dict(message)
        if isinstance(copied.get("content"), str):
            copied["content"] = show_tokens(copied["content"], tokens)
        rows.append(copied)
    return rows


def compose(text: str, src: str, tgt: str, *, glossary: Mapping[str, Any] | None = None,
            cards: Sequence[Mapping[str, Any]] = (), cases: Iterable[Mapping[str, Any]] = (),
            facts: Sequence[str] = (), tone: str = "factory", preset: str = "",
            custom_style: str = "", variant: str = "default", context: str = "",
            extra_blocks: Sequence[str] = (), as_sent: str = "") -> Tuple[str, str]:
    """Return (instructions, message brief).

    The instructions start with the part every message shares, which the provider keeps in its
    cache (it ends at </translation_principles>); our own words about this message's words follow.
    The brief holds what may contain names and is masked by the caller.
    ``as_sent`` is the message with its names as tokens, the way the model reads it. Plant words are
    looked up there: 一噸五[Customer1] is a customer's order, 研磨 in a colleague's LINE name no grinding.
    """
    terms, cases = terms_block(text, src, tgt, glossary), list(cases or ())
    if plant_handbook.send_whole():
        page, words, shown = plant_handbook.whole(src, tgt), "", ""
    else:
        # The owner's glossary wins over the handbook's lists; corrected messages over its examples.
        page = plant_handbook.core(src, tgt)
        explained = tuple(map(plant_handbook.traditional, re.findall(r"^(.+?) [=≈] ", terms, re.M)))
        words = plant_handbook.lines(as_sent or text, src, tgt, explained)
        shown = plant_handbook.examples(as_sent or text, src, tgt, MAX_EXAMPLES - len(relevant_cases(text, cases, cards)))
    instructions = "\n".join(part for part in (
        "<translation_principles>\n" + page + "\n</translation_principles>",
        "<plant_words>\n" + words + "\n</plant_words>" if words else "", shown) if part)
    blocks = [
        style_block(tone, preset, custom_style, variant),
        terms,
        notes_block(cards, facts),
        similar_block(text, cases, cards),
        *(str(block or "").strip() for block in extra_blocks),
        context,
    ]
    unique: list[str] = []
    for block in blocks:
        if block and block not in unique:
            unique.append(block)
    return instructions, "\n".join(unique)


def user_message(brief: str, message: str) -> str:
    """The brief first, the text to translate last and clearly delimited."""
    parts = [brief] if brief else []
    parts.append("<message>\n" + message + "\n</message>")
    return "\n".join(parts)


_WRAPPER = re.compile(r"^\s*<(message|translation|answer|output|t)>\s*(.*?)\s*</\1>\s*$", re.S | re.I)
_LABEL = re.compile(r"^\s*(?:T|Translation|Terjemahan|Indonesian|Chinese|翻譯|譯文|印尼文|中文)\s*[:：]\s*", re.I)


def clean_output(value: Any, source: str) -> str:
    """Remove our own wrappers if a model echoes them; never touch the content."""
    text = str(value or "").strip()
    wrapped = _WRAPPER.match(text)
    if wrapped and "<" + wrapped.group(1).lower() + ">" not in str(source or "").lower():
        text = wrapped.group(2).strip()
    label = _LABEL.match(text)
    if label and not _LABEL.match(str(source or "")) and text[label.end():].strip():
        text = text[label.end():].strip()
    return text
