"""A message that says something is translated; only what we know to be codes and names stays silent.

On 2026-12-30 the rule that keeps "BF 2" silent turned out to judge by looks (capitals, a digit, a
hyphen). It had swallowed every message of up to 30 letters typed in capitals (AWAS LANTAI LICIN,
I9 MATI) and a lone "hati2", without a word to anybody.
"""
import json
from pathlib import Path
import re
from types import SimpleNamespace

import pytest

import app
import factory_station_catalog
import plant_handbook

ROOT = Path(__file__).resolve().parent


@pytest.fixture(autouse=True)
def _own_state(monkeypatch):
    monkeypatch.setattr(app, "CUSTOMER_NAMES", ["KOMEX", "OME", "LE", "IM", "宏泰"])
    monkeypatch.setattr(app, "_line_user_protected_names", lambda: ["Budi 阿布"])
    monkeypatch.setattr(app._tl, "group_id", "", raising=False)


@pytest.mark.parametrize("text", [
    "AWAS LANTAI LICIN", "I9 MATI", "MATI LAMPU", "BLM", "SISA 2", "JAM 8", "TGL 30", "BESOK LIBUR", "SIAP PAK",
    "hati-hati", "HATI-HATI", "pelan-pelan", "hati2", "HATI2", "sama2", "10menit", "2jam", "jm8", "5hr", "2ton",
    "KTP", "BPJS", "NG", "PM160 出問題", "BF 2 rusak", "宏泰 3噸", "ORISTAR",
])
def test_whatever_is_not_a_known_code_is_translated(text):
    assert not app._is_pure_equipment_code(text)


@pytest.mark.parametrize("text", [
    "BF 2", "BF 3 i 16", "I5/i15", "i 9", "E 6-1", "BF2、BF3", "CYA", "C3-R", "PM160", "OK", "HOLD", "I9 OK",
    "7J576102A", "ID 7J576102A OL", "16 x 3", "LE", "宏泰", "宏泰 16", "KOMEX, BF2", "Budi 阿布",
])
def test_known_codes_numbers_and_names_cost_nothing(text, monkeypatch):
    monkeypatch.setattr(app, "translate_openai", lambda *_a, **_k: pytest.fail("nothing to translate"))
    assert app.translate(text, "id", "zh") is None
    assert app._translation_was_intentionally_skipped()


def test_every_machine_is_a_known_code_and_no_plant_word_is():
    for code in factory_station_catalog.catalog()["equipment"]:
        assert app._is_pure_equipment_code(code) and app._is_pure_equipment_code(code.lower()), code
    words = {key for line in plant_handbook._entries("id") for key in line.keys} | set(app.ID_NORMALIZATION_MAP)
    same = {word.lower() for word in app._SAME_IN_BOTH_LANGUAGES} | {code.lower() for code in factory_station_catalog.catalog()["equipment"]}
    assert len(words) > 250
    for word in words - same:
        if not re.fullmatch(r"[\d\W]+", word):
            assert not app._is_pure_equipment_code(word.upper()) and not app._is_pure_equipment_code(word), word


def test_no_message_we_ever_saw_is_swallowed_in_capitals_either():
    sources = [item for path in (ROOT / "translation_reviews").glob("*.json")
               for item in json.loads(path.read_text(encoding="utf-8"))["items"]]
    sources += json.loads((ROOT / "translation_exam.json").read_text(encoding="utf-8"))["items"]
    for item in sources:
        for text in (item["source"], item["source"].upper(), item["source"].lower()):
            assert not app._is_pure_equipment_code(text), text


# -- the answer is the message again ----------------------------------------
def _answers(monkeypatch, answer):
    def pipeline(text, src, tgt):
        app._set_translation_outcome("delivered" if answer(text) else "failed")
        return answer(text)
    monkeypatch.setattr(app, "_translate_unsanitized", pipeline)


@pytest.mark.parametrize("text", ["ORISTAR", "Oristar", "EH28", "oristar 3", "16 mm"])
def test_a_card_that_only_repeats_the_message_is_not_sent(text, monkeypatch):
    _answers(monkeypatch, str.upper)
    assert app.translate(text, "auto", "zh") is None
    assert app._get_translation_outcome() == {"status": "skipped", "reason": "same_in_both_languages"}


@pytest.mark.parametrize("text,src", [
    ("AWAS LANTAI LICIN", "id"), ("barang sudah habis pak", "id"), ("地板很滑", "zh"), ("Good morning everyone", "en"),
])
def test_a_sentence_that_comes_back_untranslated_does_not_disappear(text, src, monkeypatch):
    _answers(monkeypatch, str)
    assert app.translate(text, src, "id" if src == "zh" else "zh") == text
    assert not app._translation_was_intentionally_skipped()


def test_somebody_who_asked_for_an_answer_gets_the_code_back(monkeypatch):
    """A private chat, a notice or the interpreter page may not say "failed" about BF 2."""
    assert app._translation_or_same("BF 2", "id", "zh") == "BF 2"
    assert "BF 2" in app.make_notice("BF 2").split("🇮🇩")[1] and "failed" not in app.make_notice("BF 2")
    assert "failed" not in app.make_notice_from_other("BF 2", "id")
    _answers(monkeypatch, lambda _text: None)
    assert app._translation_or_same("mesin rusak", "id", "zh") is None
    assert "translation failed" in app.make_notice("機台壞了")


@pytest.mark.parametrize("attempt,payload", [
    ("_translation_retry_image_attempt", {"ocr_text": "BF 2", "wo_setting": False}),
    ("_translation_retry_audio_attempt", {"transcribed_text": "BF 2"}),
    ("_translation_retry_video_attempt", {"ocr_text": "BF 2"}),
])
def test_a_photo_or_recording_with_only_a_code_is_finished_not_failed(attempt, payload, monkeypatch):
    done = []
    monkeypatch.setattr(app, "_delivery_checkpoint", lambda *_a, **_k: None)
    monkeypatch.setattr(app, "_translation_retry_push", lambda *_a, **_k: pytest.fail("nothing to send"))
    monkeypatch.setattr(app, "_complete_durable_text_job", lambda key, **_k: done.append(key) or True)
    job = {"job_key": "job", "payload": {"message_id": "m", "group_id": "g", "tgt": "id", **payload}}
    assert getattr(app, attempt)(job) is True and done == ["job"]
    _answers(monkeypatch, lambda _text: None)
    assert not getattr(app, attempt)(job) and done == ["job"]                # A real failure is still one.


def test_a_private_chat_answers_a_bare_code(monkeypatch):
    sent = []
    monkeypatch.setattr(app, "dm_master_enabled", True)
    monkeypatch.setattr(app, "_send_reply_with_push_fallback", lambda **kw: sent.append(kw["fallback_text"]) or (None, "reply"))
    monkeypatch.setattr(app, "_schedule_text_translation_retry", lambda *_a, **_k: None)
    monkeypatch.setattr(app, "_complete_durable_text_job", lambda *_a, **_k: True)
    event = SimpleNamespace(source=SimpleNamespace(user_id="U" + "7" * 32, group_id=None, room_id=None, type="user"),
                            reply_token="r", webhook_event_id="private-code", delivery_context=None, timestamp=0, mode="active",
                            message=SimpleNamespace(id="private-code", text="BF 2", mention=None, quote_token=None,
                                                    quoted_message_id=None, emojis=None))
    app.handle_message(event)
    assert len(sent) == 1 and sent[0].endswith("BF 2")
