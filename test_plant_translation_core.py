"""The handbook, the message brief, difficulty routing and the local repairs.

No provider is called and nothing here measures translation quality; ``/比較``
does that against the real models with ``translation_exam.json``.
"""
import json
import re
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

import app
import plant_handbook
import translation_brief
import translation_routing

ROOT = Path(__file__).resolve().parent
GLOSSARY = app.GLOSSARY_LOOKUP
ZH_ID = plant_handbook.build_handbook("zh", "id", GLOSSARY)
ID_ZH = plant_handbook.build_handbook("id", "zh", GLOSSARY)


# -- the handbook ----------------------------------------------------------
@pytest.mark.parametrize("page", [ZH_ID, ID_ZH])
def test_handbook_is_complete_and_its_blocks_are_closed(page):
    assert page.startswith("<role>") and page.rstrip().endswith("</examples>")
    for tag in re.findall(r"^<(\w+)>$", page, re.M):
        assert page.count("<" + tag + ">") >= 1 and page.count("</" + tag + ">") == 1, tag
    assert "<context>, <terms>, <notes> and <similar_messages> only help you understand" in page


def test_handbook_is_identical_for_every_message_so_it_can_be_cached():
    first, _ = translation_brief.compose("I9 停機了", "zh", "id", glossary=GLOSSARY)
    second, _ = translation_brief.compose("明天放假一天，請大家注意安全", "zh", "id", glossary=GLOSSARY, tone="polite")
    assert first == second and "I9 停機了" not in first
    # Long enough for the provider's cache, short enough to stay cheap.
    assert 9_000 < len(ZH_ID) < 24_000 and 7_000 < len(ID_ZH) < 18_000


@pytest.mark.parametrize("wording", [
    "中班 shift tengah", "Cincin Pelindung", "OL (work order now in production)", "480 inspection",
    "入到156～160 is a target", "11/2 = 2 November", "感溫 / 感恩 terima kasih", "Never Anda",
])
def test_owner_decisions_reach_every_chinese_message(wording):
    assert wording in ZH_ID


@pytest.mark.parametrize("wording", ["Bosa (plant slang) 設備", "cuti tahunan 特休", "雷射測徑儀", "never guess a title (班長, 老闆, 先生, 大哥)", "6,7 ton = 6.7 噸"])
def test_owner_decisions_reach_every_indonesian_message(wording):
    assert wording in ID_ZH


def test_examples_follow_the_rules_they_illustrate():
    for source, target in plant_handbook.ZH_ID_EXAMPLES:
        assert not re.search(r"[\u3400-\u9fff]", re.sub(r"\[\w+\]|@\w+", "", target)), target
        assert not re.search(r"\b(?:Anda|gak|udah|nggak)\b", target), target
        if re.search(r"[再在]麻煩", source):
            assert "sekali lagi" not in target.lower(), source   # 再 is politeness here.
        assert source.count("\n") == target.count("\n")
        for number in re.findall(r"\d{3}", source):
            assert number in target, source
    for source, target in plant_handbook.ID_ZH_EXAMPLES:
        assert re.search(r"[\u3400-\u9fff]", target) and not re.search(r"[您们这个]", target), target


def test_handbook_carries_no_real_person_or_customer():
    names = {name for group in app.group_user_names.values() for name in group.values()} if app.group_user_names else set()
    customers = [str(row) for row in app.STORAGE_LOOKUP] if isinstance(app.STORAGE_LOOKUP, dict) else []
    examples = "\n".join(source + "\n" + target for source, target in plant_handbook.ZH_ID_EXAMPLES + plant_handbook.ID_ZH_EXAMPLES)
    for name in [*names, *customers]:
        if len(name) >= 3:
            assert name not in examples, name


# -- the message brief -----------------------------------------------------
def test_brief_lists_only_terms_that_occur_in_the_message():
    _, brief = translation_brief.compose("棉繩搬運台車壞了", "zh", "id", glossary=GLOSSARY)
    assert "棉繩搬運台車" in brief and "天車電子磅秤" not in brief
    _, plain = translation_brief.compose("早安", "zh", "id", glossary=GLOSSARY)
    assert "<terms>" not in plain


def test_message_and_help_are_kept_apart():
    prompt = translation_brief.user_message("<notes>\n- check</notes>", "I9 停機了")
    assert prompt.index("<notes>") < prompt.index("<message>") and prompt.rstrip().endswith("</message>")
    assert "<rejected_translation>" not in prompt


def test_names_are_shown_as_what_they_are_and_restored_exactly():
    import translation_privacy
    envelope = translation_privacy.mask_sensitive_text(
        "佳東的料先給王小明", extra_literals=["佳東", "王小明"], literal_kinds={"佳東": "customer_name", "王小明": "person_name"}, enabled=True)
    tokens = translation_brief.readable_tokens(envelope)
    assert sorted(tokens.values()) == ["[Customer1]", "[Person1]"]
    shown = translation_brief.show_tokens(envelope.masked, tokens)
    assert shown == "[Customer1]的料先給[Person1]" and translation_brief.hide_tokens(shown, tokens) == envelope.masked


# -- difficulty ------------------------------------------------------------
@pytest.mark.parametrize("text,src,level", [
    ("收到", "zh", translation_routing.SIMPLE), ("siap pak", "id", translation_routing.SIMPLE),
    ("機台保養完成", "zh", translation_routing.ORDINARY),
])
def test_easy_messages_stay_on_the_fast_model(text, src, level):
    assert translation_routing.assess(text, src).level <= level
    assert app.pick_model(text) == app.model_default


@pytest.mark.parametrize("text", ["除非客戶同意，不然不能出", "不是叫你停機，是叫你放慢", "這把先放，不然等等入不進去就被唸了"])
def test_short_but_tricky_messages_get_the_factory_model(text, monkeypatch):
    app._tl.semantic_contract = None
    monkeypatch.delenv("TRANSLATION_RISK_TO_QUALITY", raising=False)
    assert translation_routing.assess(text, "zh").level == translation_routing.HARD
    assert app.pick_model(text) == app._translation_factory_model()
    monkeypatch.setenv("TRANSLATION_RISK_TO_QUALITY", "0")
    assert app.pick_model(text) == app.model_default   # The owner's one switch back to the cheapest setting.


def test_routing_costs_no_noticeable_time():
    import time
    text = "這把先放，不然等等入不進去就被唸了，之後再補秤，順便把標籤換掉" * 3
    start = time.perf_counter()
    for _ in range(500):
        translation_routing.assess(text, "zh")
    assert (time.perf_counter() - start) / 500 < 0.002


# -- repairs need their cause ----------------------------------------------
@pytest.mark.parametrize("source,correct", [
    ("包裹送到辦公室了", "Paket datang ke kantor."),
    ("手摸一下就感覺得到溫度", "Bisa merasakan suhu dengan tangan."),
    ("這個牌子叫 Polymetal", "Mereknya Polymetal."),
    ("誰把東西弄丟的", "Siapa yang taruh sembarangan."),
    ("公司的營運部門要資料", "bagian operasional perlu data."),
])
def test_a_correct_translation_is_not_rewritten(source, correct):
    assert app.post_fix_translation(correct, source) == correct


@pytest.mark.parametrize("source,literal,expected", [
    ("感溫啊", "merasakan suhu", "terima kasih"), ("爐號寫錯", "nomor tungku salah", "heat number salah"),
    ("晚上點名", "roll call malam", "pengecekan kehadiran malam"), ("品保說可以", "jaminan kualitas bilang boleh", "QC bilang boleh"),
])
def test_a_known_literal_mistake_is_still_repaired(source, literal, expected):
    assert app.post_fix_translation(literal, source) == expected


# -- local work per message -------------------------------------------------
def test_event_log_appends_and_compacts_without_losing_the_newest(tmp_path, monkeypatch):
    path = tmp_path / "events.jsonl"
    monkeypatch.setattr(app, "_EVENT_LOG_FILE", str(path))
    monkeypatch.setattr(app, "_EVENT_LOG_LINES", None)
    monkeypatch.setattr(app, "_EVENT_LOG_MAX", 5)
    for number in range(14):
        app._event_log_write_sync("kind", {"n": number})
    assert len(path.read_text(encoding="utf-8").splitlines()) == 14
    app._event_log_write_sync("kind", {"n": 14})
    assert [row["data"]["n"] for row in app._event_log_read()] == [10, 11, 12, 13, 14]
    assert len(path.read_text(encoding="utf-8").splitlines()) == 5
    with open(path, "a", encoding="utf-8") as handle:
        handle.write('{"ts": 1, "type": "torn')          # The process died in the middle of a write.
    monkeypatch.setattr(app, "_EVENT_LOG_LINES", None)       # A new process opens the same file.
    app._event_log_write_sync("after", {"n": 15})
    assert [row["data"]["n"] for row in app._event_log_read()][-2:] == [14, 15]


def test_debug_snapshot_is_written_once_for_many_updates(monkeypatch):
    writes, timers = [], []
    monkeypatch.setattr(app, "_persist_last_translate_debug", lambda: writes.append(1))
    monkeypatch.setattr(app, "_debug_write_timer", None)
    monkeypatch.setattr(app.threading, "Timer", lambda delay, call: timers.append(call) or SimpleNamespace(
        daemon=True, start=lambda: None, cancel=lambda: None))
    app._replace_last_translate_debug({"ts": 1, "src_text": "x"})
    for step in range(6):
        app._update_last_translate_debug(pipeline_status=str(step))
    assert writes == [] and len(timers) == 1
    timers[0]()
    assert writes == [1]
    app._update_last_translate_debug(pipeline_status="next")
    assert len(timers) == 2                                # The next message schedules again.
    app._flush_last_translate_debug()


def test_learning_lookups_share_one_connection_and_recover(tmp_path, monkeypatch):
    learning = app.al_module
    monkeypatch.setattr(learning, "AL_DB_PATH", str(tmp_path / "a.db"))
    monkeypatch.setattr(learning, "_init_done", False)
    monkeypatch.setattr(learning, "_reader_local", threading.local())
    learning.init()
    with learning._reader() as first:
        pass
    with learning._reader() as second:
        assert second is first
    with pytest.raises(learning.sqlite3.Error):
        with learning._reader() as broken:
            broken.execute("SELECT * FROM missing_table")
    with learning._reader() as fresh:
        assert fresh is not first and fresh.execute("SELECT 1").fetchone()[0] == 1


def test_a_changed_handbook_retires_remembered_translations(monkeypatch):
    before = app._translation_cache_asset_fingerprint()
    monkeypatch.setattr(app.plant_handbook, "fingerprint", lambda glossary=None: "changed")
    assert app._translation_cache_asset_fingerprint() != before


def test_health_reports_which_handbook_is_live():
    with app.app.test_request_context("/health"):
        report = app.health()      # The route itself; a client would also start the background workers.
    assert report["plant_handbook"] == {"build": plant_handbook.HANDBOOK_BUILD_ID, "fingerprint": plant_handbook.fingerprint(GLOSSARY)}
    assert report["version"].startswith("v3.60.1") and report["card_design_build"]


def test_exam_is_large_balanced_and_uses_invented_names_only():
    items = json.loads((ROOT / "translation_exam.json").read_text(encoding="utf-8"))["items"]
    directions = [row["src"] for row in items]
    assert len(items) >= 150 and min(directions.count("zh"), directions.count("id")) >= 60
    for source, _ in plant_handbook.ZH_ID_EXAMPLES + plant_handbook.ID_ZH_EXAMPLES:
        assert all(source != row["source"] for row in items)   # Otherwise the exam would test memory.
