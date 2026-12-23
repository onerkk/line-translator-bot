"""Arrival time, elapsed monitoring and visibility have separate subjects."""
from datetime import datetime

import pytest

import conversation_context as context
import factory_chat_notice_semantics as chat
import factory_monitoring_notice as notice
import translation_mentions
import translation_quality_gate as gate
from translation_request_cache import scope


ARRIVAL = "早上王小民應該還是會進來"
WATCH = "今日拋光機被緊迫盯了一整個早上"
WINDOW = "0630～0800拋光設備不要被看到停機"
SOURCE = "，".join((ARRIVAL, WATCH, WINDOW)) + "。"
PRIOR = ("Pagi ini王小民 sepertinya tetap akan masuk. Hari ini mesin polishing diawasi ketat sepanjang pagi. "
         "Pukul 0630～0800, jangan sampai peralatan polishing terlihat berhenti.")
EXPECTED = ("Sepertinya 王小民 tetap akan masuk besok pagi. "
            "Hari ini, mesin polishing sudah diawasi dengan ketat sepanjang pagi. "
            "Besok pagi pukul 0630～0800, jangan sampai peralatan polishing terlihat dalam keadaan berhenti.")


def _translate(source):
    value = notice.direct(source, "zh-TW", "id-ID")
    assert value
    assert not notice.issues(source, value, "zh", "id")
    assert notice.repair(source, value, "zh", "id") == value
    return value


def _snapshot(source, hhmm, origin="event"):
    timestamp = datetime.fromisoformat(f"2026-01-04T{hhmm}:00+08:00").timestamp()
    return dict(context.empty("group", source), timestamp=timestamp, timestamp_origin=origin)


def test_confirmed_next_morning_is_local_to_two_future_clauses():
    assert _translate(SOURCE) == EXPECTED
    assert notice.arrival_name(SOURCE) == "王小民"
    assert set(notice.issues(SOURCE, PRIOR, "zh", "id")) == {
        "monitoring_notice:arrival", "monitoring_notice:stop_window"}
    assert notice.repair(SOURCE, PRIOR, "zh", "id") == EXPECTED
    assert "besok pagi" in " ".join(notice.hints(SOURCE, "zh", "id"))


@pytest.mark.parametrize("span", ["0630～0800", "07:15-09:45", "6:00至8:00", "0900 〜 0945"])
def test_use_current_event_only_and_never_retry_time_or_another_turn(span):
    source = SOURCE.replace("0630～0800", span)
    with scope():
        with context.scope(_snapshot(source, "20:05")):
            evening = _translate(source)
            assert evening.lower().count("besok pagi") == 2
        with context.scope(_snapshot(source, "07:05")):
            morning = _translate(source)
            assert all(day not in morning.lower() for day in ("besok", "pagi ini"))
            assert notice.issues(source, evening, "zh", "id")
        with context.scope(_snapshot(source, "07:05", "processing")):
            assert _translate(source) == evening
        with context.scope(_snapshot("不同的訊息，早上" + span, "07:05")):
            assert _translate(source) == evening


@pytest.mark.parametrize("first,last", [("今天早上", "今天"), ("今日上午", "明早"),
                                        ("明早", "明日"), ("後天早上", "後天早上")])
def test_explicit_dates_take_precedence_in_each_clause(first, last):
    source = SOURCE.replace("早上王", first + "王").replace("0630", last + "0630")
    with context.scope(_snapshot(source, "21:15")):
        arrival, report, warning = _translate(source).lower().split(". ")
    assert {"今": "pagi ini", "明": "besok pagi", "後": "lusa pagi"}[first[0]] in arrival
    assert "hari ini" in report and "besok" not in report
    assert warning.startswith({"今": "hari ini", "明": "besok", "後": "lusa"}[last[0]])


@pytest.mark.parametrize("source", [
    ARRIVAL, WATCH, WINDOW, ARRIVAL + "，" + WINDOW, ARRIVAL + "，" + WATCH, WATCH + "，" + WINDOW,
    SOURCE.replace("今日", "昨天"), SOURCE.replace("今日", ""), SOURCE.replace("拋光機", "研磨機"),
    SOURCE.replace("0630～0800", "1810～2000"), SOURCE.replace("0630～0800", "2115～0530"),
    SOURCE.replace("0630～0800", "0845～0745"), SOURCE.replace("早上王", "今天早上王"),
    SOURCE.replace("0630", "今天0630"), "，".join((WINDOW, WATCH, ARRIVAL)),
])
def test_no_day_rollover_from_clock_or_past_report_alone(source):
    with context.scope(_snapshot(source, "20:30")):
        assert "besok" not in _translate(source).lower()


@pytest.mark.parametrize("source,actor", [
    ("上午主管大概還是會進來", "atasan tetap akan masuk"),
    ("班長早上可能會過來", "kepala regu akan datang"),
    ("明早厂长应该仍然会进来", "kepala pabrik tetap akan masuk"),
    ("明天早上，二股股長應該會來", "kepala bagian Cold Drawing 2 akan datang"),
])
def test_translate_the_role_only_in_the_arrival(source, actor):
    source = SOURCE.replace(ARRIVAL, source)
    target = _translate(source)
    assert actor in target.split(". ")[0]
    assert not notice.arrival_name(source)
    assert "oleh" not in target and "karena" not in target


@pytest.mark.parametrize("name", ["阿甲", "Test User"])
def test_exact_protected_name_is_preserved_without_guessing_aliases(monkeypatch, name):
    source = SOURCE.replace("王小民", name)
    monkeypatch.setattr(translation_mentions, "_alias_lookup", lambda prefix, value: value == name)
    assert notice.arrival_name(source) == name
    assert _translate(source) == EXPECTED.replace("王小民", name)
    assert not notice.arrival_name(source.replace(name, "陌生人"))


@pytest.mark.parametrize("separator", ["。", "，", ", ", "；", "。\n", "\n"])
def test_broadcast_and_mask_are_never_the_person_who_arrives(separator):
    prefix = "@All __MENTION_2__  "
    source = prefix + SOURCE.replace("，", separator) + " 🙏"
    assert notice.arrival_name(source) == "王小民"
    assert _translate(source) == prefix + EXPECTED + " 🙏"
    assert notice.issues(source, EXPECTED, "zh", "id")


def test_other_machine_ranges_and_simplified_script():
    source = "上午班长应该还是会进来，今天研磨设备被紧盯了一整个上午，0715到0930研磨机别被看见停机！"
    result = _translate(source)
    assert "peralatan grinding sudah diawasi" in result
    assert "Besok pagi pukul 0715–0930, jangan sampai mesin grinding terlihat" in result
    assert result.endswith("!") and "polishing" not in result


def test_alternate_indonesian_word_order_and_passive_are_accepted():
    candidate = ("Besok pagi, 王小民 sepertinya tetap akan masuk. "
                 "Sepanjang pagi tadi, mesin polishing dipantau dengan ketat. "
                 "Besok pagi jam 0630 sampai 0800, jangan sampai peralatan polishing terlihat berhenti.")
    assert not notice.issues(SOURCE, candidate, "zh", "id")
    assert notice.repair(SOURCE, candidate, "zh", "id") == candidate


@pytest.mark.parametrize("old,new", [
    ("Sepertinya ", ""), ("Sepertinya ", "Pasti "), ("王小民", "主管"), (" 王小民 ", "王小民"),
    ("tetap akan", "akan"), ("tetap akan", "sudah"), ("akan masuk", "tidak akan masuk"),
    ("besok pagi", "pagi ini"), ("Hari ini", "Besok pagi"), ("Hari ini", "Karena hari ini"),
    ("diawasi", "diawasi oleh 王小民"), ("sudah diawasi", "akan diawasi"),
    ("dengan ketat", ""), ("sepanjang pagi", "pagi"), ("mesin polishing", "mesin grinding"),
    ("Besok pagi pukul", "Pukul"), ("0630", "0600"), ("0800", "0830"),
    ("jangan sampai", "pastikan"), ("terlihat dalam keadaan berhenti", "berhenti"),
    ("terlihat dalam keadaan berhenti", "terlihat beroperasi"), ("peralatan polishing", "mesin E824"),
    ("jangan sampai", "jangan sampai 王小民 melihat"),
    ("berhenti.", "berhenti. Nyalakan kembali mesin."),
])
def test_time_subject_equipment_and_modality_must_agree_with_each_local_clause(old, new):
    bad = EXPECTED.replace(old, new)
    assert notice.issues(SOURCE, bad, "zh", "id")
    assert notice.repair(SOURCE, bad, "zh", "id") == EXPECTED


@pytest.mark.parametrize("source", [
    "如果" + SOURCE, "「" + SOURCE + "」", SOURCE + "要注意安全", SOURCE + "嗎？", "有人說" + SOURCE,
    SOURCE.replace("王小民", "拋光機"), SOURCE.replace("王小民", "研磨股"), SOURCE.replace("王小民", "王主管"),
    SOURCE.replace("王小民", ""), SOURCE.replace("應該", "確定"), SOURCE.replace("會進來", "不會進來"),
    SOURCE.replace("被緊迫", "被主管緊迫"), SOURCE.replace("被緊迫", "沒被緊迫"),
    SOURCE.replace("緊迫盯了", "緊迫盯"), SOURCE.replace("一整個早上", "五分鐘"),
    SOURCE.replace("不要被看到", "不要"), SOURCE.replace("不要被看到", "可以被看到"),
    SOURCE.replace("0630", "0660"), SOURCE.replace("0800", "2500"), SOURCE.replace("拋光設備", "E824拋光設備"),
    "今天不要隨便停機", "主管進來了", ARRIVAL + "，" + ARRIVAL,
])
def test_extra_content_unknown_people_and_other_actions_remain_intact(source):
    assert not notice.direct(source, "zh", "id")
    assert not notice.arrival_name(source)
    assert not notice.issues(source, PRIOR, "zh", "id")
    assert notice.repair(source, PRIOR, "zh", "id") == PRIOR


def test_only_chinese_to_indonesian_nonempty_candidates_are_repaired():
    assert not notice.direct(SOURCE, "id", "zh")
    assert not notice.hints(SOURCE, "zh", "en")
    assert not notice.issues(SOURCE, PRIOR, "en", "id")
    assert not notice.repair(SOURCE, "", "zh", "id")


@pytest.mark.parametrize("source", [
    SOURCE, SOURCE + "沒拍到裡面。", "沒拍到裡面。" + SOURCE, "等等處理。\n" + SOURCE.replace("，", "。"),
])
@pytest.mark.parametrize("first,second", [("07:05", "20:05"), ("19:34", "09:00")])
def test_same_text_in_one_request_must_recheck_original_clock_across_generation_and_validation(source, first, second):
    with scope():
        with context.scope(_snapshot(source, first)):
            previous = chat.direct(source, "zh", "id")
            assert previous and gate.validate_translation(source, previous, "zh", "id").ok
            assert ("besok pagi" in previous) == (first > "12:00")
        with context.scope(_snapshot(source, second)):
            current = chat.direct(source, "zh", "id")
            assert current and current != previous
            assert ("besok pagi" in current) == (second > "12:00")
            assert ("besok pagi" in chat.build_prompt(source, "zh", "id")) == (second > "12:00")
            assert not chat.translation_issues(source, current, "zh", "id")
            assert chat.translation_issues(source, previous, "zh", "id")
            assert chat.canonicalize(source, previous, "zh", "id") == current
            assert not gate.validate_translation(source, previous, "zh", "id").ok
            assert gate.validate_translation(source, current, "zh", "id").ok
            if source != SOURCE:
                assert context.current_for(SOURCE) is None
