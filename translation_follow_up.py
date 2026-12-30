"""One question back to the model when its answer is known to be unusable.

Two defects are facts, not opinions about quality, and both used to be noticed and
sent anyway, because a message may only be translated once (owner's rule, 2026-09-16):

* words still in the source language. "Beri saya 兩雙." (/比較 60, 2026-12-26). For that
  word there is no translation yet. Only names may stay, and the model is the one that
  can tell 宏泰 (a customer) from 料架 (a rack). It says so in the answer itself: the
  handbook asks for a Chinese name in braces, {宏泰}, and the braces are taken off here.
  Asking about every new name cost a second request; that took the slowest messages
  from 2.3 to 3.5 seconds.
* wording the owner has already marked as wrong for this kind of message. One correction
  was promised on 2026-10-21, but the once-only limit refused it every time: 「放了」could
  still be sent as "Sudah diletakkan." although the program knew better.

The question goes to the same model in the same conversation, so the handbook is read
from the cache and the sentence is finished or corrected, not translated again. There
is at most one question per message, and the first answer stays unless the second is
better.
"""
from __future__ import annotations

from collections import OrderedDict
import re
from threading import Lock
from typing import Callable, Container, Iterable, List, Sequence

import line_user_names

FOLLOW_UP_BUILD_ID = "2026-12-30.1-messages-in-capitals"

_HAN_RUN = re.compile(r"[\u3400-\u9fff]+")
# Whole lower-case words only: codes (BF3), units (kg), buttons (OKGO) and written names pass.
_LATIN_WORD = re.compile(r"(?<![\w@#/.\-])[a-z]{3,}(?![\w@/])")
_ANY_LATIN_WORD = re.compile(_LATIN_WORD.pattern, re.I)
_SYSTEM_WORDS = {"hold", "okgo", "tag", "pmi", "line", "erp", "mes"}      # Stay as they are, however they are typed.
_OPAQUE = re.compile(r"https?://\S+|\S+@\S+\.\S+|__[A-Z]+_\w+?__|\[[A-Za-z]+\d+\]|@\S+")
# {小明}; also {[Person1]} or {Andi}, when a model marks a token or a Latin name as well.
# A JSON brace is followed by a quotation mark, so structured answers are safe.
_MARKED_NAME = re.compile(r"[{｛]+\s*([^\s{}｛｝\"][^{}｛｝\"\n]{0,60}?)\s*[}｝]+")
_ATOM = re.compile(r"\d+(?:[.,:]\d+)*|__[A-Z]+_\w+?__|\[[A-Za-z]+\d+\]")
_LANGUAGE = {"zh": "Traditional Chinese", "id": "Indonesian", "en": "English", "vi": "Vietnamese", "th": "Thai",
             "ko": "Korean", "tl": "Filipino", "my": "Burmese", "hi": "Hindi"}

WHOLE_ANSWER = "your whole answer, it repeats a translation the owner has corrected"

_NAMES_MAX = 500
_names_kept: "OrderedDict[str, None]" = OrderedDict()
_names_lock = Lock()


def _lang(value: object) -> str:
    low = str(value or "").lower().replace("_", "-")
    return "zh" if low.startswith("zh") else low.split("-")[0]


def untranslated_words(source: object, answer: object, src: object, tgt: object,
                       names: Iterable[str] = ()) -> List[str]:
    """Source-language words in the answer, apart from the names given."""
    src, tgt = _lang(src), _lang(tgt)
    text = str(answer or "")
    for name in sorted({str(n) for n in names if n}, key=len, reverse=True):
        text = line_user_names.name_pattern(name).sub(" ", text)
    text = _OPAQUE.sub(" ", text)
    if src == "zh" and tgt not in ("zh", "ja"):
        found = _HAN_RUN.findall(text)
    elif src == "id" and tgt == "zh":
        typed = _OPAQUE.sub(" ", str(source or ""))
        spoken = {word.lower() for word in re.findall(r"[A-Za-z]+", typed)}
        # Capitals mark a code or a name, unless the whole message is typed in capitals.
        words = (_LATIN_WORD if re.search(r"[a-z]{3}", typed) else _ANY_LATIN_WORD).findall(text)
        found = [word for word in words if word.lower() in spoken and word.lower() not in _SYSTEM_WORDS]
    else:
        found = []
    return list(dict.fromkeys(found))


def _atoms(text: str) -> List[str]:
    """Numbers and tokens; 7.30, 07.30 and 7:30 are the same number."""
    return [re.sub(r"[,:]", ".", atom).lstrip("0") or "0" for atom in _ATOM.findall(text)]


def kept_as_name(word: str) -> bool:
    with _names_lock:
        return word in _names_kept


def _keep_as_names(words: Iterable[str]) -> None:
    with _names_lock:
        for word in words:
            _names_kept[word] = None
            _names_kept.move_to_end(word)
        while len(_names_kept) > _NAMES_MAX:
            _names_kept.popitem(last=False)


class FollowUp:
    """What to ask about one answer, and whether the next answer is better."""

    def __init__(self, source: str, src: object, tgt: object, names: Iterable[str] = (),
                 terms: Container[str] = (), rejected: Callable[[str], Sequence[str]] | None = None,
                 read: Callable[[str], str] | None = None):
        self._source, self._src, self._tgt, self._names = source, _lang(src), _lang(tgt), tuple(names)
        self._terms = terms                                  # A plant term is never a name.
        self._chinese_names = self._src == "zh" and self._tgt not in ("zh", "ja")
        self._rejected = rejected or (lambda answer: ())     # Wording the owner marked as wrong.
        self._read = read or (lambda answer: answer)         # Long notices are returned as JSON.

    def clean(self, answer: str) -> str:
        """The answer as a reader sees it: {小趙} becomes 小趙 and is remembered as a name."""
        if not self._chinese_names:
            return answer
        _keep_as_names(word for marked in _MARKED_NAME.findall(answer) for word in _HAN_RUN.findall(marked)
                       if word not in self._terms)
        # Braces the message itself contains are part of it.
        return _MARKED_NAME.sub(lambda mark: mark[0] if mark[0] in self._source else mark[1], answer)

    def _words(self, answer: str) -> List[str]:
        return [word for word in untranslated_words(self._source, self._read(answer), self._src, self._tgt, self._names)
                if not kept_as_name(word)]

    def _phrases(self, answer: str) -> List[str]:
        return list(dict.fromkeys(str(phrase) for phrase in self._rejected(self._read(answer)) if phrase))

    def question(self, answer: str) -> str:
        """The follow-up question, or "" when nothing is known to be wrong."""
        answer = self.clean(str(answer or ""))
        if not answer.strip():
            return ""
        words, phrases, parts = self._words(answer), self._phrases(answer), []
        if words:
            source, target = _LANGUAGE.get(self._src, self._src), _LANGUAGE.get(self._tgt, self._tgt)
            parts.append(f"These words in your answer are still {source}: " + ", ".join(words[:12]) + ". The reader "
                         f"knows only {target}. The name of a person or customer stays exactly as it is; "
                         "translate the others.")
        if phrases:
            parts.append("The plant owner has marked this wording as wrong for this kind of message: "
                         + " / ".join(phrases[:4]) + ". Say what the message means, as explained in <notes> and "
                         "<similar_messages>.")
        return " ".join([*parts, "Change nothing else. Give the complete answer again, in the same format."]) if parts else ""

    def better(self, first: str, second: str) -> bool:
        """True when the second answer should replace the first."""
        first, second = self.clean(str(first or "")), self.clean(str(second or ""))
        old, new = self._read(first), self._read(second)
        # It was asked to finish, not to rewrite: every number and token must still be there.
        need, have = _atoms(old), _atoms(new)
        if not new.strip() or len(new) < len(old) * 0.6 or any(have.count(a) < need.count(a) for a in need):
            return False
        words, left = self._words(first), self._words(second)
        gain = len(words) + len(self._phrases(first)) - len(left) - len(self._phrases(second))
        _keep_as_names(word for word in words if word in left and word not in self._terms)
        return gain > 0
