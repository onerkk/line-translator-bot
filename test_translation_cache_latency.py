"""Cache wire format, fact preservation and actual-call telemetry, offline.

MockTransport supplies canned responses. No test measures a live model's speed,
accuracy or cache hit rate, and no test sends a LINE message.
"""
import copy
import json
import logging
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest

import ai_provider as ai
import app
import prompt_optimizer as prompts
import translation_brief as brief_module
import webhook_runtime as timing
from test_translation_instruction_cost_quality import offline_transport
from test_translation_notice_availability import clean_translation_context, delivered_text, event, runtime


ORIGINAL_TRANSLATE = app.translate_openai


def request_messages(source="幫忙今日點檢", src="zh", tgt="id", **options):
    stable, brief = brief_module.compose(source, src, tgt, glossary=app.GLOSSARY_LOOKUP, **options)
    return [{"role": "system", "content": stable},
            {"role": "user", "content": brief_module.user_message(brief, source)}]


@pytest.mark.parametrize("src,tgt", [("zh", "id"), ("id", "zh")])
def test_handbook_is_byte_identical_whatever_the_message_group_or_style(src, tgt):
    pages = {prompts.split_cache_prefix(request_messages(text, src, tgt, tone=tone, preset="PRESET", custom_style=custom,
                                                         variant=variant)[0]["content"])[0]
             for text, tone, custom, variant in [
                 ("I5停機，I15繼續運轉。", "factory", "", "default"),
                 ("工單AB987與@阿堂", "formal", "請保留全部細節", "formal"),
                 ("Mesin I9 rusak", "casual", "", "literal")]}
    assert len(pages) == 1
    page = pages.pop()
    assert page.endswith("</translation_principles>")
    assert "AB987" not in page and "請保留全部細節" not in page and "PRESET" not in page
    assert ai._estimate_tokens_from_text(page) >= 1024


def test_a_page_too_short_for_the_cache_gets_no_breakpoint():
    """The provider stores 1,024 visible tokens or more; what it does with less is not documented."""
    # Counted with the o200k tokenizer on 2026-12-29: 1371 and 1341 tokens, English 815.
    marked = {}
    for src, tgt in (("zh", "id"), ("id", "zh"), ("zh", "en")):
        request = ai._responses_kwargs({"model": "gpt-6.1-terra", "messages": request_messages("放假", src, tgt)})
        marked[src, tgt] = "prompt_cache_breakpoint" in request["input"][0]["content"][0]
    assert marked == {("zh", "id"): True, ("id", "zh"): True, ("zh", "en"): False}


def test_message_text_and_style_stay_in_the_user_part():
    message = request_messages("I5停機，I15繼續運轉。", custom_style="客製語氣甲", variant="formal")[1]["content"]
    assert message.endswith("<message>\nI5停機，I15繼續運轉。\n</message>")
    assert "客製語氣甲" in message and "<style>" in message
    assert "<style>" not in request_messages("I5停機")[1]["content"]   # nothing to say -> nothing sent


def test_only_adjacent_preset_is_reusable():
    stable = "<translation_principles>fixed</translation_principles>"
    dynamic = "<translation_style>private</translation_style><translation_preset>private</translation_preset>"
    assert prompts.split_cache_prefix(stable + dynamic) == (stable, dynamic)
    assert prompts.split_cache_prefix(stable + "\n<translation_preset>broken") == (stable, "\n<translation_preset>broken")


def test_cache_route_uses_only_fixed_instructions_and_respects_disable(monkeypatch):
    first, second = request_messages(custom_style="私人補充甲")[0]["content"], request_messages("開會")[0]["content"]
    monkeypatch.setattr(app, "prompt_cache_key_enabled", True)
    a = app._build_cache_key("private-group-a", "zh", "id", prompt=first)
    b = app._build_cache_key("private-group-b", "zh", "id", prompt=second)
    assert a == b and len(a) <= 64 and "private-group" not in a
    assert a != app._build_cache_key("private-group-a", "zh", "vi", prompt=request_messages(tgt="vi")[0]["content"])
    assert app._build_cache_key("legacy", "zh", "id") == "trans:zh-id:legacy"
    monkeypatch.setattr(app, "prompt_cache_key_enabled", False)
    assert app._build_cache_key("private-group-a", "zh", "id", prompt=first) is None


def sdk_client(monkeypatch, replies, captured, refuse=None):
    """A real OpenAI SDK client whose transport answers on both endpoints."""
    from openai import OpenAI, _base_client
    httpx = getattr(_base_client, "httpx2", None) or _base_client.httpx
    responses = iter(replies)
    def handler(request):
        body = json.loads(request.content)
        path = request.url.path.rsplit("/v1", 1)[-1]
        captured.append({"path": path, **body})
        reason = refuse(path, body) if refuse else None
        if reason:
            return httpx.Response(400, json={"error": {"message": reason, "type": "invalid_request_error",
                                                        "param": None, "code": "unsupported_parameter"}})
        target, tokens = next(responses)
        if path == "/responses":
            return httpx.Response(200, json={
                "id": "resp_offline", "object": "response", "created_at": 1, "status": "completed",
                "model": body["model"], "service_tier": "priority" if body.get("service_tier") == "fast" else "default",
                "output": [{"type": "message", "id": "m", "role": "assistant", "status": "completed",
                            "content": [{"type": "output_text", "text": target, "annotations": []}]}],
                "parallel_tool_calls": False, "tool_choice": "auto", "tools": [],
                "usage": {"input_tokens": 6100, "output_tokens": 12, "total_tokens": 6112,
                          "input_tokens_details": tokens, "output_tokens_details": {"reasoning_tokens": 0}}})
        return httpx.Response(200, json={
            "id": "offline", "object": "chat.completion", "created": 1, "model": body["model"],
            "service_tier": "default",
            "choices": [{"index": 0, "finish_reason": "stop",
                         "message": {"role": "assistant", "content": target}}],
            "usage": {"prompt_tokens": 6100, "completion_tokens": 12, "total_tokens": 6112,
                      "prompt_tokens_details": tokens, "completion_tokens_details": {"reasoning_tokens": 0}}})
    client = OpenAI(api_key="offline-only", max_retries=0,
                    http_client=httpx.Client(transport=httpx.MockTransport(handler)))
    monkeypatch.setattr(ai, "_get_openai_client", lambda: client)
    monkeypatch.setattr(ai, "_openai_cache_unsupported_until", {})
    monkeypatch.setattr(ai, "_responses_options_refused", {})
    for name in ("OPENAI_TRANSLATION_EXPLICIT_CACHE", "OPENAI_TRANSLATION_RESPONSES_API", "TRANSLATION_FAST_TIER"):
        monkeypatch.delenv(name, raising=False)
    return client


def usage(cached=0, written=0):
    # Synthetic fixture values, not measured production tokens.
    return {"cached_tokens": cached, "cache_write_tokens": written}


def ai_records(caplog):
    return [json.loads(row.message.split("[AIRequest] ", 1)[1])
            for row in caplog.records if "[AIRequest] " in row.message]


def test_handbook_is_written_once_for_twelve_hours_and_read_afterwards(offline_transport, monkeypatch, caplog):
    captured = []
    samples = [("今日點檢", "Pemeriksaan hari ini."), ("等等要開會", "Nanti akan ada rapat.")]
    replies = [(samples[0][1], usage(written=6000)), (samples[1][1], usage(cached=6000))]
    results = []
    with sdk_client(monkeypatch, replies, captured), caplog.at_level(logging.INFO, logger="app"):
        for source, target in samples:
            messages = request_messages(source, custom_style="保留原始稱呼")
            before = copy.deepcopy(messages)
            with timing.timing_scope():
                timing.event_timing(event(source))
                result = ai._chat_complete_openai("gpt-6-luna", messages, max_completion_tokens=512, reasoning_effort="low",
                                                  verbosity="low")
            assert result.choices[0].message.content == target and messages == before
            results.append(result)
    assert [row["path"] for row in captured] == ["/responses"] * 2      # one request per message, no warm-up call
    pages = []
    for body, (source, _) in zip(captured, samples):
        system, user = body["input"]
        assert body["prompt_cache_options"] == {"mode": "explicit"}
        assert system["content"][0]["prompt_cache_breakpoint"] == {"mode": "explicit", "ttl": "12h"}
        # What the words of this message mean follows the stored part and is not stored.
        words = system["content"][1:]
        assert bool(words) == (source == samples[1][0]) and all("prompt_cache_breakpoint" not in part for part in words)
        assert "保留原始稱呼" not in str(system["content"])
        assert source in user["content"][0]["text"] and "prompt_cache_breakpoint" not in user["content"][0]
        assert body["store"] is False and "metadata" not in body
        assert body["reasoning"] == {"effort": "low"} and body["text"] == {"verbosity": "low"}
        assert body["service_tier"] == "fast" and body["max_output_tokens"] == 512
        pages.append(system["content"][0]["text"])
    assert pages[0] == pages[1]
    records = ai_records(caplog)
    assert [(r["cached_input_tokens"], r["cache_write_tokens"]) for r in records] == [(0, 6000), (6000, 0)]
    assert all(r["api"] == "responses" and r["cache_breakpoint"] and r["trace"] for r in records)
    assert "offline-only" not in caplog.text and all(source not in caplog.text for source, _ in samples)
    # 100 fresh + 6000 written at 2.5x (then read at 0.10x) + 12 output, all at the fast tier's 2x.
    costs = [app.calc_cost_usd("openai", r.model, input_tok=r.usage.prompt_tokens, output_tok=r.usage.completion_tokens,
                               cached_input=r.usage.prompt_tokens_details.cached_tokens,
                               cache_write=r.usage.prompt_tokens_details.cache_write_tokens,
                               cache_write_12h=r.usage.prompt_tokens_details.cache_write_tokens,
                               service_tier=r.service_tier) for r in results]
    assert costs[0] == pytest.approx(2 * (100 * .1 + 6000 * .1 * 2.5 + 12 * .5) / 1e6)
    assert costs[1] == pytest.approx(2 * (100 * .1 + 6000 * .1 * .10 + 12 * .5) / 1e6)
    assert costs[1] < costs[0] / 15


@pytest.mark.parametrize("model,tier,cached", [
    ("gpt-6-luna", "fast", True), ("gpt-6.1-terra", None, True), ("gpt-6.2-sol", None, False)])
def test_each_model_uses_the_tier_and_cache_that_pay_off(offline_transport, monkeypatch, model, tier, cached):
    captured = []
    with sdk_client(monkeypatch, [("ok", usage())], captured):
        ai._chat_complete_openai(model, request_messages(), max_completion_tokens=512, reasoning_effort="low")
    assert captured[0].get("service_tier") == tier
    assert ("prompt_cache_breakpoint" in captured[0]["input"][0]["content"][0]) is cached
    assert captured[0]["prompt_cache_options"] == {"mode": "explicit"}   # never an unplanned cache write


@pytest.mark.parametrize("message,kept_out", [
    ("Unsupported service_tier: fast", "service_tier"), ("Unknown parameter: prompt_cache_options.ttl", "prompt_cache_options"),
    ("This model is not supported on the Responses endpoint", None)])
def test_a_refused_option_costs_nothing_and_is_not_sent_again(offline_transport, monkeypatch, message, kept_out):
    captured = []
    def refuse(path, body):
        return message if path == "/responses" and (kept_out is None or kept_out in body) else None
    with sdk_client(monkeypatch, [("satu", usage()), ("dua", usage())], captured, refuse):
        first = ai._chat_complete_openai("gpt-6-luna", request_messages(), max_completion_tokens=512, reasoning_effort="low")
        second = ai._chat_complete_openai("gpt-6-luna", request_messages("等等要開會"), max_completion_tokens=512, reasoning_effort="low")
    assert [first.choices[0].message.content, second.choices[0].message.content] == ["satu", "dua"]
    expected = ["/responses", "/chat/completions", "/chat/completions" if kept_out is None else "/responses"]
    assert [row["path"] for row in captured] == expected
    assert kept_out is None or kept_out not in captured[-1]


def test_an_answered_request_is_never_sent_twice(monkeypatch):
    calls = []
    scope = {"deadline": ai.time.monotonic() + 30, "calls": 0, "phases_ms": {}, "provider": "openai"}
    token = ai._TRANSPORT_SCOPE.set(scope)
    try:
        ai._sdk_create(lambda **kw: calls.append(kw) or SimpleNamespace(usage=None), {"model": "gpt-6-luna"})
        with pytest.raises(RuntimeError, match="already attempted"):
            ai._sdk_create(lambda **kw: calls.append(kw), {"model": "gpt-6-luna"})
    finally:
        ai._TRANSPORT_SCOPE.reset(token)
    assert len(calls) == 1


@pytest.mark.parametrize("method", ["disabled", "caller_policy"])
def test_explicit_cache_does_not_override_user_policy(method, monkeypatch):
    kwargs = {"model": "gpt-6-luna", "messages": request_messages()}
    monkeypatch.setenv("OPENAI_TRANSLATION_EXPLICIT_CACHE", "0" if method == "disabled" else "1")
    if method == "caller_policy":
        kwargs["extra_body"] = {"prompt_cache_options": {"mode": "auto"}, "other": "preserve"}
    before = copy.deepcopy(kwargs)
    assert not ai._configure_openai_translation_cache(kwargs)
    assert kwargs == before


@pytest.mark.parametrize("source,target", [
    ("幫忙今日點檢", "Mohon bantu lakukan pemeriksaan hari ini."),
    ("等等要開會", "Nanti akan ada rapat."),
    ("不要套環", "Jangan gunakan Cincin Pelindung"),
])
def test_actual_line_pipeline_preserves_guards_and_one_generation(runtime, offline_transport, monkeypatch, caplog, source, target):
    captured = []
    monkeypatch.setattr(app, "translate_openai", ORIGINAL_TRANSLATE)
    monkeypatch.setattr(app, "get_group_tone", lambda *_: ("factory", ""))
    monkeypatch.setitem(ai._current_config, "active_provider", "openai")
    monkeypatch.setenv("TRANSLATION_PROVIDER_ORDER", "openai")
    # Exclude optional background learning from this foreground generation count.
    monkeypatch.setattr(app, "_BG_POST_EXECUTOR", SimpleNamespace(submit=lambda *_a, **_k: None))
    with sdk_client(monkeypatch, [(target, usage())], captured), caplog.at_level(logging.INFO, logger="app"):
        app.handle_message(event(source))
    assert target in delivered_text(runtime)
    assert len(captured) == 1 and len(runtime.sends) == 1
    stored, words = (part["text"] for part in captured[0]["input"][0]["content"])
    assert stored.endswith("</translation_principles>") and "<plant_words>\n" in words
    assert ai_records(caplog)[0]["cache_breakpoint"]
    stage_log = next(row.message for row in caplog.records if "[TranslationStages]" in row.message)
    stages = json.loads(stage_log.split("inclusive_ms=", 1)[1])
    assert stages["translation"]["calls"] == stages["line_reply"]["calls"] == stages["delivery"]["calls"] == 1
    trace = ai_records(caplog)[0]["trace"]
    assert trace and f"trace={trace}" in stage_log
    assert any(f"trace={trace}" in row.message for row in caplog.records if "[TranslationStart]" in row.message)


def test_sdk_error_logs_type_and_time_without_leaking_exception_or_masking_it(monkeypatch, caplog):
    error = TimeoutError("secret-source-and-key")
    clock = [10.0]
    monkeypatch.setattr(ai.time, "monotonic", lambda: clock[0])
    def create(**_):
        clock[0] += 2.5
        raise error
    with caplog.at_level(logging.INFO, logger="app"), pytest.raises(TimeoutError) as caught:
        ai._sdk_create(create, {"model": "gpt-5.6-luna", "messages": [{"role": "user", "content": "secret-source-and-key"}]})
    assert caught.value is error
    row = ai_records(caplog)[0]
    assert row["status"] == "error" and row["error_type"] == "TimeoutError" and row["sdk_ms"] == 2500
    assert row["input_tokens"] is None and row["cached_input_tokens"] is None
    assert "secret-source-and-key" not in caplog.text


def test_complete_pipeline_shares_only_instruction_prefix_across_groups(runtime, offline_transport, monkeypatch):
    captured = []
    samples = [("notice-group", "幫忙今日點檢", "Mohon bantu lakukan pemeriksaan hari ini.", "保留語氣甲"),
               ("second-group", "等等要開會", "Nanti akan ada rapat.", "保留語氣乙")]
    monkeypatch.setattr(app, "translate_openai", ORIGINAL_TRANSLATE)
    monkeypatch.setattr(app, "get_group_tone", lambda group: ("factory", "保留語氣甲" if group == "notice-group" else "保留語氣乙"))
    monkeypatch.setitem(ai._current_config, "active_provider", "openai")
    monkeypatch.setattr(app, "prompt_cache_key_enabled", True)
    monkeypatch.setenv("TRANSLATION_PROVIDER_ORDER", "openai")
    monkeypatch.setattr(app, "_BG_POST_EXECUTOR", SimpleNamespace(submit=lambda *_a, **_k: None))
    for mapping in [app.group_settings, app.group_tracking, app.group_skip_users, app.group_target_lang]:
        monkeypatch.setitem(mapping, "second-group", copy.deepcopy(mapping["notice-group"]))
    with sdk_client(monkeypatch, [(row[2], usage()) for row in samples], captured):
        for index, (group, source, target, custom) in enumerate(samples):
            incoming = event(source)
            incoming.source.group_id = group
            incoming.message.id = f"private-message-{index}"
            app.handle_message(incoming)
            assert target in delivered_text(runtime)
    assert len(captured) == len(runtime.sends) == 2
    assert captured[0]["prompt_cache_key"] == captured[1]["prompt_cache_key"]
    prefixes = [body["input"][0]["content"][0]["text"] for body in captured]
    assert prefixes[0] == prefixes[1]
    for body, (_, source, _, custom) in zip(captured, samples):
        assert custom in body["input"][-1]["content"][0]["text"] and custom not in prefixes[0]
        assert source in body["input"][-1]["content"][0]["text"]
        assert all(term not in body["prompt_cache_key"] for term in [source, custom, "notice-group", "second-group"])


def test_metrics_failure_does_not_turn_a_valid_response_into_provider_retry(monkeypatch):
    original = SimpleNamespace(usage=None)
    def broken_logger(*_a, **_k):
        raise OSError("log unavailable")
    monkeypatch.setattr(logging.getLogger("app"), "info", broken_logger)
    assert ai._sdk_create(lambda **_: original, {"model": "test"}) is original


def test_stage_clock_is_inclusive_and_records_failures_and_resets(monkeypatch):
    clock = [1.0]
    monkeypatch.setattr(timing.time, "monotonic", lambda: clock[0])
    with timing.timing_scope():
        with pytest.raises(ValueError), timing.measure_stage("translation"):
            clock[0] += 0.1
            with timing.measure_stage("nested"):
                clock[0] += 0.2
            raise ValueError("failure")
        assert timing.stage_snapshot() == {"translation": {"ms": 300, "calls": 1}, "nested": {"ms": 200, "calls": 1}}
        with timing.timing_scope():
            assert timing.stage_snapshot() == {}
        assert timing.stage_snapshot()["translation"]["ms"] == 300
    assert timing.stage_snapshot() == {} and timing.trace_id() == ""


def test_simultaneous_events_do_not_mix_stage_counts_or_traces():
    def run(index):
        with timing.timing_scope():
            result = timing.event_timing(SimpleNamespace(webhook_event_id=f"private-{index}"))
            for _ in range(index + 1):
                with timing.measure_stage("translation"):
                    pass
            return result["trace"], timing.trace_id(), timing.stage_snapshot()["translation"]["calls"]
    with ThreadPoolExecutor(max_workers=4) as executor:
        rows = list(executor.map(run, range(8)))
    assert len({row[0] for row in rows}) == 8
    assert all(row[0] == row[1] and row[2] == index + 1 for index, row in enumerate(rows))
