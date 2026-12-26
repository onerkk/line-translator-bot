"""Diagnostics for untranslated messages survive redeploys (Upstash) and show Taiwan time."""
import json

from test_translation_notice_availability import runtime  # noqa: F401

import app


def test_failed_and_skipped_outcomes_are_kept_durably(monkeypatch):
    store = []
    monkeypatch.setattr(app, "_kv_enabled", lambda: True)
    def fake_kv(args, timeout=8):
        if args[0] == "LPUSH":
            store.insert(0, args[2])
        elif args[0] == "LRANGE":
            return list(store)
        return 1
    monkeypatch.setattr(app, "_kv_command", fake_kv)
    app._diag_kv_append("translation_outcome", {"status": "failed", "reason": "x", "text": "長" * 500})
    app._diag_kv_append("text_skipped", {"reason": "user_in_skip_list", "group_id": "G"})
    entries = app._diag_kv_read(10)
    assert [e["type"] for e in entries] == ["text_skipped", "translation_outcome"]
    assert len(entries[1]["data"]["text"]) == 160          # previews stay short
    assert app._diag_event_wanted("delivery_failed") and not app._diag_event_wanted("webhook_in")


def test_non_delivered_outcome_emits_a_diagnostic_event(monkeypatch):
    seen = []
    monkeypatch.setattr(app, "_event_log_write", lambda t, d: seen.append((t, d)))
    app._tl.__dict__.clear()
    app._tl.group_id = "Cx"
    app._set_translation_outcome("failed", "empty_or_rejected_translation")
    app._set_translation_outcome("delivered", "")
    assert seen == [("translation_outcome", {"status": "failed", "reason": "empty_or_rejected_translation", "group_id": "Cx"})]


def test_times_are_shown_in_taiwan_time():
    assert app._taiwan_time_str(0) == "01/01 08:00:00"


def test_diag_page_requires_admin_key_and_renders(monkeypatch):
    monkeypatch.setattr(app, "ADMIN_KEY", "k")
    monkeypatch.setattr(app, "_kv_enabled", lambda: True)
    monkeypatch.setattr(app, "_diag_kv_read", lambda n: [{"ts": 0, "type": "translation_outcome", "data": {"reason": "<x>"}}])
    client = app.app.test_client()
    assert client.get("/debug/diag-events").status_code == 403
    page = client.get("/debug/diag-events?key=k").get_data(as_text=True)
    assert "01/01 08:00:00" in page and "&lt;x&gt;" in page


def test_translation_card_alt_text_is_clipped():
    msg = app.build_translation_flex_v2("原文", "x" * 900, "zh", "id")
    assert msg is not None and len(msg.alt_text) <= 400


def test_admin_can_read_diagnostics_from_line(runtime, monkeypatch):
    from test_translation_notice_availability import event, delivered_text
    monkeypatch.setattr(app, "is_group_admin", lambda uid: True)
    gid = event("/診斷").source.group_id
    monkeypatch.setattr(app, "_diag_kv_read", lambda n: [
        {"ts": 0, "type": "translation_outcome", "data": {"status": "failed", "reason": "empty_or_rejected_translation",
                                                         "group_id": gid, "text": "十一月目標量4000噸"}},
        {"ts": 0, "type": "translation_outcome", "data": {"status": "failed", "reason": "x", "group_id": "other"}}])
    app.handle_message(event("/診斷"))
    text = delivered_text(runtime)
    assert "🩺" in text and "empty_or_rejected_translation" in text and "十一月目標量4000噸" in text and " x" not in text


def test_reasoning_effort_gets_a_matching_output_budget(monkeypatch):
    from test_translation_instruction_cost_quality import response
    seen = {}
    def create(**kw):
        seen.update(kw); return response("Tes")
    monkeypatch.setattr(app.ai.chat.completions, "create", create)
    app._tl.__dict__.clear(); app._tl.tone, app._tl.group_id = "factory", "Cx"
    monkeypatch.setattr(app, "_translation_needs_upgrade_model", lambda _t: True)
    app.translate("十一月目標量4000噸，20號前一天排2個", "zh", "id")
    # Visible text plus the reasoning allowance: reasoning can never use up the answer.
    assert seen.get("reasoning_effort") == "low" and seen.get("max_completion_tokens", 0) >= 768 + 384
    assert seen.get("latency_profile") == "realtime_text"
    app.translate("十一月目標量4000噸，20號前一天排2個。" * 12, "zh", "id")
    assert seen.get("latency_profile") == "long_text" and seen["max_completion_tokens"] > 768 + 700


NOTICE = ("十一月目標量4000噸，異型群組還是在，這個月又新開一個削皮棒追蹤群組，暫時比照上個月異型棒優先安排處理。\n\n"
          "11、12月要排特休的找時間可以在班表上畫時間，20號前盡量一天排2個就好，20號後盡量一天排1個，"
          "避免臨時還有病假或其他突發事情，導致人力不足。")
# The exact notice is now an approved review correction (answered from memory
# without a model call), so model-path tests use a lightly edited variant.
NOTICE_ID = ("Target bulan November 4.000 ton. Grup batang profil khusus masih ada, dan bulan ini dibuka lagi grup "
             "pelacakan batang peeling. Untuk sementara prioritaskan penanganannya seperti batang profil khusus bulan lalu.\n\n"
             "Yang ingin mengambil cuti tahunan di bulan November dan Desember, silakan tandai waktunya di jadwal shift. "
             "Sebelum tanggal 20 usahakan maksimal 2 orang per hari, setelah tanggal 20 usahakan maksimal 1 orang per hari, "
             "agar kalau mendadak ada yang sakit atau urusan lain, tenaga kerja tidak kurang.")


NOTICE_VARIANT = None


def _variant(wording="目前比照"):
    """A new wording per test: a verified translation is remembered between tests."""
    return NOTICE.replace("暫時比照", wording)


def test_indonesian_thousands_separator_is_not_a_missing_quantity(monkeypatch):
    """Real case: '4000噸' rendered '4.000 ton' was rejected as a missing quantity
    and the whole notice was silently never translated (three times)."""
    from test_translation_instruction_cost_quality import response
    assert app._delivery_validation_issues(NOTICE, NOTICE_ID, "zh", "id") == []
    assert app._delivery_validation_issues(NOTICE, NOTICE_ID.replace("4.000", "4,000"), "zh", "id") == []
    assert app._delivery_validation_issues(NOTICE, NOTICE_ID.replace("4.000", "400"), "zh", "id")  # real loss still caught
    assert app._delivery_validation_issues("Target 4.000 ton, sisa 12.500 kg", "目標 4000 噸，剩 12500 kg", "id", "zh") == []
    assert app._delivery_validation_issues("Berat 2,5 ton", "重量 2.5 噸", "id", "zh") == []
    monkeypatch.setattr(app.ai.chat.completions, "create", lambda **kw: response(NOTICE_ID))
    app._tl.__dict__.clear(); app._tl.tone, app._tl.group_id = "factory", "Cx"
    assert app.translate(_variant(), "zh", "id").startswith("Target bulan November 4.000 ton")


def test_failure_diagnostics_carry_the_rejection_reason(monkeypatch):
    seen = []
    monkeypatch.setattr(app, "_event_log_write", lambda t, d: seen.append(d))
    app._tl.__dict__.clear(); app._tl.group_id = "Cx"
    issues = app._delivery_validation_issues(NOTICE, NOTICE_ID.replace("4.000", "400"), "zh", "id")
    assert issues
    app._set_translation_outcome("failed", "empty_or_rejected_translation")
    assert seen[-1]["issues"] and seen[-1]["candidate"].startswith("Target bulan November 400")


def test_indonesian_scale_words_count_as_the_same_quantity():
    assert app._delivery_validation_issues(NOTICE, NOTICE_ID.replace("4.000 ton", "4 ribu ton"), "zh", "id") == []
    assert app._delivery_validation_issues(NOTICE, NOTICE_ID.replace("4.000 ton", "3 ribu ton"), "zh", "id")


def test_provider_level_rejections_are_recorded_for_diagnostics():
    from types import SimpleNamespace as NS
    app._tl.__dict__.clear()
    validate = app._build_translation_response_validator("十一月目標量4000噸", "zh", "id")
    resp = NS(choices=[NS(message=NS(content="Target 4.000 ton"), finish_reason="length")])
    verdict = validate(resp, "openai")
    assert verdict[0] is False
    assert "truncated" in app._tl.last_rejection["issues"][0]
    assert app._tl.last_rejection["candidate"].startswith("Target 4.000")


def test_provider_exception_is_recorded_durably(monkeypatch):
    seen = []
    monkeypatch.setattr(app, "_event_log_write", lambda t, d: seen.append((t, d)))
    def boom(**kw):
        raise RuntimeError("all providers rejected: alignment:unit_count_mismatch")
    monkeypatch.setattr(app.ai.chat.completions, "create", boom)
    app._tl.__dict__.clear(); app._tl.tone, app._tl.group_id = "factory", "Cx"
    app.translate(_variant("現在比照"), "zh", "id")
    errors = [d for t, d in seen if t == "translation_provider_error"]
    assert errors and "alignment:unit_count_mismatch" in errors[0]["error"] and errors[0]["group_id"] == "Cx"
    assert app._diag_event_wanted("translation_provider_error")


def test_long_risky_notice_uses_low_effort_and_the_long_latency_window(monkeypatch):
    """Real case 2026-11-04: medium reasoning on this notice exceeded the 8 s
    realtime window ('Request timed out') and nothing was delivered."""
    from test_translation_instruction_cost_quality import response
    seen = {}
    def create(**kw):
        seen.update(kw); return response(NOTICE_ID)
    monkeypatch.setattr(app.ai.chat.completions, "create", create)
    app._tl.__dict__.clear(); app._tl.tone, app._tl.group_id = "factory", "Cx"
    out = app.translate(_variant("這陣子比照"), "zh", "id")
    assert out.startswith("Target bulan November")
    assert seen.get("reasoning_effort") in ("low", "none", None)
    assert seen.get("latency_profile") == "long_text"


def test_short_plain_message_keeps_the_fast_window(monkeypatch):
    from test_translation_instruction_cost_quality import response
    seen = {}
    def create(**kw):
        seen.update(kw); return response("Tes")
    monkeypatch.setattr(app.ai.chat.completions, "create", create)
    app._tl.__dict__.clear(); app._tl.tone, app._tl.group_id = "factory", "Cx"
    app.translate("測試", "zh", "id")
    assert seen.get("latency_profile") == "realtime_text"


def test_reviewed_notice_is_answered_from_memory_without_a_model_call(monkeypatch):
    calls = []
    monkeypatch.setattr(app.ai.chat.completions, "create", lambda **kw: calls.append(kw))
    app._tl.__dict__.clear(); app._tl.tone, app._tl.group_id = "factory", "Cx"
    out = app.translate(NOTICE, "zh", "id")
    assert "cuti tahunan" in out and not calls


def test_durable_diagnostics_do_not_burn_quota_on_normal_traffic(monkeypatch):
    commands = []
    monkeypatch.setattr(app, "_kv_enabled", lambda: True)
    monkeypatch.setattr(app, "_kv_command", lambda args, timeout=8: commands.append(args[0]))
    class Now:
        def submit(self, fn, *a, **k):
            fn(*a, **k)
    monkeypatch.setattr(app, "_EVENT_LOG_EXECUTOR", Now())
    monkeypatch.setattr(app, "_event_log_write_sync", lambda *a, **k: None)
    app._DIAG_RECENT.clear(); app._DIAG_KV_STATE["writes"] = 5
    # every translation starts and is delivered: nothing durable
    app._event_log_write("translation_outcome", {"status": "started", "group_id": "C1"})
    app._event_log_write("translation_outcome", {"status": "delivered", "group_id": "C1"})
    assert commands == []
    # a muted group's messages: one record per 10 minutes, one command each
    for _ in range(20):
        app._event_log_write("text_skipped", {"group_id": "C1", "reason": "group_translation_disabled"})
    assert commands == ["LPUSH"]
    # real failures are always kept
    app._event_log_write("translation_outcome", {"status": "failed", "group_id": "C1"})
    assert commands.count("LPUSH") == 2
