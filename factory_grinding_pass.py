"""Keep backlog onset, removal per pass and the number of passes distinct."""
from __future__ import annotations

import re
from dataclasses import dataclass

BUILD_ID = "2026-12-18.1-grinding-pass"


@dataclass(frozen=True)
class _Rule:
    issue: str
    hint: str
    source: re.Pattern
    wrong: re.Pattern
    replacement: str


# Corrections must refer to the same process in both languages. Leave a
# backlog in a different area, a count of rods or an actual stop order alone.
_ONSET = _Rule(
    "backlog_onset",
    "慢慢有積料 describes the onset of a backlog: material perlahan mulai menumpuk.",
    re.compile(r"研磨(?:站|區|区|股|那邊|這邊)?(?:現在|现在|最近|已經|已经)?"
               r"(?:(?:慢慢|逐[漸渐]|漸漸|渐渐)地?(?:開始|开始)?|開始|开始)有(?:了|些|點|点)?[積积]料"),
    re.compile(r"\b(?:jumlah +)?(material|bahan|barang) +yang +(?:menumpuk|tertumpuk)"
               r"( +di +(?:(?:stasiun|area|bagian) +)?(?:grinding|penggerindaan|gerinda))"
               r" +(?:semakin|makin) +banyak(?=\s*(?:[.,;!]|$))", re.I),
    r"\1 perlahan mulai menumpuk\2",
)
_REMOVAL = _Rule(
    "per_pass_removal",
    "研磨量 refers to pengurangan ukuran pada setiap lintasan gerinda. "
    "Keep production output (產量) separate.",
    re.compile(r"(?:[單单]次|每次|每一?[趟道])(?:研磨|磨削)?.{0,10}(?:研磨|磨削)量|"
               r"(?:研磨|磨削)量.{0,14}(?:mm|毫米|公厘)", re.I),
    re.compile(r"\b(?:jumlah|banyaknya) +(?:material|bahan|barang) +yang +digerinda"
               r" +(?:setiap|tiap) +kali\b(?! +(?:gerinda|penggerindaan)\b)", re.I),
    "pengurangan ukuran pada setiap lintasan gerinda",
)
_EXTRA = _Rule(
    "extra_pass",
    "不要多磨一道 prohibits an extra pass only: jangan menambah satu lintasan gerinda.",
    re.compile(r"^(?:請|请|麻煩|麻烦)?(?:不要|別|别|禁止|不准)再?多(?:研)?磨一(?:道|次|趟|遍)[啊喔哦]?$"),
    # Match a complete instruction only. Never delete a reason, workpiece,
    # dimension, mention or a qualification such as 'lagi' or 'tambahan'.
    re.compile(r"(?:^|(?<=[.;,!:？。；，：\n]))[ \t]*"
               r"(?P<command>jangan +(?:digerinda|menggerinda|melakukan +penggerindaan)"
               r"|lakukan +(?:satu +kali +)?(?:gerinda|penggerindaan) +tambahan)"
               r"(?=[ \t]*(?:[.!;\n]|$))", re.I),
    "jangan menambah satu lintasan gerinda",
)


def _rules(source, src, tgt):
    if not (str(src).lower().startswith("zh") and str(tgt).lower().startswith("id")):
        return
    text = str(source or "")
    if "磨" not in text:
        return
    clauses = [re.sub(r"\s+", "", c) for c in re.split(r"[，,。!！;；：:\n]", text)]
    if (sum(bool(_ONSET.source.search(c)) for c in clauses) == 1
            and not re.search(r"[越愈][來来][越愈]多|不是研磨|並非研磨|并非研磨", text)):
        yield _ONSET
    if any(_REMOVAL.source.search(c) and not re.search(r"[\d一二三四五六七八九十兩两](?:支|捆|[噸吨]|公斤|kg)", c, re.I)
           for c in clauses):
        yield _REMOVAL
    if (sum(bool(_EXTRA.source.match(c)) for c in clauses) == 1
            and not any(re.search(r"停磨|停[機机]|(?:不要|別|别|不准|禁止|不能|多|再).{0,5}磨", c)
                        and not _EXTRA.source.match(c) for c in clauses)):
        yield _EXTRA


def hints(source, src, tgt) -> list[str]:
    return [rule.hint for rule in _rules(source, src, tgt)]


def _errors(source, candidate, src, tgt):
    for rule in _rules(source, src, tgt):
        matches = list(rule.wrong.finditer(candidate or ""))
        if len(matches) == 1:
            yield rule, matches[0]


def issues(source, candidate, src, tgt) -> list[str]:
    return ["factory_grinding:" + rule.issue for rule, _ in _errors(source, candidate, src, tgt)]


def repair(source, candidate, src, tgt) -> str:
    # Apply non-overlapping edits right to left, so earlier offsets stay valid.
    candidate = str(candidate or "")
    for rule, match in sorted(_errors(source, candidate, src, tgt), key=lambda x: -x[1].start()):
        start = match.start("command") if rule is _EXTRA else match.start()
        replacement = match.expand(rule.replacement)
        if candidate[start].isupper():
            replacement = replacement[0].upper() + replacement[1:]
        candidate = candidate[:start] + replacement + candidate[match.end():]
    return candidate
