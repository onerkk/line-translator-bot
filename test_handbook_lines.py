"""What a word means at this plant reaches exactly the messages that use the word.

From v3.58 to v3.61 the whole handbook went with every message. On 2026-12-29 the owner's bill
showed that keeping it in the provider's cache was 85% of the everyday cost, so a message now gets
the lines for its own words. That is only as good as finding them: these tests are the guarantee.
"""
import json
from pathlib import Path
import re

import pytest

import app
import plant_handbook
import prompt_optimizer
import translation_brief

ROOT = Path(__file__).resolve().parent
EXAM = json.loads((ROOT / "translation_exam.json").read_text(encoding="utf-8"))["items"]
WAYS = {"zh": ("zh", "id"), "id": ("id", "zh")}


def _sent(text, src):
    """Everything the model reads about this message, without the message."""
    return "\n".join(translation_brief.compose(text, *WAYS[src], glossary=app.GLOSSARY_LOOKUP))


# -- finding the lines ------------------------------------------------------
@pytest.mark.parametrize("src", ["zh", "id"])
def test_every_line_is_found_by_its_own_words(src):
    entries = plant_handbook._entries(src)
    assert len(entries) > 120 and all(line.keys or line.patterns for line in entries)
    for line in entries:
        for key in line.keys:
            assert line in plant_handbook._found(key, src), (key, line.text)
            assert len(key.split()) <= 2, "a key is what people write, not an explanation: " + key
        if line.listed and not line.text.startswith("of a bar"):         # 被抓到 ketahuan is found by 被抓到, whatever its key.
            head = re.sub(r"\([^()]*\)", " ", line.text)
            head = re.split(r"(?=[a-z=])" if src == "zh" else r"[=,\u3400-\u9fff]", head, maxsplit=1)[0]
            for word in filter(None, (part.strip() for part in head.split("/"))):
                assert line in plant_handbook._found(word, src), (word, line.text)


def test_every_phrase_a_line_explains_finds_the_line():
    beside_it = {"昨天", "沒開", "尺寸", "不要"}               # Said next to the word, not the word itself.
    for line in plant_handbook._entries("zh"):
        for phrase in re.findall(r"([\u3400-\u9fff]{2,})(?:\([^()]*\))? (?:= )?(?=[a-z])", line.text):
            assert phrase in beside_it or phrase == "型架" or line in plant_handbook._found(phrase, "zh"), (phrase, line.text)


@pytest.mark.parametrize("typed,meaning", [
    ("誰被處長抓滑手機", "被抓到 ketahuan"), ("昨天被主管唸了一下", "被唸 ditegur"), ("晚班沒有人來接", "tidak ada operator"),
    ("小心夾到手", "titik jepit"), ("TAG前後貼反了", "tertempel terbalik"), ("被記一支小過", "dicatat pelanggarannya"),
    ("有大型 U 型架嗎", "rak berbentuk U"), ("這把再磨兩道", "gerinda sekali lagi"), ("大夜的先包", "shift malam"),
    ("急單先處理", "work order mendesak"), ("急單優先處理", "work order mendesak"), ("尚未有人接手", "tidak ada operator"),
])
def test_other_words_may_stand_in_between(typed, meaning):
    assert meaning in _sent(typed, "zh")


@pytest.mark.parametrize("typed,meaning", [
    ("工单插好", "selipkan kertas work order"), ("开三站的话中班大概20吨", "tiga / dua stasiun packing"), ("处长来了", "kepala divisi"),
    ("这批急单先处理", "work order mendesak"), ("矫直机要修", "Mesin pelurus"), ("无人接班", "tidak ada operator"), ("标签掉了", "label"),
])
def test_simplified_characters_find_the_same_lines(typed, meaning):
    assert meaning in _sent(typed, "zh")


def test_a_glossary_row_shows_the_word_as_it_was_typed():
    assert "处长 = kepala divisi" in _sent("处长来了", "zh") and "處長 = " not in _sent("处长来了", "zh")
    assert "處長 = kepala divisi" in _sent("處長來了", "zh")


def test_reading_it_in_traditional_characters_leaves_taiwanese_writing_alone():
    for text in ("台中今天下雨，注意一下", "念一下名單", "上升了", "余先生說范先生會到", "把這5把放在后里"):
        assert plant_handbook.traditional(text).replace("後", "后").replace("裡", "里").replace("餘", "余") == text


@pytest.mark.parametrize("typed,meaning", [
    ("dipotong", "potong 切斷"), ("memotongnya", "potong 切斷"), ("motong", "potong 切斷"), ("penimbangan", "timbang 秤重"),
    ("nyuci", "cuci 清洗"), ("dilepasin", "lepas 掉了"), ("gantiin", "ganti 換"), ("matiin", "mati: machine"),        # affixes
    ("kcl2", "尺寸偏小"), ("rsk", "rusak: machine"), ("bnyk", "banyak yang"), ("krg", "kurang 少"),                   # no vowels
    ("putuss", "putus 斷了"), ("matii", "mati: machine"), ("bengkko", "bengkok 彎"), ("bayak", "banyak yang"),         # slips
    ("sudah siap pak", "準備好了"), ("bagian depannya penyok", "前端"), ("sarung tangan baru", "新的"),
    ("hati2", "hati-hati 小心"), ("crane-nya", "天車"), ("tdk trlalu bulat", "不圓"), ("ada bintik2 hitam", "黑點"),
])
def test_indonesian_is_found_however_it_is_typed(typed, meaning):
    assert meaning in plant_handbook.lines(typed, "id", "zh")


@pytest.mark.parametrize("text,wrong", [
    ("terima kasih pak", "masih"), ("siapa yang ambil", "siap 好"), ("kepada semua karyawan", "kepala"), ("bulan depan", "bulat"),
    ("tolong dicatat", "cacat"), ("tanggal berapa", "tinggal"), ("pastikan dulu", "plastik"), ("batu itu berat", "baut"),
    ("mudah saja", "udah"), ("sebagian sudah", "kepala bagian"), ("selamat pagi semuanya", "早班"), ("akhir pekan", "不是 ... 嗎"),
    ("minggu depan libur", "前端"),
])
def test_a_different_word_is_not_taken_for_a_typing_error(text, wrong):
    """Of 117 words one letter apart in our own messages, 114 were simply other words."""
    assert wrong not in plant_handbook.lines(text, "id", "zh")


@pytest.mark.parametrize("text,src", [("早安", "zh"), ("生日快樂", "zh"), ("謝謝大家", "zh"), ("ok", "id"), ("Selamat pagi semuanya", "id")])
def test_an_ordinary_message_carries_nothing_extra(text, src):
    assert plant_handbook.lines(text, *WAYS[src]) == ""
    assert "<plant_words>\n" not in _sent(text, src)


@pytest.mark.parametrize("text,src,wrong", [
    ("吊帶斷了", "zh", "standar Eropa"), ("明天有查核", "zh", "untuk pemeriksaan nanti"), ("會影響績效", "zh", "bonus"),
])
def test_a_line_does_not_say_more_than_the_word(text, src, wrong):
    """歐規吊帶 is a European sling, a plain 吊帶 is not; each line is read without its neighbours."""
    assert wrong not in plant_handbook.lines(text, *WAYS[src])


def test_machines_and_stations_are_named_only_when_mentioned():
    assert plant_handbook.lines("I9停機了", "zh", "id") == "I9 = 研磨機 Mesin grinding"
    assert "E6 = 冷抽機 Mesin cold drawing" in plant_handbook.lines("E6停了", "zh", "id")
    assert "E6 = 拋光機 Mesin polishing" in plant_handbook.lines("E6拋光機王先生開的", "zh", "id")
    assert "I5 = polishes or grinds" in plant_handbook.lines("I5 mikro kecil", "id", "zh")
    assert "421 = 倒角機 Mesin chamfer" in plant_handbook.lines("421那邊的料", "zh", "id")
    assert "421" not in plant_handbook.lines("總共421支", "zh", "id") and "420" not in plant_handbook.lines("420 kg", "id", "zh")


# -- what goes with them ----------------------------------------------------
def test_an_example_comes_with_the_word_it_teaches():
    assert "S: 放了\nT: Sudah di-release." in plant_handbook.examples("那三把放了沒", "zh", "id")
    assert plant_handbook.examples("明天放晴嗎", "zh", "id").count("S: ") <= 3
    assert plant_handbook.examples("機台保養完成", "zh", "id") == ""
    assert "S: 放了\n" not in plant_handbook.examples("放了", "zh", "id")            # Not the message itself.
    assert "ID ini banyak barang kecil" in plant_handbook.examples("barangnya kcl semua", "id", "zh") or \
        "尺寸偏小" in plant_handbook.lines("barangnya kcl semua", "id", "zh")


def test_the_owners_glossary_wins_over_the_handbooks_lists():
    known = translation_brief.terms_block("處長來了", "zh", "id", app.GLOSSARY_LOOKUP)
    assert "處長 = " in known and "處長" not in plant_handbook.lines("處長來了", "zh", "id", ("處長",))
    assert _sent("處長來了", "zh").count("處長") == 1 + plant_handbook.core("zh", "id").count("處長")


def test_corrected_messages_leave_less_room_for_examples():
    case = lambda n: {"source": f"這把先放{n}", "target": "x", "score": 0.9, "case_id": str(n)}
    system, brief = translation_brief.compose("這兩把可以放了", "zh", "id", cases=[case(1), case(2)])
    shown = system[system.index("</translation_principles>"):]
    assert brief.count("\nT: ") == 2 and shown.count("\nT: ") == 1
    assert "<examples>" not in translation_brief.compose("這兩把可以放了", "zh", "id", cases=[case(1), case(2), case(3)])[0].split("</translation_principles>")[1]


# -- what it costs ----------------------------------------------------------
@pytest.mark.parametrize("src", ["zh", "id"])
def test_the_cached_part_is_the_same_for_every_message_and_small(src):
    pages = {prompt_optimizer.split_cache_prefix(translation_brief.compose(i["source"], *WAYS[src])[0])[0]
             for i in EXAM if i["src"] == src}
    assert len(pages) == 1
    # The provider caches 1,024 tokens or more (about 3.4 characters each); storing them is the
    # largest part of the everyday bill, so the core may not quietly grow back to 24,000 characters.
    assert 4_000 < len(pages.pop()) < 6_000


def test_a_message_carries_only_what_it_needs():
    for src, limit in (("zh", 900), ("id", 450)):
        extra = [len(translation_brief.compose(i["source"], *WAYS[src])[0]) - len(plant_handbook.core(*WAYS[src]))
                 for i in EXAM if i["src"] == src]
        assert sum(extra) / len(extra) < limit


def test_the_owner_can_switch_back_to_the_whole_handbook(monkeypatch):
    needed, _ = translation_brief.compose("I9停機了", "zh", "id")
    monkeypatch.setenv("TRANSLATION_HANDBOOK", "full")
    everything, _ = translation_brief.compose("I9停機了", "zh", "id")
    stable, rest = prompt_optimizer.split_cache_prefix(everything)
    assert "入: 入, 入到 N" not in needed and all(line.text in stable for line in plant_handbook._entries("zh")) and not rest
    monkeypatch.delenv("TRANSLATION_HANDBOOK")
    with plant_handbook.sending_whole():
        assert translation_brief.compose("I9停機了", "zh", "id")[0] == everything
    assert translation_brief.compose("I9停機了", "zh", "id")[0] == needed


def test_other_languages_get_the_meaning_of_the_words_too():
    system, _ = translation_brief.compose("這兩把先放", "zh", "en")
    assert "release the data" in system and "express that meaning in English" in system
    assert "<plant_words>\n" not in translation_brief.compose("good morning", "en", "zh")[0]
