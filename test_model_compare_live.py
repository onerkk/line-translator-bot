import collections
import copy
import json
import threading
import time
import uuid
from types import SimpleNamespace
from unittest.mock import patch

import ai_provider
import app
import line_command_catalog
import model_compare_live as cmp


def _cfg():
    cfg = copy.deepcopy(ai_provider.DEFAULT_CONFIG)
    cfg["active_provider"] = "openai"
    for name in ("anthropic", "openai", "gemini"):
        cfg[name]["api_key"] = name + "-key"
    cfg["quota_exhausted_providers"] = {}
    return cfg


def _call(dispatch):
    with patch.object(ai_provider, "_ensure_initialized", return_value=None), \
         patch.object(ai_provider, "_current_config", _cfg()), \
         patch.object(ai_provider, "_dispatch_provider", side_effect=dispatch), \
         patch.object(ai_provider, "_circuit_is_open", return_value=False):
        return ai_provider.chat_complete(model="gpt-6-luna", messages=[{"role": "user", "content": "你好"}])


def test_forced_route_pins_provider_and_model_and_recorder_sees_cost():
    seen = []

    def dispatch(provider, **kw):
        seen.append((provider, kw["model"]))
        r = SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content="halo"), finish_reason="stop")],
                            model=kw["model"])
        r._jy_usage_delta = {"model": kw["model"], "cost_usd": 0.002}
        return r

    calls = []
    t1 = ai_provider._FORCED_ROUTE.set(("anthropic", "claude-sonnet-5-6"))
    t2 = ai_provider._CALL_RECORDER.set(calls)
    try:
        _call(dispatch)
    finally:
        ai_provider._FORCED_ROUTE.reset(t1)
        ai_provider._CALL_RECORDER.reset(t2)
    assert seen == [("anthropic", "claude-sonnet-5-6")]
    assert calls[0]["model"] == "claude-sonnet-5-6" and calls[0]["cost_usd"] == 0.002 and calls[0]["error"] == ""
    # outside the comparison context the live routing is untouched
    seen.clear()
    _call(dispatch)
    assert seen == [("openai", "gpt-6-luna")]


def test_forced_route_does_not_leak_into_other_threads():
    seen = []

    def dispatch(provider, **kw):
        seen.append(provider)
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content="x"), finish_reason="stop")],
                               model="m")

    token = ai_provider._FORCED_ROUTE.set(("gemini", "gemini-3.5-flash-lite"))
    try:
        t = threading.Thread(target=lambda: _call(dispatch))
        t.start(); t.join()
    finally:
        ai_provider._FORCED_ROUTE.reset(token)
    assert seen == ["openai"]


OPENAI = ["gpt-6-luna", "gpt-6.1-terra", "whole_handbook"]


def test_report_scores_each_model_on_the_same_new_sentences():
    configs = [("current", "現行設定", None, None), ("claude-sonnet-5-6", "Claude Sonnet 5.6", "anthropic", "claude-sonnet-5-6")]
    sentences = []

    def translate(app_module, text, src, tgt, provider, model):
        sentences.append((provider, text))
        good = provider == "anthropic"
        return {"output": "benar" if good else "salah", "seconds": 3.0 if good else 1.0,
                "cost_usd": 0.004 if good else 0.0002, "models": [model or "gpt-6-luna"], "calls": 1, "errors": []}

    judge = lambda app_module, case, variant, outputs, model: [
        {"correct": output == "benar", "error": "" if output == "benar" else "數量錯"} for output in outputs]
    report = cmp.run(app, limit=4, seed=3, judge_model="j", variant_model="v", configs=configs,
                     variant_fn=lambda a, case, m: "新句 " + case["item_id"], translate_fn=translate, judge_fn=judge)
    by = {s["key"]: s for s in report["summary"]}
    assert report["cases"] == 4
    assert by["current"]["wrong"] == 4 and by["claude-sonnet-5-6"]["wrong"] == 0
    assert by["claude-sonnet-5-6"]["avg_seconds"] == 3.0
    assert by["claude-sonnet-5-6"]["twd_per_1000"] == round(0.004 * 1000 * 32, 1)
    # every model got exactly the same exam, and never the stored sentence
    cur = [t for p, t in sentences if p is None]
    son = [t for p, t in sentences if p == "anthropic"]
    assert cur == son and sum(t.startswith("新句 ") for t in cur) == 2      # reviewed kinds, rewritten
    unseen = {item["source"] for item in cmp.everyday_cases(500)}
    assert len(unseen) >= 220 and sum(t in unseen for t in cur) == 2         # everyday messages, as written
    assert by["current"]["kinds"] == {"everyday": {"scored": 2, "wrong": 2}, "reviewed": {"scored": 2, "wrong": 2}}
    text = cmp.summary_text(report, "abc1234")
    assert "現行設定：錯 4/4" in text and "Claude Sonnet 5.6：錯 0/4" in text and "數量錯" in text
    # the reader sees the sentence and what was written, not an item number
    assert "：新句 " in text and "① salah" in text


def test_missing_translation_counts_as_wrong_and_unavailable_providers_are_skipped():
    assert [c[0] for c in cmp.available_configs(lambda p: p == "openai", lambda p: False)] == ["current", *OPENAI]
    assert [c[0] for c in cmp.available_configs(lambda p: True, lambda p: p == "anthropic")] == [
        "current", *OPENAI, "gemini-3.5-flash-lite"]
    assert [c[0] for c in cmp.available_configs(lambda p: p == "gemini", lambda p: False)] == [
        "current", "gemini-3.5-flash-lite"]
    assert ("Claude Sonnet 5.6", "額度用完") in cmp.skipped_configs(lambda p: True, lambda p: p == "anthropic")
    report = cmp.run(app, limit=2, seed=1, judge_model="j", variant_model="v",
                     configs=[("current", "現行設定", None, None)],
                     variant_fn=lambda a, case, m: "新句",
                     translate_fn=lambda *a: {"output": "", "seconds": 0.5, "cost_usd": 0.0, "models": [], "calls": 1, "errors": ["TimeoutError"]},
                     judge_fn=lambda a, c, v, outputs, m: [{"correct": True, "error": ""} for _ in outputs])
    assert report["summary"][0]["wrong"] == 2


def test_compare_command_is_admin_only_and_listed_in_help():
    assert line_command_catalog.normalize_command("/比較") == "/compare"
    assert line_command_catalog.normalize_command("/比较 40") == "/compare 40"
    assert app._is_admin_only_command("/比較")
    assert app._is_admin_only_command("/比較 40")
    assert any(e["key"] == "compare" for e in line_command_catalog.COMMANDS) if hasattr(line_command_catalog, "COMMANDS") else True


# -- money: three runs on 2026-12-26 were US$1.05 of a US$1.47 month, and nobody had seen a price --
def _command(monkeypatch, text):
    started, replies = [], []

    class Api:
        def __init__(self, _client): pass
        def reply_message(self, request): replies.append(request.messages[0])
    monkeypatch.setattr(app, "MessagingApi", Api)
    monkeypatch.setattr(app, "is_group_admin", lambda _uid: True)
    monkeypatch.setattr(app, "_run_model_compare_and_push", lambda group_id, limit: started.append((group_id, limit)))
    monkeypatch.setitem(app._MODEL_COMPARE_STATE, "running", False)
    source = SimpleNamespace(group_id="Gprice", user_id="Uprice", room_id=None, type="group")
    app.handle_message(SimpleNamespace(source=source, reply_token="r", webhook_event_id="", delivery_context=None,
                                       message=SimpleNamespace(id=uuid.uuid4().hex, text=text, mention=None, quote_token=None,
                                                               quoted_message_id=None)))
    for _ in range(100 if "確認" in text else 5):          # The run starts in a thread of its own.
        if started:
            break
        time.sleep(0.01)
    return started, replies


def test_the_price_comes_first_and_nothing_starts_without_a_yes(monkeypatch):
    for text, count in (("/比較", 20), ("/比較 60", 60), ("/比較 500", 60)):
        started, replies = _command(monkeypatch, text)
        assert started == [] and app._MODEL_COMPARE_STATE["running"] is False
        assert f"{count} 題約 NT$" in replies[0].text and "從你的 OpenAI 帳戶扣" in replies[0].text
        # The button sends exactly what the text asks for.
        button = replies[0].quick_reply.items[0].action.text
        assert button == f"/比較 {count} 確認" and button in replies[0].text
        started, replies = _command(monkeypatch, button)
        assert started == [("Gprice", count)] and "開始模型比較" in replies[0].text and replies[0].quick_reply is None


def test_the_speed_command_shows_what_was_really_spent(monkeypatch):
    monkeypatch.setattr(app, "_LATENCY_SAMPLES", collections.deque(maxlen=20))
    app._tl.__dict__.pop("eval_no_cache", None)
    for text, usd in (("這把先放", 0.004), ("今天大家辛苦了，" * 5, 0.021)):
        app._record_translation_latency(text, 900, "Gprice", True, [{"priced": True, "cost_usd": usd}])
    _started, replies = _command(monkeypatch, "/速度")
    assert "這段時間 2 則的 AI 費用合計約 NT$0.80（含手冊暫存費" in replies[0].text


def test_the_price_is_near_what_a_run_costs_and_grows_with_it():
    openai_only = [c for c in cmp.CONFIGS if c[2] in (None, "openai")]
    small, large = (cmp.estimate_usd(app, n, openai_only) * cmp.USD_TO_TWD for n in (20, 60))
    # Offline replay of the real requests on 2026-12-29: NT$3 and NT$8 at the official prices, thinking included.
    assert 2.5 < small < 4.5 and 7 < large < 10.5


def test_the_report_says_what_the_whole_run_cost(monkeypatch):
    """Until 2026-12-29 it listed the translations only; the judge was the larger part."""
    def ask(app_module, model, prompt, max_tokens):
        cmp.ai_provider._CALL_RECORDER.get().append({"cost_usd": 0.01, "priced": True, "error": ""})
        return json.dumps({"verdicts": [{"n": 1, "correct": True, "error": ""}]})

    def translate_text(app_module, text, src, tgt, hide_learning):
        cmp.ai_provider._CALL_RECORDER.get().append({"provider": "openai", "model": "gpt-6-luna", "live_model": "gpt-6-luna",
                                                     "cost_usd": 0.001, "priced": True, "seconds": 1.0, "error": ""})
        return "ok"
    monkeypatch.setattr(cmp.learning_eval_live, "_ask", ask)
    monkeypatch.setattr(cmp.learning_eval_live, "translate_text", translate_text)
    report = cmp.run(app, limit=4, seed=1, judge_model="j", variant_model="v", configs=CONFIGS[1:2], variant_fn=lambda a, c, m: "句")
    assert round(report["spent"]["translations"], 4) == 0.004 and round(report["spent"]["judging"], 4) == 0.04
    assert "這次測試實際花費約 NT$1.4：翻譯 NT$0.1、評審和出題 NT$1.3" in cmp.summary_text(report)
    assert cmp.ai_provider._CALL_RECORDER.get() is None


def test_sending_less_is_compared_with_the_whole_handbook():
    """The saving of 2026-12-29 may not cost accuracy: the same model, with everything it could be told."""
    seen = []

    def translate(app_module, text, src, tgt, provider, model):
        seen.append((provider, cmp.plant_handbook.send_whole()))
        return dict(_fake_models([])(app_module, text, src, tgt, provider, model), live_model="gpt-6.1-terra",
                    output="whole" if cmp.plant_handbook.send_whole() else "needed")
    configs = [c for c in cmp.CONFIGS if c[0] in ("current", "gpt-6.1-terra", cmp.WHOLE_HANDBOOK)]
    report = cmp.run(app, limit=4, seed=2, judge_model="j", variant_model="v", configs=configs, translate_fn=translate,
                     variant_fn=lambda a, c, m: "句", judge_fn=lambda a, c, v, outputs, m: [{"correct": True, "error": ""} for _ in outputs])
    assert sorted(set(seen)) == [("openai", False), ("openai", True)] and not cmp.plant_handbook.send_whole()
    outputs = {key: {row["output"] for row in report["rows"][key]["rows"]} for key in report["rows"]}
    assert outputs == {"current": {"needed"}, "gpt-6.1-terra": {"needed"}, "whole_handbook": {"whole"}}


def test_sol_and_astra_never_get_an_effort_they_reject():
    f = ai_provider.supported_openai_effort
    assert f("gpt-6.2-sol", "none") == "low" and f("gpt-6.2-sol", "minimal") == "low"
    assert f("gpt-6.2-sol", "medium") == "medium"
    assert f("gpt-6-astra", "none") == "low"
    assert f("gpt-6-luna", "none") == "none" and f("gpt-6-luna", "minimal") == "none"
    seen = {}

    def create(**kw):
        seen.update(kw)
        raise RuntimeError("stop here")

    import pytest
    with patch.object(ai_provider, "_get_openai_client",
                      return_value=SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))), \
         patch.object(ai_provider, "_sdk_create", side_effect=lambda c, kw: create(**kw)):
        with pytest.raises(RuntimeError):
            ai_provider._chat_complete_openai(model="gpt-6.2-sol", messages=[{"role": "user", "content": "x"}],
                                              max_tokens=50, reasoning_effort="none")
    assert seen.get("reasoning_effort") == "low"


def test_judge_falls_back_and_incomplete_runs_are_not_ranked(monkeypatch):
    asked = []

    def ask(app_module, model, prompt, max_tokens):
        asked.append((model, max_tokens))
        if model == "gpt-6.2-sol":
            raise RuntimeError("400")
        return '{"verdicts": [{"n": 2, "correct": false, "error": "錯"}, {"n": 1, "correct": true, "error": ""}]}'

    monkeypatch.setattr(cmp.learning_eval_live, "_ask", ask)
    first, second = cmp.judge(app, REVIEWED, "x", ["y", "z"], "gpt-6.2-sol")
    assert first["correct"] is True and second["error"] == "錯" and first["judge"] != "gpt-6.2-sol"
    assert asked[0][0] == "gpt-6.2-sol" and asked[0][1] >= 1200
    # A verdict that is missing for one translation is no verdict at all.
    monkeypatch.setattr(cmp.learning_eval_live, "_ask", lambda *a: '{"verdicts": [{"n": 1, "correct": true}]}')
    assert [v["correct"] for v in cmp.judge(app, REVIEWED, "x", ["y", "z"], "m")] == [None, None]
    report = {"cases": 3, "summary": [{"key": "current", "label": "現行設定", "n": 3, "scored": 0, "wrong": 0,
              "avg_seconds": 1, "p90_seconds": 1, "twd_per_1000": 1, "models": {}, "wrong_items": [],
              "judge_failed": ["judge error: gpt-6.2-sol:RuntimeError"], "no_response": 0}]}
    text = cmp.summary_text(report)
    assert "沒有評到分" in text and "評審失敗 1 題" in text and "不能拿來比較" in text and "錯最少" not in text


def test_usage_comes_from_real_messages_and_the_judge_is_not_one(monkeypatch):
    """The judge asks pick_model for a model; it was once counted as 65 easy chat messages."""
    import time
    now = time.time()
    rows = [{"ts": now - 2 * 86400 + n, "src": "今天加班", "model": "gpt-6.1-terra"} for n in range(40)]
    rows += [{"ts": now, "src": "今天加班", "model": "cache"}, {"ts": now - 30 * 86400, "src": "今天加班", "model": "gpt-6.1-terra"}]
    monkeypatch.setattr(app, "translation_log", rows)
    for _ in range(50):
        app.pick_model("評分")
    usage = app.live_translation_usage()
    assert usage["messages"] == 40 and round(usage["per_day"]) == 20
    monkeypatch.setattr(app, "translation_log", [{"ts": now - 60, "src": "今天加班", "model": "gpt-6.1-terra"}])
    assert app.live_translation_usage()["per_day"] is None          # An hour of data is not a daily rate.
    monkeypatch.setattr(app, "translation_log", [])
    assert app.live_translation_usage() is None


CONFIGS = [("current", "現行設定", None, None), ("gpt-6-luna", "全部用 Luna", "openai", "gpt-6-luna"),
           ("gpt-6.1-terra", "全部用 Terra", "openai", "gpt-6.1-terra")]


def _fake_models(asked, wrong=lambda model, text: False):
    """Pinned translations; the pipeline reports which model live routing wanted."""
    def translate(app_module, text, src, tgt, provider, model):
        asked.append((provider, model))
        live = "gpt-6.1-terra" if len(text) % 2 else "gpt-6-luna"
        used = model or live
        return {"output": ("bad " if wrong(used, text) else "ok ") + used, "seconds": 1.0, "models": [used], "calls": 1,
                "errors": [], "priced": True, "live_model": live, "storage_usd": {used: 0.01},
                "cost_usd": {"gpt-6-luna": 0.0002, "gpt-6.1-terra": 0.002}[used]}
    return translate


def _run(configs=CONFIGS, wrong=lambda model, text: False, asked=None, limit=8):
    counter = iter(range(100))
    return cmp.run(app, limit=limit, seed=2, judge_model="j", variant_model="v", configs=configs,
                   variant_fn=lambda a, c, m: "句" * (next(counter) + 1),
                   translate_fn=_fake_models([] if asked is None else asked, wrong),
                   judge_fn=lambda a, c, v, outputs, m: [
                       {"correct": o.startswith("ok"), "error": "" if o.startswith("ok") else "錯"} for o in outputs])


def test_live_setup_reuses_the_answer_of_the_model_it_would_ask():
    """Luna twice on the same sentence once gave "Luna saved it" and "the live setup failed"."""
    asked = []
    report = _run(asked=asked, wrong=lambda model, text: model == "gpt-6-luna" and len(text) % 3 == 0)
    assert all(provider == "openai" for provider, _ in asked) and len(asked) == 2 * report["cases"]
    rows = {key: {r["variant"]: r for r in report["rows"][key]["rows"]} for key in ("current", "gpt-6-luna", "gpt-6.1-terra")}
    for text, row in rows["current"].items():
        assert row["output"] == rows["gpt-6.1-terra" if len(text) % 2 else "gpt-6-luna"][text]["output"]
    by = {e["key"]: e for e in report["summary"]}
    assert by["gpt-6-luna"]["fixes"] == []                          # Luna cannot beat its own answers.
    assert by["current"]["models"].keys() <= {"gpt-6-luna", "gpt-6.1-terra"}


def test_monthly_cost_uses_real_volume_and_counts_the_stored_handbook(monkeypatch):
    monkeypatch.setattr(app, "live_translation_usage", lambda days=7: {"messages": 180, "days": 3.0, "per_day": 60.0})
    report = _run()
    monthly = {row["key"]: row["twd"] for row in report["monthly"]["rows"]}
    luna, terra, keep = 0.0002 * 32, 0.002 * 32, 60 * 0.02 * 32      # two directions, twice a day
    assert monthly["gpt-6-luna"] == round(1800 * luna + keep) and monthly["gpt-6.1-terra"] == round(1800 * terra + keep)
    live = report["summary"][0]
    assert live["storage_usd"] > 0 and monthly["current"] == round(
        1800 * live["twd_per_1000"] / 1000 + 60 * live["storage_usd"] * 32)
    text = cmp.summary_text(report)
    assert "照最近 3 天的真實用量（每天約 60 則）估，每月約" in text and f"現行設定 NT${monthly['current']}" in text


def test_the_monthly_cost_is_never_left_out_in_silence(monkeypatch):
    """The log is cleared by every deploy; on 2026-12-26 the line was simply missing from the report."""
    for usage in (None, {"messages": 3, "days": 0.1, "per_day": None}):
        monkeypatch.setattr(app, "live_translation_usage", lambda days=7, u=usage: u)
        text = cmp.summary_text(_run())
        assert "還沒有滿一天的訊息紀錄" in text and "先用每天 15 則估，每月約：現行設定 NT$" in text
    unpriced = _run()
    for entry in unpriced["summary"]:
        entry["priced"] = 0
    unpriced["monthly"] = cmp._monthly(unpriced["summary"], None)
    assert "這次不估每月費用" in cmp.summary_text(unpriced)


def test_storing_the_handbook_is_not_charged_to_whoever_runs_first(monkeypatch):
    def translate_text(app_module, text, src, tgt, hide_learning):
        cmp.ai_provider._CALL_RECORDER.get().append({
            "provider": "openai", "model": "gpt-6.1-terra", "live_model": "gpt-6.1-terra", "cost_usd": 0.017,
            "cache_write_usd": 0.016, "prefix_write_usd": 0.016, "priced": True, "seconds": 1.0, "error": ""})
        return "ok"
    monkeypatch.setattr(cmp.learning_eval_live, "translate_text", translate_text)
    first = cmp.translate_with(app, "x", "zh", "id", "openai", "gpt-6.1-terra")
    assert round(first["cost_usd"], 6) == 0.001 and first["storage_usd"] == {"gpt-6.1-terra": 0.016}
    write = app.cache_storage_usd("openai", "gpt-6.1-terra", 1_000_000, ttl="12h")
    assert round(write, 4) == round(2.5 - 0.05, 4)                   # list price 2026-12-26
    assert app.cache_storage_usd("gemini", "gemini-3.5-flash-lite", 1000) == 0.0


def test_a_rule_made_answer_is_not_scored_as_a_missing_model(monkeypatch):
    monkeypatch.setattr(cmp.learning_eval_live, "translate_text", lambda *a, **k: "Sudah di-release.")
    assert cmp.translate_with(app, "放了", "zh", "id", "openai", "gpt-6-luna")["output"] == "Sudah di-release."

    def unsent(*args, **kwargs):
        cmp.ai_provider._CALL_RECORDER.get().append({"provider": "", "model": "", "live_model": "gpt-6-luna",
                                                     "cost_usd": 0.0, "seconds": 0.0, "error": "not sent"})
        return "public translator"
    monkeypatch.setattr(cmp.learning_eval_live, "translate_text", unsent)
    assert cmp.translate_with(app, "放了", "zh", "id", "openai", "gpt-6-luna")["output"].startswith("[error")

    def answered_then_refused(*args, **kwargs):
        cmp.ai_provider._CALL_RECORDER.get().append({
            "provider": "openai", "model": "gpt-6-luna", "live_model": "gpt-6-luna", "cost_usd": 0.0002,
            "priced": True, "seconds": 1.0, "error": ""})
        unsent()                                     # The one-request budget stopped a second try.
        return "Sudah."
    monkeypatch.setattr(cmp.learning_eval_live, "translate_text", answered_then_refused)
    row = cmp.translate_with(app, "放了", "zh", "id", "openai", "gpt-6-luna")
    assert row["priced"] and row["calls"] == 1 and row["errors"] == [] and row["output"] == "Sudah."

    def follow_up_timed_out(*args, **kwargs):
        answered_then_refused()
        cmp.ai_provider._CALL_RECORDER.get().append({"provider": "openai", "model": "gpt-6-luna", "live_model": "gpt-6-luna",
                                                     "cost_usd": 0.0, "seconds": 8.0, "error": "TimeoutError"})
        return "Sudah."
    monkeypatch.setattr(cmp.learning_eval_live, "translate_text", follow_up_timed_out)
    row = cmp.translate_with(app, "放了", "zh", "id", "openai", "gpt-6-luna")
    assert row["priced"] and row["cost_usd"] == 0.0002 and row["output"] == "Sudah."


def test_same_sentence_wrong_everywhere_points_at_the_program():
    report = _run(wrong=lambda model, text: text == "句")
    mistake = next(m for m in report["mistakes"] if m["source"] == "句")
    assert {k for a in mistake["answers"] for k in a["keys"]} == {"current", "gpt-6-luna", "gpt-6.1-terra"}
    mistake["strongest"] = False
    text = cmp.summary_text(report)
    assert "每個模型都錯，最貴的 Sol 也錯" in text and "程式、手冊或考題" in text and "換模型沒有用" in text


def test_small_differences_are_called_chance():
    assert cmp._chance(1, 2) == 1.0 and cmp._chance(0, 0) == 1.0
    assert cmp._chance(0, 5) > 0.05 > cmp._chance(0, 6)
    text = cmp.summary_text(_run(wrong=lambda model, text: model == "gpt-6-luna" and text == "句" * 2))
    assert "分不出哪個模型比較準" in text and "/比較 60" in text
    text = cmp.summary_text(_run(wrong=lambda model, text: model == "gpt-6-luna" and len(text) % 2, limit=40))
    assert "全部用 Luna 明顯比現行差" in text


def test_judge_choice():
    assert cmp.pick_judge(lambda p: True, lambda p: p == "anthropic") == ("gemini", "gemini-3.5-flash-lite")
    assert cmp.pick_judge(lambda p: p == "openai", lambda p: False) == (None, "gpt-6.2-sol")


REVIEWED = {"source": "小趙走去削皮", "original": "b", "corrected": "小趙 berjalan ke Stasiun packing peeling.", "reason": "站別名稱"}
RIGHT = '{"verdicts": [{"n": 1, "correct": true, "error": ""}]}'


def _prompts(monkeypatch, answer=RIGHT):
    prompts = []
    monkeypatch.setattr(cmp.learning_eval_live, "_ask", lambda app_module, model, prompt, max_tokens: prompts.append(prompt) or answer)
    return prompts


def test_the_judge_knows_what_the_owner_confirmed(monkeypatch):
    prompts = _prompts(monkeypatch)
    for case in (cmp.everyday_cases(1, seed=4)[0], REVIEWED):
        cmp.judge(app, dict(case, owner_notes="<notes>\n- jaga sikap kerja\n</notes>"), "x", ["y"], "m")
    assert all("without naming a crane" in p and "pak / bos" in p and "jaga sikap kerja" in p for p in prompts)
    assert all('without "ton"' in p and "Xiaoming" in p for p in prompts)      # Real mistakes it had let through.
    cmp.judge(app, dict(REVIEWED, src_lang="zh", tgt_lang="id"), "480說這把打錯了", ["y"], "m")
    assert "漏打 lupa diinput" in prompts[-1] and "orang 480 bilang" in prompts[-1]
    assert "夜班" not in prompts[-1]                                              # The lines about its words, not the page.


def test_the_judge_always_sees_the_correct_answer(monkeypatch):
    """The second look of one version did not, and called four real mistakes harmless."""
    prompts, everyday = _prompts(monkeypatch), cmp.everyday_cases(1, seed=4)[0]
    cmp.judge(app, everyday, everyday["source"], ["hasil"], "m")
    assert everyday["corrected"] in prompts[0] and "reviewer once found" not in prompts[0]
    cmp.judge(app, REVIEWED, "小林去削皮那站了", ["hasil"], "m")
    assert REVIEWED["corrected"] in prompts[1] and REVIEWED["reason"] in prompts[1] and len(prompts) == 2
    cmp.judge(app, REVIEWED, "x", ["1. satu\n2. dua", "1. satu\n2. tiga"], "m")
    assert '<translation n="2">\n1. satu\n2. tiga\n</translation>' in prompts[2]


def test_the_judge_reads_the_notes_the_translator_got(monkeypatch):
    def translate_text(app_module, text, src, tgt, hide_learning):
        cmp.ai_provider._CALL_RECORDER.get().append({
            "provider": "openai", "model": "gpt-6.1-terra", "live_model": "gpt-6.1-terra", "cost_usd": 0.001, "priced": True,
            "seconds": 1.0, "error": "", "request": "<style>x</style>\n<notes>\n- 不圓\n</notes>\n<message>\n句\n</message>"})
        return "ok"
    monkeypatch.setattr(cmp.learning_eval_live, "translate_text", translate_text)
    assert cmp.translate_with(app, "x", "id", "zh", "openai", "gpt-6.1-terra")["owner_notes"] == "<notes>\n- 不圓\n</notes>"
    seen = []
    cmp.run(app, limit=2, seed=1, judge_model="j", variant_model="v", configs=CONFIGS[1:2], variant_fn=lambda a, c, m: "句",
            judge_fn=lambda a, case, v, outputs, m: [seen.append(case["owner_notes"]) or {"correct": True, "error": ""} for _ in outputs])
    assert seen and all("不圓" in notes and "<message>" not in notes for notes in seen)


def test_translations_of_a_sentence_are_judged_together_once():
    """「去削皮那站」: the same translation was wrong for one model and right for two others."""
    asked = []

    def judge(app_module, case, variant, outputs, model):
        asked.append((variant, tuple(outputs)))
        return [{"correct": True, "error": ""} for _ in outputs]
    report = cmp.run(app, limit=8, seed=2, judge_model="j", variant_model="v", configs=CONFIGS,
                     variant_fn=lambda a, c, m: "句" + c["item_id"], translate_fn=_fake_models([]), judge_fn=judge)
    assert len(asked) == report["cases"] and all(len(set(outputs)) == len(outputs) == 2 for _v, outputs in asked)


def test_a_wrong_sentence_shows_the_answer_we_expected():
    report = _run(wrong=lambda model, text: True)
    text = cmp.summary_text(report)
    everyday = next(m for m in report["mistakes"] if m["everyday"])
    assert "應該像：" + cmp._short(everyday["known_target"], 160) in text and "你確認過的類似句：" in text
    report["mistakes"][0]["unsure"] = True
    assert "評審第二次看這句又說沒錯，僅供參考" in cmp.summary_text(report)
    assert report["summary"][0]["wrong"] == report["cases"]                      # Shown, but the count stays.


def test_second_requests_are_counted_in_the_report():
    def translate(app_module, text, src, tgt, provider, model):
        return dict(_fake_models([])(app_module, text, src, tgt, provider, model), asked_twice=len(text) == 1)
    counter = iter(range(100))
    report = cmp.run(app, limit=4, seed=2, judge_model="j", variant_model="v", configs=CONFIGS, translate_fn=translate,
                     variant_fn=lambda a, c, m: "句" * (next(counter) + 1),
                     judge_fn=lambda a, c, v, outputs, m: [{"correct": True, "error": ""} for _ in outputs])
    assert "1 題多問了一次" in cmp.summary_text(report)


def test_every_wrong_sentence_is_listed_and_the_conclusion_comes_first():
    report = _run(wrong=lambda model, text: True, limit=40)
    text = cmp.summary_text(report)
    assert "沒列出" not in text and "現行設定錯的 40 題" in text
    assert all(m["id"] in text for m in report["mistakes"])
    assert text.index("評審模型") < text.index("現行設定錯的")
    only_luna = cmp.summary_text(_run(wrong=lambda model, text: model == "gpt-6-luna" and text == "句" * 2))
    assert "現行對、別的設定錯的 1 題" in only_luna or "現行設定錯的 1 題" in only_luna


def test_a_long_report_is_sent_in_several_messages(monkeypatch):
    sent = []

    class Api:
        def __init__(self, _client): pass
        def push_message(self, request): sent.append(request)
    monkeypatch.setattr(app, "MessagingApi", Api)
    monkeypatch.setattr(cmp, "run", lambda *a, **k: {"cases": 1, "summary": [], "mistakes": []})
    monkeypatch.setattr(cmp, "summary_text", lambda report, version: "\n".join(f"第 {n} 行：" + "錯" * 60 for n in range(180)))
    app._run_model_compare_and_push("Cx", limit=5)
    texts = [m.text for m in sent[0].messages]
    assert 2 <= len(texts) <= 5 and all(len(t) <= 5000 for t in texts) and "第 179 行" in texts[-1]


def test_the_exam_stays_unseen():
    """A rule or correction copied from the exam would make its score worthless."""
    import json, pathlib
    root = pathlib.Path(cmp.__file__).resolve().parent
    known = "\n".join(p.read_text(encoding="utf-8") for p in
                       [root / "factory_knowledge.json", root / "plant_handbook.py", *sorted((root / "translation_reviews").glob("*.json"))])
    items = json.loads((root / "translation_exam.json").read_text(encoding="utf-8"))["items"]
    assert len({i["source"] for i in items}) == len(items) >= 220
    leaked = [i["source"] for i in items if len(i["source"]) >= 10 and i["source"] in known]
    assert leaked == []
