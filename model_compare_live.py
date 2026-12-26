"""In-bot model comparison (/比較): which model translates our messages best,
how fast, and at what cost?

Half of the exam comes from the reviewed cases (translation_reviews/*.json):
sentences the bot once got wrong, each rewritten into a NEW sentence of the same
kind (same tricky point, other numbers / names / wording) so that memory cannot
answer.  The other half are everyday messages the program has never seen
(translation_exam.json), judged against a reference translation.  Every model
translates the same sentences through the real pipeline, with all learned
knowledge available (like live traffic) but no cache or memory lookups.

Each call in a translation is pinned to the model under test and recorded, so
cost and seconds are what that model actually spent.  The live setup sends each
sentence to one of those models, so it reuses that model's answer: asking the
same model twice only adds chance.  One fixed judge, blind to which model wrote
the output, decides whether the translation would mislead a worker.  It is shown
what the owner has confirmed about that kind of message - the same notes the
translator got, and the handbook lines about its words - and every "wrong" is
looked at a second time: on 2026-12-26 two of the seven mistakes it reported were
wordings the owner had approved.  A sentence the live setup gets wrong is also
given to the most expensive model; if that one fails too, the fault is in our
program or handbook, not in the model.  Nothing is written to any learning or
memory store and no LINE message is sent from here.
"""
from __future__ import annotations

import json
import math
from pathlib import Path
import random
import re
import statistics
import time
from typing import Any, Callable, Dict, List, Optional

import ai_provider
import conversation_context
import learning_eval_live
import plant_handbook

COMPARE_VERSION = "2026-12-26.3-judge-knows-the-owner-notes"
USD_TO_TWD = 32.0

# (key, label, provider, model).  provider None = the live routing as configured.
CONFIGS = (
    ("current", "現行設定", None, None),
    ("gpt-6-luna", "全部用 GPT-6 Luna", "openai", "gpt-6-luna"),
    ("gpt-6.1-terra", "全部用 GPT-6.1 Terra", "openai", "gpt-6.1-terra"),
    ("claude-haiku-5-5", "Claude Haiku 5.5", "anthropic", "claude-haiku-5-5"),
    ("claude-sonnet-5-6", "Claude Sonnet 5.6", "anthropic", "claude-sonnet-5-6"),
    ("gemini-3.5-flash-lite", "Gemini 3.5 Flash-Lite", "gemini", "gemini-3.5-flash-lite"),
)
# Only asked about sentences the live setup got wrong (ten times the price of Terra).
STRONGEST = ("openai", "gpt-6.2-sol", "GPT-6.2 Sol")
_EXAM_FILE = Path(__file__).resolve().parent / "translation_exam.json"
# Used for the monthly estimate when the server has no message log yet.
ASSUMED_MESSAGES_PER_DAY = 30

# What the owner confirmed; a judge that does not know it marks good work wrong.
PLANT_CONVENTIONS = """These are normal at this plant and are NOT mistakes:
- pak / bos / mas / bu may be left out; adding a guessed title (班長, 老闆) is a small flaw, not a wrong translation.
- 吊 may be translated without naming a crane when the Chinese does not name one.
- Intake (入, 入庫) and target numbers are tons even if the Chinese leaves the unit out.
- 放 with a bundle, work order or ID and no place means releasing its data; 480, 490, 422, 452, 453 are stations."""

_SETTING = """You check machine translations for a Taiwan stainless-steel factory LINE group
(Traditional Chinese <-> Indonesian). Workers act on these translations.

%s"""

REFERENCE_PROMPT = _SETTING + """

Message: %s
A correct translation: %s
Translation to judge: %s

Is the translation to judge correct enough that a worker would understand and act correctly?
It may use other words than the correct one. Mark it wrong if it gets wrong (or drops) the
action, the object, a number or unit, who / which station, negation, a condition, a request vs
a statement, or time. Ignore style and word choice that keeps the meaning.
Reply with JSON only: {"correct": true or false, "error": "<if wrong: what is wrong, in Traditional Chinese, under 20 characters>"}"""

SECOND_LOOK_PROMPT = _SETTING + """

Message: %s
Translation: %s
A first reviewer calls this translation wrong: %s

Read the message and the translation yourself, then decide whether that error is real. It is
real only if a worker reading the translation would get the action, object, number, place,
person, time, negation, condition or reason wrong. It is not real if the translation follows
what the owner confirmed above, if the reviewer misread the message or the translation, or if
it is only about style or a harmless detail.
Reply with JSON only: {"real": true or false, "why": "<in Traditional Chinese, under 25 characters>"}"""


def everyday_cases(limit: int, seed: Optional[int] = None) -> List[Dict[str, Any]]:
    """Messages no rule was written for, both directions in turn."""
    items = json.loads(_EXAM_FILE.read_text(encoding="utf-8"))["items"]
    rng = random.Random(seed if seed is not None else int(time.time()))
    rng.shuffle(items)
    sides = [[i for i in items if i["src"] == lang] for lang in ("zh", "id")]
    mixed = [side[n] for n in range(max(map(len, sides))) for side in sides if n < len(side)]
    return [{"id": i["id"], "item_id": i["id"], "source": i["source"], "corrected": i["reference"],
             "original": "", "reason": "", "src_lang": i["src"], "tgt_lang": i["tgt"], "everyday": True}
            for i in mixed[:max(0, int(limit))]]


JUDGE_PROMPT = _SETTING + """

Background - a reviewer once found this kind of mistake in a similar message:
Earlier message: %s
Wrong translation: %s
Correct translation: %s
Reviewer's reason: %s

Now judge THIS translation of a DIFFERENT message:
Message: %s
Translation: %s

Is the translation correct enough that a worker would understand and act correctly?
Mark it wrong if it gets wrong (or drops) the action, the object, a number or unit,
who / which station, negation, a request vs a statement, time, or the kind of trap
described above. Ignore style and word choice that keeps the meaning.
Reply with JSON only: {"correct": true or false, "error": "<if wrong: what is wrong, in Traditional Chinese, under 20 characters>"}"""


def available_configs(has_key: Optional[Callable[[str], bool]] = None,
                      blocked: Optional[Callable[[str], bool]] = None) -> List[tuple]:
    return [c for c, _why in _config_status(has_key, blocked) if not _why]


def skipped_configs(has_key=None, blocked=None) -> List[tuple]:
    return [(c[1], why) for c, why in _config_status(has_key, blocked) if why]


def _config_status(has_key=None, blocked=None):
    has_key = has_key or ai_provider._provider_has_key
    blocked = blocked or ai_provider._provider_quota_blocked
    out = []
    for cfg in CONFIGS:
        provider = cfg[2]
        why = ""
        if provider is not None and not has_key(provider):
            why = "沒有設定金鑰"
        elif provider is not None and blocked(provider):
            why = "額度用完"
        out.append((cfg, why))
    return out


def owner_notes(request: Any) -> str:
    """What the translator was told the owner has confirmed about this kind of message."""
    return "\n".join(re.findall(r"<(?:terms|notes|similar_messages)>.*?</(?:terms|notes|similar_messages)>",
                                request if isinstance(request, str) else "", re.S))


def translate_with(app, text: str, src: str, tgt: str, provider: Optional[str], model: Optional[str]) -> Dict[str, Any]:
    calls: List[Dict[str, Any]] = []
    rec_token = ai_provider._CALL_RECORDER.set(calls)
    route_token = ai_provider._FORCED_ROUTE.set((provider, model) if provider else None)
    started = time.monotonic()
    try:
        output = learning_eval_live.translate_text(app, text, src, tgt, hide_learning=False)
    finally:
        ai_provider._FORCED_ROUTE.reset(route_token)
        ai_provider._CALL_RECORDER.reset(rec_token)
    # A refused second try costs nothing; it matters only when nothing was sent.
    calls = [c for c in calls if c.get("error") != "not sent"] or calls
    errors = [c["error"] for c in calls if c.get("error")]
    answered = [c for c in calls if not c.get("error")]
    storage: Dict[str, float] = {}
    for c in answered:
        if c.get("model"):
            storage[c["model"]] = max(storage.get(c["model"], 0.0), c.get("prefix_write_usd", 0.0))
    if provider and calls and len(errors) == len(calls):
        # The model under test never answered; whatever came back is a
        # fallback (e.g. public NMT) and must not be scored as its work.
        # Without any call a rule answered, the same for every model.
        output = "[error: " + errors[0] + "]"
    return {"output": output, "seconds": time.monotonic() - started,
            # A follow-up question that timed out must not hide the price of the answer.
            "priced": not calls or bool(answered) and all(c.get("priced") for c in answered),
            # Storing the handbook is paid once per 12 hours, not per sentence.
            "cost_usd": sum(c.get("cost_usd", 0.0) - c.get("cache_write_usd", 0.0) for c in calls),
            "storage_usd": storage,
            "owner_notes": owner_notes(next((c["request"] for c in calls if c.get("request")), "")),
            "models": sorted({c["model"] for c in answered if c.get("model")}),
            "live_model": next((c["live_model"] for c in calls if c.get("live_model")), ""),
            "calls": len(calls), "errors": errors}


# A judge from another company than the models under test avoids self-preference.
JUDGE_CANDIDATES = (("anthropic", "claude-sonnet-5-6"), ("gemini", "gemini-3.5-flash-lite"), (None, "gpt-6.2-sol"))


def pick_judge(has_key=None, blocked=None) -> tuple:
    has_key = has_key or ai_provider._provider_has_key
    blocked = blocked or ai_provider._provider_quota_blocked
    for provider, model in JUDGE_CANDIDATES:
        if provider is None or (has_key(provider) and not blocked(provider)):
            return provider, model
    return None, ai_provider.DEFAULT_OPENAI_UPGRADE_MODEL


def _ask_json(app, model: str, prompt: str, provider: Optional[str], key: str) -> Dict[str, Any]:
    """The judge's JSON answer; ``key`` must be a boolean."""
    # Reasoning models spend part of max_completion_tokens thinking before the
    # JSON appears; a tight cap returns an empty answer.
    token = ai_provider._FORCED_ROUTE.set((provider, model) if provider else None)
    try:
        text = learning_eval_live._ask(app, model, prompt, 1200)
    finally:
        ai_provider._FORCED_ROUTE.reset(token)
    data = json.loads(text[text.find("{"):text.rfind("}") + 1])
    if not isinstance(data.get(key), bool):
        raise ValueError("judge did not return a boolean verdict")
    return data


def judge(app, case: Dict[str, Any], variant: str, output: str, model: str,
          provider: Optional[str] = None) -> Dict[str, Any]:
    rules, message = PLANT_CONVENTIONS, learning_eval_live.judge_input(case, variant)
    handbook = plant_handbook.excerpt(variant, case.get("src_lang"), case.get("tgt_lang"))
    if handbook:
        rules += "\n\nWhat words in this message mean at this plant (from its handbook):\n" + handbook
    if case.get("owner_notes"):
        rules += ("\n\nThe plant owner has confirmed the following for messages like this one. A translation that "
                  "follows it is right, whatever you would have written:\n" + case["owner_notes"])
    if case.get("everyday"):
        prompt = REFERENCE_PROMPT % (rules, variant, case["corrected"], output)
    else:
        prompt = JUDGE_PROMPT % (rules, case["source"], case["original"] or "(not recorded)", case["corrected"],
                                 case["reason"] or "(none)", message, output)
    failures = []
    for cand_provider, candidate in ((provider, model), (None, app.pick_model("評分"))):
        try:
            data = _ask_json(app, candidate, prompt, cand_provider, "correct")
        except Exception as exc:
            failures.append(f"{candidate}:{type(exc).__name__}")
            continue
        verdict = {"correct": data["correct"], "error": str(data.get("error") or "")[:40], "judge": candidate}
        if verdict["correct"]:
            return verdict
        try:
            second = _ask_json(app, candidate, SECOND_LOOK_PROMPT % (rules, message, output, verdict["error"] or "(no reason given)"),
                               cand_provider, "real")
        except Exception:
            return verdict                       # No second opinion: the first one stands.
        return verdict if second["real"] else dict(verdict, correct=True, error="", overturned=verdict["error"])
    return {"correct": None, "error": "judge error: " + ", ".join(failures)}


def _grade(app, case, variant, res, judge_fn, judge_model, judge_provider, known):
    """One verdict per distinct translation of a sentence."""
    out = res.get("output") or ""
    if not out or out.startswith("[error"):
        reason = (res.get("errors") or [""])[0]
        return {"correct": False, "error": ("模型沒有回應" + (f"（{reason}）" if reason else ""))
                if out.startswith("[error") else "沒有譯文"}
    if out not in known:
        verdict = (judge_fn(app, case, variant, out, judge_model, judge_provider)
                   if judge_fn is judge else judge_fn(app, case, variant, out, judge_model))
        if verdict.get("correct") is None:
            return verdict
        known[out] = verdict
    return known[out]


def _chance(fixes: int, breaks: int) -> float:
    """Two-sided sign test: how often luck alone gives a difference this large."""
    n, low = fixes + breaks, min(fixes, breaks)
    return min(1.0, 2 * sum(math.comb(n, k) for k in range(low + 1)) / 2 ** n) if n else 1.0


def _has_price(entry: Dict[str, Any]) -> bool:
    """Nearly every sentence has a price, so the average means something."""
    return bool(entry["n"]) and entry.get("priced", entry["n"]) >= 0.9 * entry["n"]


def _monthly(summary: List[Dict[str, Any]], usage: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """Cost of a month of chat for every setup with a known price."""
    per_day = (usage or {}).get("per_day")
    messages = 30 * (per_day or ASSUMED_MESSAGES_PER_DAY)
    # A stored handbook lasts 12 hours: at most two writes a day per model and direction.
    rows = [{"key": e["key"], "label": e["label"],
             "twd": round(messages * e["twd_per_1000"] / 1000 + 60 * e["storage_usd"] * USD_TO_TWD)}
            for e in summary if _has_price(e)]
    return {"per_day": per_day or ASSUMED_MESSAGES_PER_DAY, "measured_days": (usage or {}).get("days") if per_day else None,
            "rows": rows}


def run(app, limit: int = 40, seed: Optional[int] = None, judge_model: Optional[str] = None,
        variant_model: Optional[str] = None, configs: Optional[List[tuple]] = None,
        variant_fn=None, translate_fn=None, judge_fn=None) -> Dict[str, Any]:
    variant_fn = variant_fn or learning_eval_live.make_variant
    translate_fn = translate_fn or translate_with
    judge_fn = judge_fn or judge
    skipped_models = [] if configs else skipped_configs()
    configs = list(configs or available_configs())
    judge_provider = None
    if not judge_model:
        judge_provider, judge_model = pick_judge()
    variant_model = variant_model or app.pick_model("評分")
    everyday = everyday_cases(int(limit) // 2, seed)
    cases, skipped = [(case, case["source"]) for case in everyday], 0
    for case in learning_eval_live.load_cases(max(1, int(limit) - len(everyday)), seed):
        variant = variant_fn(app, case, variant_model)
        if variant:
            cases.append((case, variant))
        else:
            skipped += 1
    per: Dict[str, Dict[str, Any]] = {key: {"label": label, "rows": []} for key, label, _p, _m in configs}
    mistakes: List[Dict[str, Any]] = []
    overturned: List[Dict[str, Any]] = []
    for case, variant in cases:
        verdicts: Dict[str, Any] = {}
        results: Dict[str, Dict[str, Any]] = {}
        with conversation_context.scope(learning_eval_live.exam_snapshot(case, variant)):
            for key, _label, provider, model in sorted(configs, key=lambda c: c[2] is None):
                shared = None
                if provider is None:
                    # The live setup answers with one of the pinned models: reuse that answer.
                    asked = next((r["live_model"] for r in results.values() if r.get("live_model")), "")
                    shared = next((results[k] for k, _l, p, m in configs if p and m == asked and k in results), None)
                results[key] = shared or translate_fn(app, variant, case["src_lang"], case["tgt_lang"], provider, model)
        # Every model got the same notes; the judge reads them too.
        case = dict(case, owner_notes=next((r["owner_notes"] for r in results.values() if r.get("owner_notes")), ""))
        for key, _label, _provider, _model in configs:
            verdict = _grade(app, case, variant, results[key], judge_fn, judge_model, judge_provider, verdicts)
            per[key]["rows"].append({"id": case["item_id"], "variant": variant, "src": case["src_lang"],
                                     "everyday": bool(case.get("everyday")),
                                     "previous": case.get("exam_previous", ""), **results[key], **verdict})
        rows = {key: per[key]["rows"][-1] for key, *_ in configs}
        if any(row.get("correct") is False for row in rows.values()):
            mistake = {"id": case["item_id"], "source": variant, "strongest": None, "answers": [],
                       "live": rows.get("current", {}).get("correct") is False}
            for key, _label, _provider, _model in configs:
                row = rows[key]
                known = next((a for a in mistake["answers"] if a["output"] == row["output"]), None)
                if known:
                    known["keys"].append(key)
                else:
                    mistake["answers"].append({"keys": [key], "output": row["output"],
                                               "correct": row.get("correct"), "error": row.get("error", "")})
            if translate_fn is translate_with and mistake["live"]:
                with conversation_context.scope(learning_eval_live.exam_snapshot(case, variant)):
                    strongest = translate_fn(app, variant, case["src_lang"], case["tgt_lang"], *STRONGEST[:2])
                mistake["strongest"] = _grade(app, case, variant, strongest, judge_fn, judge_model,
                                              judge_provider, verdicts).get("correct")
            mistakes.append(mistake)
        overturned += [{"id": case["item_id"], "source": variant, "output": out, "claim": verdict["overturned"]}
                       for out, verdict in verdicts.items() if verdict.get("overturned")]
    summary = []
    for key, label, provider, model in configs:
        rows = per[key]["rows"]
        scored = [r for r in rows if r.get("correct") is not None]
        secs = [r["seconds"] for r in rows]
        priced = [r for r in rows if r.get("priced", "cost_usd" in r)]
        cost = sum(r.get("cost_usd", 0.0) for r in priced)
        storage: Dict[tuple, float] = {}
        for r in rows:
            for m, usd in (r.get("storage_usd") or {}).items():
                storage[(m, r["src"])] = max(usd, storage.get((m, r["src"]), 0.0))
        models: Dict[str, int] = {}
        spent: Dict[str, float] = {}
        for r in rows:
            for m in r.get("models", []):
                models[m] = models.get(m, 0) + 1
                spent[m] = spent.get(m, 0.0) + r.get("cost_usd", 0.0) / len(r["models"])
        summary.append({
            "key": key, "label": label, "n": len(rows), "scored": len(scored),
            "wrong": sum(1 for r in scored if not r["correct"]),
            "avg_seconds": round(statistics.mean(secs), 2) if secs else 0.0,
            "p90_seconds": round(sorted(secs)[max(0, int(len(secs) * 0.9) - 1)], 2) if secs else 0.0,
            "p50_seconds": round(statistics.median(secs), 2) if secs else 0.0,
            "p95_seconds": round(sorted(secs)[math.ceil(len(secs) * .95) - 1], 2) if secs else 0.0,
            "calls": sum(r.get("calls", 0) for r in rows),
            "priced": len(priced),
            "directions": {lang: {"scored": sum(r["src"] == lang for r in scored),
                                  "wrong": sum(r["src"] == lang and not r["correct"] for r in scored)}
                           for lang in ("zh", "id")},
            "kinds": {name: {"scored": sum(r.get("everyday", False) is flag for r in scored),
                             "wrong": sum(r.get("everyday", False) is flag and not r["correct"] for r in scored)}
                      for name, flag in (("everyday", True), ("reviewed", False))},
            "cost_usd": cost,
            "storage_usd": sum(storage.values()),
            "twd_per_1000": round(cost / len(priced) * 1000 * USD_TO_TWD, 1) if priced else 0.0,
            "models": models, "spent_usd": spent,
            "wrong_items": [(r["id"], r.get("error", "")) for r in scored if not r["correct"]],
            "judge_failed": [r.get("error", "") for r in rows if r.get("correct") is None],
            "no_response": sum(1 for r in scored if str(r.get("error", "")).startswith("模型沒有回應")),
        })
    # Paired view against the live setup: which sentences each option fixes or breaks.
    base = {r["id"]: r.get("correct") for r in per.get("current", {}).get("rows", [])}
    for entry in summary:
        if entry["key"] == "current" or not base:
            continue
        rows = {r["id"]: r.get("correct") for r in per[entry["key"]]["rows"]}
        entry["fixes"] = [i for i, ok in rows.items() if ok is True and base.get(i) is False]
        entry["breaks"] = [i for i, ok in rows.items() if ok is False and base.get(i) is True]
        entry["chance"] = _chance(len(entry["fixes"]), len(entry["breaks"]))
    try:
        usage = app.live_translation_usage()
    except Exception:
        usage = None
    return {"version": COMPARE_VERSION, "ts": int(time.time()), "cases": len(cases), "skipped": skipped,
            "judge_model": judge_model, "judge_provider": judge_provider, "summary": summary, "rows": per,
            "mistakes": mistakes, "overturned": overturned, "skipped_models": skipped_models, "usage": usage,
            "monthly": _monthly(summary, usage)}


_MARKS = "①②③④⑤⑥⑦⑧"


def _short(text: Any, limit: int) -> str:
    value = " ".join(str(text or "").split())
    return value if len(value) <= limit else value[:limit - 1].rstrip() + "…"


def _mistake_lines(report: Dict[str, Any]) -> List[str]:
    """Every sentence that went wrong: what was written, and whether money would have helped."""
    marks = {s["key"]: _MARKS[i] if i < len(_MARKS) else "•" for i, s in enumerate(report["summary"])}
    mistakes = report.get("mistakes") or []
    has_live = "current" in marks
    live = [m for m in mistakes if m.get("live") or not has_live]
    others = [m for m in mistakes if m not in live]
    lines: List[str] = []
    if live:
        lines += ["", f"現行設定錯的 {len(live)} 題：" if has_live else f"錯的 {len(live)} 題："]
    for mistake in live:
        lines += ["", f"✗ {mistake['id']}：{_short(mistake['source'], 160)}"]
        for answer in mistake["answers"]:
            if answer["correct"] is False:
                lines.append(f"　{''.join(marks[k] for k in answer['keys'])} {_short(answer['output'], 220)}"
                             + (f"\n　→ {answer['error']}" if answer["error"] else ""))
        everyone = all(a["correct"] is False for a in mistake["answers"])
        if everyone and mistake["strongest"] is not True:
            lines.append("　每個模型都錯" + ("，最貴的 Sol 也錯" if mistake["strongest"] is False else "")
                         + "：問題在程式或手冊，換模型沒有用。")
        elif mistake["strongest"] is not None:
            lines.append("　換最貴的 Sol：" + ("這題會對。" if mistake["strongest"] else "也錯。"))
    if others:
        lines += ["", f"現行對、別的設定錯的 {len(others)} 題："]
    for mistake in others:
        wrong = [a for a in mistake["answers"] if a["correct"] is False]
        lines.append(f"・{''.join(marks[k] for a in wrong for k in a['keys'])} {_short(mistake['source'], 60)} → "
                     + "、".join(dict.fromkeys(a["error"] or "錯" for a in wrong)))
    if report.get("overturned"):
        lines += ["", f"評審先說錯、對照你確認過的規則後改判沒錯的 {len(report['overturned'])} 句（不算錯）："]
        lines += [f"・{_short(row['source'], 60)} → {_short(row['output'], 80)}（原本說：{row['claim']}）"
                  for row in report["overturned"]]
    return lines


def _monthly_line(monthly: Optional[Dict[str, Any]]) -> List[str]:
    if not monthly:
        return []
    if not monthly.get("rows"):
        return ["太多題沒有計價資料，這次不估每月費用。"]
    basis = (f"照最近 {monthly['measured_days']:.0f} 天的真實用量（每天約 {monthly['per_day']:.0f} 則）"
             if monthly.get("measured_days") else
             f"伺服器還沒有滿一天的訊息紀錄（更新程式會清空），先用每天 {monthly['per_day']:.0f} 則")
    return [basis + "估，每月約：" + "、".join(f"{row['label']} NT${row['twd']}" for row in monthly["rows"])
            + "（含手冊暫存費，依公開牌價）。"]


def summary_text(report: Dict[str, Any], version: str = "") -> str:
    """The conclusions first, every wrong sentence after them; may be longer than one LINE message."""
    n = report.get("cases", 0)
    if not n or not report.get("summary"):
        return "🧪 模型比較：沒有可用的題目（AI 呼叫失敗或沒有審核資料）。"
    lines = [f"🧪 模型比較（{n} 題，版本 {version or '?'}）",
             "一半是沒看過的平常訊息，一半是把以前翻錯的句子改寫成同類新句子。每個模型翻同一批，由同一個評審判斷會不會讓人誤會。",
             ""]
    for i, s in enumerate(report["summary"]):
        rate = f"{s['wrong']}/{s['scored']}" if s["scored"] else "—（沒有評到分）"
        price = (f"每千句約 NT${s['twd_per_1000']}" if _has_price(s)
                 else f"計價資料 {s['priced']}/{s['n']} 題")
        lines.append(f"{_MARKS[i] if i < len(_MARKS) else '•'} {s['label']}：錯 {rate}｜{price}")
        if "directions" in s:
            zh, idn = s["directions"]["zh"], s["directions"]["id"]
            lines.append(f"　中翻印錯 {zh['wrong']}/{zh['scored']}，印翻中錯 {idn['wrong']}/{idn['scored']}。"
                         f"翻譯中位 {s['p50_seconds']} 秒、P95 {s['p95_seconds']} 秒。")
        if "kinds" in s and s["kinds"]["everyday"]["scored"]:
            day, old = s["kinds"]["everyday"], s["kinds"]["reviewed"]
            lines.append(f"　平常訊息錯 {day['wrong']}/{day['scored']}，曾翻錯的同類句錯 {old['wrong']}/{old['scored']}。")
        if s["key"] == "current" and s["models"]:
            spent, total = s.get("spent_usd") or {}, sum((s.get("spent_usd") or {}).values())
            share = lambda m: f"（占費用 {round(100 * spent.get(m, 0.0) / total)}%）" if total and len(s["models"]) > 1 else ""
            lines.append("　實際用到：" + "、".join(f"{m}×{c}{share(m)}" for m, c in
                                                sorted(s["models"].items(), key=lambda kv: -kv[1])[:3]))
        if s.get("judge_failed"):
            lines.append(f"　⚠ 評審失敗 {len(s['judge_failed'])} 題：{s['judge_failed'][0][:60]}")
        if s.get("no_response"):
            lines.append(f"　⚠ 模型沒回應 {s['no_response']} 題（算錯）")
    lines.append("")
    others = [s for s in report["summary"] if "chance" in s]
    if not all(s["n"] and s["scored"] == s["n"] for s in report["summary"]):
        lines.append("有題目缺少評分，各模型錯題數不能拿來比較。")
    elif others:
        sure = [s for s in others if s["chance"] < 0.05]
        for s in sure:
            better = len(s["fixes"]) > len(s["breaks"])
            lines.append(f"{s['label']} 明顯比現行{'好' if better else '差'}"
                         f"（救回 {len(s['fixes'])} 題、反而錯 {len(s['breaks'])} 題）。")
        if not sure:
            lines.append(f"{n} 題裡和現行的差距都在誤差範圍內，分不出哪個模型比較準。"
                         + ("要更準請打 /比較 60。" if n < 60 else ""))
    lines += _monthly_line(report.get("monthly"))
    if report.get("skipped_models"):
        lines.append("沒測：" + "、".join(f"{label}（{why}）" for label, why in report["skipped_models"]))
    judge_note = "（與受測模型同家，可能偏心）" if not report.get("judge_provider") else "（不同家，較公正）"
    lines.append(f"評審模型：{report.get('judge_model', '?')}{judge_note}；跳過 {report.get('skipped', 0)} 題（改寫失敗）")
    return "\n".join(lines + _mistake_lines(report))
