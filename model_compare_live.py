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
what, decides whether a translation would mislead a worker.  It reads what the owner
has confirmed about that kind of message (the notes the translator got, the handbook
lines about its words, the correct answer) and judges all translations of a sentence
together, so that equal translations get equal verdicts.  A second look at every
"wrong" was tried for one run on 2026-12-26: it was not shown the correct answer and
let four real mistakes through, so it is gone.  A sentence the live setup gets wrong
is also given to the most expensive model; if that one fails too, the fault is in our
program, handbook or question, not in the model.  Nothing is written to any learning
or memory store and no LINE message is sent from here.

A run costs real money: three of them on 2026-12-26 were US$1.05 of that month's
US$1.47, and nothing had told the owner beforehand.  So the command shows
``estimate_usd`` first and starts only when it is confirmed, and the report says what
the whole run cost, judge and rewriting included.
"""
from __future__ import annotations

import contextlib
import hashlib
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

COMPARE_VERSION = "2026-12-29.1-the-price-comes-first"
USD_TO_TWD = 32.0

# (key, label, provider, model).  provider None = the live routing as configured.
CONFIGS = (
    ("current", "現行設定", None, None),
    ("gpt-6-luna", "全部用 GPT-6 Luna", "openai", "gpt-6-luna"),
    ("gpt-6.1-terra", "全部用 GPT-6.1 Terra", "openai", "gpt-6.1-terra"),
    ("whole_handbook", "Terra＋整本手冊都帶", "openai", "gpt-6.1-terra"),
    ("claude-haiku-5-5", "Claude Haiku 5.5", "anthropic", "claude-haiku-5-5"),
    ("claude-sonnet-5-6", "Claude Sonnet 5.6", "anthropic", "claude-sonnet-5-6"),
    ("gemini-3.5-flash-lite", "Gemini 3.5 Flash-Lite", "gemini", "gemini-3.5-flash-lite"),
)
# The live setup sends only the handbook lines a message needs (plant_handbook.lines). This one sends
# all of them, as before 2026-12-29: the difference in mistakes is what the saving costs.
WHOLE_HANDBOOK = "whole_handbook"
# Only asked about sentences the live setup got wrong (ten times the price of Terra).
STRONGEST = ("openai", "gpt-6.2-sol", "GPT-6.2 Sol")
_EXAM_FILE = Path(__file__).resolve().parent / "translation_exam.json"
# Used for the monthly estimate when the server has no message log yet (OpenAI bill of 2026-12-27 and 28).
ASSUMED_MESSAGES_PER_DAY = 15
# Average tokens per sentence: the prompts counted in an offline replay of 60 sentences (2026-12-29), the
# answer with the 50 tokens of thinking that the bill of the real run of 2026-12-26 shows.
_TYPICAL = {"core": 1360, "whole": 5300, "message": 180, "answer": 70, "judge": (650, 45), "rewrite": (270, 40)}
DEFAULT_CASES = 20

# What the owner confirmed; a judge that does not know it marks good work wrong, or lets a mistake pass.
PLANT_CONVENTIONS = """These are normal at this plant and are NOT mistakes:
- pak / bos / mas / bu may be left out; adding a guessed title (班長, 老闆) is a small flaw, not a wrong translation.
- 吊 may be translated without naming a crane when the Chinese does not name one.
- 放 with a bundle, work order or ID and no place means releasing its data; 480, 490, 422, 452, 453 are stations.
These ARE mistakes at this plant:
- a target or intake figure without "ton": it is tons even if the Chinese leaves the unit out.
- the name of a person or customer in other letters than in the message (小明 written as Xiaoming)."""

JUDGE_PROMPT = """You check machine translations for a Taiwan stainless-steel factory LINE group
(Traditional Chinese <-> Indonesian). Workers act on these translations.

%s

%s

Message: %s

Translations to judge:
%s

For each translation: would a worker who reads only this translation understand and act correctly?
It may use other words than the correct one. Mark it wrong if it gets wrong (or drops) the action,
the object, a number or unit, who / which station, negation, a condition, a request vs a statement,
or time, or if it breaks a rule above. Ignore style and word choice that keeps the meaning.
Translations that say the same thing get the same verdict.
Reply with JSON only: {"verdicts": [{"n": 1, "correct": true or false, "error": "<if wrong: what is wrong, in Traditional Chinese, under 20 characters>"}]}"""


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


def estimate_usd(app, limit: int, configs: Optional[List[tuple]] = None) -> float:
    """What a run of this size will cost, before anything is sent."""
    total, typical = 0.0, _TYPICAL
    for key, _label, provider, model in configs or available_configs():
        if provider is None:
            continue                                  # The live setup reuses the answer of one of the others.
        page, tier = typical["whole" if key == WHOLE_HANDBOOK else "core"], "fast" if "luna" in model else ""
        total += limit * app.calc_cost_usd(provider, model, input_tok=page + typical["message"], cached_input=page,
                                           output_tok=typical["answer"], service_tier=tier)
        total += 2 * app.cache_storage_usd(provider, model, page, ttl="12h", service_tier=tier)
    judge_provider, judge_model = pick_judge()
    read, written = typical["judge"]
    total += 1.1 * limit * app.calc_cost_usd(judge_provider or "openai", judge_model, input_tok=read, output_tok=written)
    read, written = typical["rewrite"]
    total += 0.5 * limit * app.calc_cost_usd("openai", app.pick_model("評分"), input_tok=read, output_tok=written)
    return total + 0.07 * limit * app.calc_cost_usd(*STRONGEST[:2], input_tok=typical["core"] + typical["message"],
                                                   output_tok=typical["answer"])


def offer_text(app, limit: int) -> str:
    """The command's first answer: the price, before anything is spent."""
    return (f"🧪 模型比較要另外花錢，先給你看價格：{limit} 題約 NT${max(1, round(estimate_usd(app, limit) * USD_TO_TWD))}，從你的 OpenAI 帳戶扣。\n"
            "它讓同一批句子用不同設定各翻一次（現在的設定、最便宜的 Luna、整本手冊都帶），看各錯幾題。平常翻譯不需要跑這個。\n"
            f"要開始請按下面的按鈕，或打：/比較 {limit} 確認")


def owner_notes(request: Any) -> str:
    """What the translator was told the owner has confirmed about this kind of message."""
    return "\n".join(re.findall(r"<(?:terms|notes|similar_messages)>.*?</(?:terms|notes|similar_messages)>",
                                request if isinstance(request, str) else "", re.S))


def translate_with(app, text: str, src: str, tgt: str, provider: Optional[str], model: Optional[str]) -> Dict[str, Any]:
    calls: List[Dict[str, Any]] = []
    whole_run = ai_provider._CALL_RECORDER.get()
    rec_token = ai_provider._CALL_RECORDER.set(calls)
    route_token = ai_provider._FORCED_ROUTE.set((provider, model) if provider else None)
    started = time.monotonic()
    try:
        output = learning_eval_live.translate_text(app, text, src, tgt, hide_learning=False)
    finally:
        ai_provider._FORCED_ROUTE.reset(route_token)
        ai_provider._CALL_RECORDER.reset(rec_token)
    if whole_run is not None:
        whole_run.extend({**call, "kind": "translation"} for call in calls)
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
            "calls": len(calls), "asked_twice": len(answered) > 1, "errors": errors}


# A judge from another company than the models under test avoids self-preference.
JUDGE_CANDIDATES = (("anthropic", "claude-sonnet-5-6"), ("gemini", "gemini-3.5-flash-lite"), (None, "gpt-6.2-sol"))


def pick_judge(has_key=None, blocked=None) -> tuple:
    has_key = has_key or ai_provider._provider_has_key
    blocked = blocked or ai_provider._provider_quota_blocked
    for provider, model in JUDGE_CANDIDATES:
        if provider is None or (has_key(provider) and not blocked(provider)):
            return provider, model
    return None, ai_provider.DEFAULT_OPENAI_UPGRADE_MODEL


def _background(case: Dict[str, Any]) -> str:
    if case.get("everyday"):
        return "A correct translation: " + case["corrected"]
    return ("Background - a reviewer once found this kind of mistake in a similar message. The translations must not "
            "make it again:\nEarlier message: %s\nWrong translation: %s\nCorrect translation: %s\nReviewer's reason: %s"
            % (case["source"], case["original"] or "(not recorded)", case["corrected"], case["reason"] or "(none)"))


def _ask_judge(app, model: str, prompt: str, provider: Optional[str], count: int) -> List[Dict[str, Any]]:
    # Reasoning models spend part of max_completion_tokens thinking before the
    # JSON appears; a tight cap returns an empty answer.
    token = ai_provider._FORCED_ROUTE.set((provider, model) if provider else None)
    try:
        text = learning_eval_live._ask(app, model, prompt, 1200 + 200 * count)
    finally:
        ai_provider._FORCED_ROUTE.reset(token)
    rows = {row.get("n"): row for row in json.loads(text[text.find("{"):text.rfind("}") + 1])["verdicts"]}
    verdicts = [rows[n] for n in range(1, count + 1)]
    if not all(isinstance(row.get("correct"), bool) for row in verdicts):
        raise ValueError("judge did not return a boolean verdict")
    return [{"correct": row["correct"], "error": "" if row["correct"] else str(row.get("error") or "")[:40], "judge": model}
            for row in verdicts]


def judge(app, case: Dict[str, Any], variant: str, outputs: List[str], model: str,
          provider: Optional[str] = None) -> List[Dict[str, Any]]:
    """One verdict per translation; all translations of a sentence are judged side by side."""
    rules = PLANT_CONVENTIONS
    handbook = plant_handbook.lines(variant, case.get("src_lang"), case.get("tgt_lang"))
    if handbook:
        rules += "\n\nWhat words in this message mean at this plant (from its handbook):\n" + handbook
    if case.get("owner_notes"):
        rules += ("\n\nThe plant owner has confirmed the following for messages like this one. A translation that "
                  "follows it is right, whatever you would have written:\n" + case["owner_notes"])
    prompt = JUDGE_PROMPT % (rules, _background(case), learning_eval_live.judge_input(case, variant),
                             # Tagged, not numbered: a notice has numbered lines of its own.
                             "\n".join(f'<translation n="{n}">\n{output}\n</translation>' for n, output in enumerate(outputs, 1)))
    failures = []
    for cand_provider, candidate in ((provider, model), (None, app.pick_model("評分"))):
        try:
            return _ask_judge(app, candidate, prompt, cand_provider, len(outputs))
        except Exception as exc:
            failures.append(f"{candidate}:{type(exc).__name__}")
    return [{"correct": None, "error": "judge error: " + ", ".join(failures)}] * len(outputs)


def _verdicts(app, case, variant, results, judge_fn, judge_model, judge_provider) -> Dict[str, Dict[str, Any]]:
    """The verdict for every setup's translation of one sentence."""
    usable = lambda res: bool(res.get("output")) and not res["output"].startswith("[error")
    # Sorted by a digest: neither the order of the setups nor the length gives anything away.
    outputs = sorted({res["output"] for res in results.values() if usable(res)}, key=lambda o: hashlib.sha256(o.encode()).digest())
    extra = (judge_provider,) if judge_fn is judge else ()
    judged = dict(zip(outputs, judge_fn(app, case, variant, outputs, judge_model, *extra))) if outputs else {}

    def verdict(res):
        if usable(res):
            return judged[res["output"]]
        reason = (res.get("errors") or [""])[0]
        return {"correct": False, "error": ("模型沒有回應" + (f"（{reason}）" if reason else ""))
                if (res.get("output") or "").startswith("[error") else "沒有譯文"}
    return {key: verdict(res) for key, res in results.items()}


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


def run(app, limit: int = DEFAULT_CASES, seed: Optional[int] = None, **options: Any) -> Dict[str, Any]:
    """Hold the exam and add up what all of it cost: translations, judge and rewritten questions."""
    calls: List[Dict[str, Any]] = []
    token = ai_provider._CALL_RECORDER.set(calls)
    try:
        report = _exam(app, limit, seed, **options)
    finally:
        ai_provider._CALL_RECORDER.reset(token)
    usd = lambda wanted: sum(c.get("cost_usd", 0.0) for c in calls if (c.get("kind") == "translation") is wanted)
    return {**report, "spent": {"translations": usd(True), "judging": usd(False)}}


def _exam(app, limit: int, seed: Optional[int] = None, judge_model: Optional[str] = None,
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
    for case, variant in cases:
        results: Dict[str, Dict[str, Any]] = {}
        with conversation_context.scope(learning_eval_live.exam_snapshot(case, variant)):
            for key, _label, provider, model in sorted(configs, key=lambda c: c[2] is None):
                shared = None
                if provider is None:
                    # The live setup answers with one of the pinned models: reuse that answer.
                    asked = next((r["live_model"] for r in results.values() if r.get("live_model")), "")
                    shared = next((results[k] for k, _l, p, m in configs
                                   if p and m == asked and k in results and k != WHOLE_HANDBOOK), None)
                with plant_handbook.sending_whole() if key == WHOLE_HANDBOOK else contextlib.nullcontext():
                    results[key] = shared or translate_fn(app, variant, case["src_lang"], case["tgt_lang"], provider, model)
        # Every model got the same notes; the judge reads them too.
        case = dict(case, owner_notes=next((r["owner_notes"] for r in results.values() if r.get("owner_notes")), ""))
        verdicts = _verdicts(app, case, variant, results, judge_fn, judge_model, judge_provider)
        for key, _label, _provider, _model in configs:
            verdict = verdicts[key]
            per[key]["rows"].append({"id": case["item_id"], "variant": variant, "src": case["src_lang"],
                                     "everyday": bool(case.get("everyday")),
                                     "previous": case.get("exam_previous", ""), **results[key], **verdict})
        rows = {key: per[key]["rows"][-1] for key, *_ in configs}
        if any(row.get("correct") is False for row in rows.values()):
            mistake = {"id": case["item_id"], "source": variant, "strongest": None, "unsure": False, "answers": [],
                       "everyday": bool(case.get("everyday")), "known_source": case["source"], "known_target": case["corrected"],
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
                # Judged next to the live answer, so that the same words cannot be wrong once and right once.
                again = _verdicts(app, case, variant, {"live": results["current"], "strongest": strongest},
                                  judge_fn, judge_model, judge_provider)
                mistake["strongest"] = again["strongest"].get("correct")
                mistake["unsure"] = again["live"].get("correct") is True      # Shown, never used to change the count.
            mistakes.append(mistake)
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
            "asked_twice": sum(bool(r.get("asked_twice")) for r in rows),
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
            "mistakes": mistakes, "skipped_models": skipped_models, "usage": usage,
            "monthly": _monthly(summary, usage)}


_MARKS = "①②③④⑤⑥⑦⑧"


def money(usd: float) -> str:
    return f"NT${usd * USD_TO_TWD:.1f}"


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
        if mistake.get("known_target"):
            lines.append("　" + (f"應該像：{_short(mistake['known_target'], 160)}" if mistake.get("everyday") else
                                f"你確認過的類似句：{_short(mistake['known_source'], 60)} → {_short(mistake['known_target'], 110)}"))
        if mistake.get("unsure"):
            lines.append("　評審第二次看這句又說沒錯，僅供參考。")
        everyone = all(a["correct"] is False for a in mistake["answers"])
        if everyone and mistake["strongest"] is not True:
            lines.append("　每個模型都錯" + ("，最貴的 Sol 也錯" if mistake["strongest"] is False else "")
                         + "：問題多半在程式、手冊或考題，換模型沒有用。")
        elif mistake["strongest"] is not None:
            lines.append("　換最貴的 Sol：" + ("這題會對。" if mistake["strongest"] else "也錯。"))
    if others:
        lines += ["", f"現行對、別的設定錯的 {len(others)} 題："]
    for mistake in others:
        wrong = [a for a in mistake["answers"] if a["correct"] is False]
        lines.append(f"・{''.join(marks[k] for a in wrong for k in a['keys'])} {_short(mistake['source'], 60)} → "
                     + "、".join(dict.fromkeys(a["error"] or "錯" for a in wrong)))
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
                                                sorted(s["models"].items(), key=lambda kv: -kv[1])[:3])
                         + (f"；{s['asked_twice']} 題多問了一次" if s.get("asked_twice") else ""))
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
                         + ("題數多一點會更準（/比較 60，會先告訴你多少錢）。" if n < 60 else ""))
    lines += _monthly_line(report.get("monthly"))
    spent = report.get("spent")
    if spent and sum(spent.values()):
        lines.append(f"這次測試實際花費約 {money(sum(spent.values()))}：翻譯 {money(spent['translations'])}、"
                     f"評審和出題 {money(spent['judging'])}。")
    if report.get("skipped_models"):
        lines.append("沒測：" + "、".join(f"{label}（{why}）" for label, why in report["skipped_models"]))
    judge_note = "（與受測模型同家，可能偏心）" if not report.get("judge_provider") else "（不同家，較公正）"
    lines.append(f"評審模型：{report.get('judge_model', '?')}{judge_note}；跳過 {report.get('skipped', 0)} 題（改寫失敗）")
    return "\n".join(lines + _mistake_lines(report))
