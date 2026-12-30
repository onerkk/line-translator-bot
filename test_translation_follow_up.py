"""An answer known to be unusable gets one question, through the real provider layer.

The older test of the owner-reviewed wording replaced the whole provider call, so it
passed while the once-only limit refused the correction in every real message.
"""
import json
import re
from types import SimpleNamespace

import pytest

import ai_provider
import app
import translation_follow_up as follow
from test_translation_instruction_cost_quality import offline_transport, response  # noqa: F401

TOKEN = "__MENTION_0__"


@pytest.fixture
def model(offline_transport, monkeypatch):
    """Answers in order; every request is recorded as the provider would see it."""
    offline_transport["active_provider"] = "openai"
    monkeypatch.setattr(follow, "_names_kept", type(follow._names_kept)())
    state = SimpleNamespace(answers=[], calls=[])

    def dispatch(provider, **kwargs):
        state.calls.append(dict(kwargs, provider=provider))
        answer = state.answers[min(len(state.calls), len(state.answers)) - 1]
        if isinstance(answer, Exception):
            raise answer
        return response(answer)

    monkeypatch.setattr(ai_provider, "_dispatch_provider", dispatch)
    before = dict(app._tl.__dict__)
    yield state
    app._tl.__dict__.clear()
    app._tl.__dict__.update(before)


def translate(model, text, *answers, src="zh", tgt="id"):
    model.answers, model.calls = list(answers), []
    app._tl.__dict__.clear()
    app._tl.tone, app._tl.group_id, app._tl.eval_no_cache = "factory", "", True
    return app.translate(text, src, tgt)


@pytest.mark.parametrize("text,src,first,second,word", [
    ("你那邊還有手套嗎？給我兩雙", "zh", "Kamu masih punya sarung tangan di sana? Beri saya 兩雙.",
     "Di tempatmu masih ada sarung tangan? Minta dua pasang.", "兩雙"),
    ("麻煩檢查那邊的料架", "zh", "Tolong cek 料架 di sana.", "Tolong cek rak material di sana.", "料架"),
    ("今天傍晚會停電，先把資料存檔", "zh", "Sore ini 停電, simpan data dulu.", "Sore ini listrik padam, simpan data dulu.", "停電"),
    ("besok saya libur ya pak", "id", "明天我 libur。", "明天我放假。", "libur"),
])
def test_words_left_in_the_source_language_are_finished_by_the_same_model(model, text, src, first, second, word):
    out = translate(model, text, first, second, src=src, tgt="id" if src == "zh" else "zh")
    assert out == second
    assert len(model.calls) == 2 and model.calls[0]["model"] == model.calls[1]["model"]
    turns = model.calls[1]["messages"]
    assert turns[:-2] == model.calls[0]["messages"]               # The cached handbook is read again, not rewritten.
    assert turns[-2] == {"role": "assistant", "content": first} and word in turns[-1]["content"]


@pytest.mark.parametrize("answer,sent", [
    ("Material {宏泰} sudah tiba.", "Material 宏泰 sudah tiba."),
    ("Material { 宏泰 } sudah tiba.", "Material 宏泰 sudah tiba."),
])
def test_a_name_marked_by_the_model_needs_no_question(model, answer, sent):
    """Asking about every new name took the slowest messages from 2.3 to 3.5 seconds (/比較 60, 2026-12-26)."""
    assert translate(model, "宏泰的料到了", answer) == sent and len(model.calls) == 1
    # Known from now on, also when it is not marked.
    said = "Material 宏泰 belum selesai."
    assert translate(model, "宏泰的料還沒好", said) == said and len(model.calls) == 1


def test_an_unmarked_name_may_stay_and_is_asked_about_once(model):
    said = "Material 宏泰 sudah tiba."
    assert translate(model, "宏泰的料到了", said, said) == said and len(model.calls) == 2
    assert "stays exactly as it is" in model.calls[1]["messages"][-1]["content"]      # Never turned into Latin letters.
    said = "Material 宏泰 belum selesai."
    assert translate(model, "宏泰的料還沒好", said) == said and len(model.calls) == 1


def test_braces_never_reach_the_reader(model):
    app._tl.__dict__.clear()
    assert translate(model, "@All 大家注意", "@All {大家} perhatikan.", "@All Semuanya, mohon perhatikan.").count("{") == 0
    asked = follow.FollowUp("x", "zh", "id")
    assert asked.clean('{"segments": [{"unit_id": "s1", "text": "{小明} datang"}]}') == '{"segments": [{"unit_id": "s1", "text": "小明 datang"}]}'
    assert asked.clean("Insinyur Kepala {[Person1]} dan {__MENTION_0__} datang") == "Insinyur Kepala [Person1] dan __MENTION_0__ datang"
    # However it is written: twice, full width, around a Latin name, around two names.
    for answer, sent in (("{{小明}} datang", "小明 datang"), ("｛小明｝ datang", "小明 datang"), ("{Andi} besok cuti", "Andi besok cuti"),
                         ("{小華 dan 小麗} datang", "小華 dan 小麗 datang"), ('{ "text": "{Andi} cuti" }', '{ "text": "Andi cuti" }')):
        assert asked.clean(answer) == sent
    assert follow.kept_as_name("小華") and follow.kept_as_name("小麗")
    assert follow.FollowUp("代碼 {A1} 壞了", "zh", "id").clean("Kode {A1} rusak") == "Kode {A1} rusak"      # Part of the message.
    assert follow.FollowUp("x", "id", "zh").clean("{料}") == "{料}"           # Chinese answers are left alone.


@pytest.mark.parametrize("term", ["天車電子磅秤", "束帶", "料架", "砂帶"])
def test_a_plant_word_is_never_taken_for_a_name(model, term):
    """In the glossary or in the handbook: it is a word, whatever the model says."""
    assert term in app.GLOSSARY_LOOKUP or term in app.plant_handbook.words()
    said = term + " rusak."
    translate(model, term + "壞了", said, said)
    assert not follow.kept_as_name(term)
    translate(model, term + "壞了", "{" + term + "} rusak.", said)
    assert len(model.calls) == 2 and not follow.kept_as_name(term)


@pytest.mark.parametrize("source,answer,src,tgt,names", [
    ("I9 停機了", "Mesin I9 berhenti.", "zh", "id", ()),
    ("大成的料先放", "Material 大成 di-release dulu.", "zh", "id", ("大成",)),
    (TOKEN + " 收到", TOKEN + " Siap.", "zh", "id", ()),
    ("@小麥（研磨股班長） 收到", "@小麥（研磨股班長） Siap.", "zh", "id", ()),
    ("[Customer1]的料", "Material [Customer1]", "zh", "id", ()),
    ("@小麥 （研磨股班長） 收到", "@小麥 （研磨股班長） Siap.", "zh", "id", ("小麥", "@小麥 （研磨股班長）")),
    ("berat 35 kg, 0,04 mm, tidak bisa OKGO, HOLD dulu", "重量 35 kg，0.04 mm，沒辦法按 OKGO，先 HOLD。", "id", "zh", ()),
    ("Andi belum datang, cek https://line.me/abc dan bf3", "Andi 還沒來，看一下 https://line.me/abc 和 BF3。", "id", "zh", ()),
    ("id ini di hold, tag belum keluar", "這個 ID 被 hold 了，tag 還沒出來。", "id", "zh", ()),
    ("今天加班", "今日は残業です", "zh", "ja", ()),
])
def test_names_codes_units_and_buttons_are_not_untranslated_words(source, answer, src, tgt, names):
    assert follow.untranslated_words(source, answer, src, tgt, names) == []


@pytest.mark.parametrize("source,answer,left", [
    ("AWAS LANTAI LICIN, ADA OLI", "小心 LANTAI 很滑，有油。", ["LANTAI"]),
    ("BARANG ORISTAR BELUM RELEASE", "ORISTAR 的料還沒 RELEASE。", ["ORISTAR", "RELEASE"]),
    ("BERAT 35 kg, BELUM RELEASE", "重量 35 kg，還沒 RELEASE。", ["RELEASE"]),
    ("Awas LANTAI licin", "小心 LANTAI 很滑。", []),                # Capitals inside an ordinary message: a name or a code.
    ("CYA MATI, ERP DAN MES JUGA", "CYA 停了，ERP 和 MES 也是。", []),
    (TOKEN + " BELUM OL", TOKEN + " 還沒按 OL。", []),
])
def test_a_message_in_capitals_is_checked_like_any_other(source, answer, left):
    """Until 2026-12-30 such messages were not translated at all, so nobody saw that words could stay behind."""
    assert follow.untranslated_words(source, answer, "id", "zh", ("CYA",)) == left


def test_a_new_customer_in_capitals_is_asked_about_once(model):
    said = "ORISTAR 的料用完了。"
    for text in ("BARANG ORISTAR SUDAH HABIS", "BARANG ORISTAR HABIS LAGI"):
        assert "ORISTAR" in translate(model, text, said, said, src="id", tgt="zh")
    assert len(model.calls) == 1 and follow.kept_as_name("ORISTAR")


@pytest.mark.parametrize("second", [
    "Kencangkan baut dulu, baru nyalakan mesin.",                  # lost the torque
    "Baut.", "", TimeoutError("offline"),
])
def test_the_first_answer_stays_when_the_second_is_not_better(model, second):
    first = "Kencangkan 螺絲 dulu, torsi 45, baru nyalakan mesin."
    assert translate(model, "把螺絲鎖緊再開機，扭力 45", first, second) == first
    assert len(model.calls) == 2 and app._tl.cacheable is False


def test_a_fault_in_our_own_check_never_loses_the_answer(model, monkeypatch):
    monkeypatch.setattr(app, "_owner_rejected_wording", lambda *a: 1 / 0)
    assert translate(model, "I9 還沒好", "Mesin I9 belum selesai.") == "Mesin I9 belum selesai."
    assert len(model.calls) == 1


def test_an_unfinished_answer_is_never_remembered(model):
    """「料架」left in Chinese used to pass every check and was stored for the next time."""
    text, left, done = "麻煩檢查後面的料架", "Tolong cek 料架 di belakang.", "Tolong cek rak material di belakang."
    def ask(*answers):
        model.answers, model.calls = list(answers), []
        app._tl.__dict__.clear()
        app._tl.tone, app._tl.group_id = "factory", "C-follow-up"
        return app.translate(text, "zh", "id"), len(model.calls)
    assert ask(left, left) == (left, 2)
    assert ask(left, left) == (left, 2)            # The model is asked again: nothing was stored.
    assert ask(left, done) == (done, 2)
    assert ask(left) == (done, 0)                  # A finished one is remembered as usual.


def test_time_formats_are_the_same_number():
    asked = follow.FollowUp("七點半前會放", "zh", "id", rejected=lambda answer: ["diletakkan"] if "diletakkan" in answer else [])
    assert asked.better("Akan diletakkan sebelum pukul 7.30.", "Data akan di-release sebelum pukul 07:30.")
    assert not asked.better("Akan diletakkan sebelum pukul 7.30.", "Data akan di-release sebelum pukul 8.")


def test_wording_the_owner_marked_as_wrong_is_corrected_once(model):
    """Promised on 2026-10-21, but the once-only limit refused the correction every time."""
    text, wrong, right = "這台下面怎麼都是鐵屎", "Kenapa di bawah mesin ini semuanya kotoran besi?", "Kenapa di bawah mesin ini semuanya serpihan besi?"
    assert translate(model, text, wrong, right) == right
    assert len(model.calls) == 2 and "kotoran besi" in model.calls[1]["messages"][-1]["content"]
    assert "Wrong here: kotoran besi" in model.calls[0]["messages"][-1]["content"]      # It had been told already.
    assert translate(model, text, right) == right and len(model.calls) == 1             # A clean answer costs nothing more.
    assert translate(model, text, wrong, wrong) == wrong and len(model.calls) == 2      # Never a third request.


def test_there_is_never_a_third_request(model):
    first = "Tolong cek 料架 di sana."
    translate(model, "麻煩檢查那邊的料架", first, first)
    assert len(model.calls) == 2
    # The one spare request was needed because the first returned nothing.
    out = translate(model, "麻煩檢查那邊的料架", TimeoutError("offline"), first)
    assert out == first and len(model.calls) == 2


def test_a_long_notice_is_finished_in_the_same_structured_form(model):
    text = ("Shift tengah bantu input 19 ton, target hari ini tembus 130 ton.\n\nTarget pemasukan gudang bulan ini "
            "dinaikkan menjadi 3600 ton. Mulai besok sampai akhir bulan, rata-rata 143 ton per hari. Sampai akhir "
            "bulan, tenaga kerja akan diprioritaskan untuk membuka tiga stasiun. Harap atur waktu masuk gudang lebih merata.")
    translate(model, text, "{}", src="id", tgt="zh")
    ids = re.findall(r'"unit_id": "([^"]+)"', model.calls[0]["messages"][-1]["content"])
    assert len(ids) >= 5 and model.calls[0]["structured_schema"]
    said = lambda word: json.dumps({"segments": [{"unit_id": key, "text": f"第 {n} 句和{word}有關。"}
                                                 for n, key in enumerate(ids, 1)]}, ensure_ascii=False)
    out = translate(model, text, said(" merata "), said("平均"), src="id", tgt="zh")
    assert len(model.calls) == 2 and "平均" in out and "merata" not in out


def test_wording_buttons_use_the_same_follow_up(model):
    model.answers, model.calls = ["Tolong cek 料架 di sana.", "Tolong cek rak material di sana."], []
    app._tl.__dict__.clear()
    app._tl.tone, app._tl.group_id, app._tl.eval_no_cache = "factory", "", True
    assert app._translate_variant_preserving_mentions("麻煩檢查那邊的料架", "zh", "id") == "Tolong cek rak material di sana."
