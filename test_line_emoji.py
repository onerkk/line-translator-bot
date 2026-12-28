"""LINE's own emoji are pictures; the bot answered one with 「（讚）」 on 2026-12-27."""
import itertools
import re
from types import SimpleNamespace as NS

import pytest

import app
import line_emoji
from translation_extras import reader_punctuation


def message(text, *emojis, mentions=(), **more):
    return NS(type="text", id="m1", text=text, quote_token="q", quoted_message_id=None, mark_as_read_token=None,
              emojis=[NS(index=index, length=length, product_id="p", emoji_id="e") for index, length in emojis] or None,
              mention=NS(mentionees=[NS(index=index, length=length, type="user", user_id="U" + "1" * 32, is_self=False)
                                     for index, length in mentions]) if mentions else None, **more)


@pytest.mark.parametrize("text, emojis, words", [
    ("(jempol)", [(0, 8)], ""),
    ("(jempol)", [], ""),                                   # Default emoji from LINE for Android are not listed.
    ("(讚)(moon smile) ", [], ""),
    ("oke siap (love)", [(9, 6)], "oke siap"),
    ("(love) oke siap", [(0, 6)], "oke siap"),
    ("oke(love)siap", [(3, 6)], "oke siap"),
    ("好的(讚)謝謝", [(2, 3)], "好的謝謝"),
    ("selesai (ok).", [(8, 4)], "selesai."),
    ("baris 1 (ok)\nbaris 2", [(8, 4)], "baris 1\nbaris 2"),
    ("🍎(love) enak", [(2, 6)], "🍎 enak"),                  # LINE counts 🍎 as two positions.
    ("tolong ke 490 (packing)", [], "tolong ke 490 (packing)"),      # Ordinary parentheses.
    ("(1) lap lantai (2) tutup pintu", [], "(1) lap lantai (2) tutup pintu"),
    ("oke siap", [(3, 5)], "oke siap"),                     # A position that is no emoji changes nothing.
    ("oke siap (love)", [(99, 6)], "oke siap (love)"),
])
def test_only_the_words_the_author_typed_are_kept(text, emojis, words):
    typed = line_emoji.mark(message(text, *emojis))
    assert len(typed) == len(text)
    assert line_emoji.drop(typed).strip() == words


def test_a_mention_after_an_emoji_is_still_the_mention():
    event = message("(love) @Budi tolong cek", (0, 6), mentions=[(7, 5)])
    text, mentions = app.normalize_line_mentions(line_emoji.mark(event), event, "C1")
    assert (line_emoji.drop(text).strip(), mentions) == ("@Budi tolong cek", ["@Budi"])


@pytest.mark.parametrize("text, emojis, translated", [
    ("(jempol)", [], None), ("(讚)", [(0, 3)], None), ("@Budi (jempol)", [(6, 8)], None), ("@Budi (jempol)", [], None),
    ("Sudah selesai (jempol)", [(14, 8)], "Sudah selesai"),
])
def test_the_group_gets_no_card_for_a_picture(monkeypatch, text, emojis, translated):
    asked, sent = [], []
    monkeypatch.setattr(app, "_should_skip_message_event", lambda event: False)
    monkeypatch.setattr(app, "translate", lambda text, src, tgt: asked.append(text) or "已經做完了。")
    monkeypatch.setattr(app, "_send_reply_with_push_fallback", lambda **kw: sent.append(kw["message_obj"]) or (None, "reply"))
    monkeypatch.setattr(app, "_schedule_text_translation_retry", lambda *a, **k: True)
    monkeypatch.setattr(app, "_complete_durable_text_job", lambda *a, **k: None)
    monkeypatch.setattr(app, "show_loading", lambda *a, **k: None)
    monkeypatch.setattr(app, "get_display_name", lambda *a, **k: "Budi")
    mentions = [(0, 5)] if text.startswith("@") else ()
    event = NS(type="message", timestamp=1, reply_token="r", webhook_event_id="w",
               source=NS(type="group", group_id="C" + "2" * 32, room_id=None, user_id="U" + "3" * 32),
               message=message(text, *emojis, mentions=mentions))
    getattr(app.handle_message, "__wrapped__", app.handle_message)(event)
    assert asked == ([translated] if translated else []) and len(sent) == len(asked)


def test_a_reader_gets_the_punctuation_of_their_language():
    listed = "Pelanggan dengan work order mendesak besok: 宏泰、KOMEX、NOVA METAL。\n\nNanti ..."
    assert reader_punctuation(listed, "id") == (
        "Pelanggan dengan work order mendesak besok: 宏泰, KOMEX, NOVA METAL.\n\nNanti ...")
    for raw, reader in (("1、Lap lantai\n2、Tutup pintu。", "1. Lap lantai\n2. Tutup pintu."), ("ukuran 30.2、24.5、40.2", "ukuran 30.2, 24.5, 40.2"),
                        ("Mulai pukul 8：30，jangan telat！", "Mulai pukul 8:30, jangan telat!"), ("Material（besar）dulu", "Material (besar) dulu"),
                        ("@阿明（班長） siap。", "@阿明（班長） siap."), ("157～159 ton", "157～159 ton")):
        assert reader_punctuation(raw, "id", ["@阿明（班長）"]) == reader
    for raw, reader in (("做完了,我再換那個 ID.", "做完了，我再換那個 ID."), ("客戶: 宏泰", "客戶：宏泰"), ("I9 停了.", "I9 停了。"),
                        ("時間 8:30, 比例 1:2, 3,500 公斤", "時間 8:30，比例 1:2, 3,500 公斤"), ("好的 :)", "好的 :)")):
        assert reader_punctuation(raw, "zh") == reader
    assert reader_punctuation("了解、どうぞ。", "ja") == "了解、どうぞ。"


def test_marks_beside_names_keep_their_space():
    names = ["@阿明 satu", "@Budi 山", "@阿華（班長）"]
    # Sent as "@A,@B" on 2026-12-28: the sentence had been cut at the names.
    assert reader_punctuation("jam makan siang, @阿明 satu 、 @Budi 山 makan dulu", "id", names) == (
        "jam makan siang, @阿明 satu, @Budi 山 makan dulu")
    assert reader_punctuation("Punya dia（@阿華（班長））ya", "id", names) == "Punya dia (@阿華（班長）) ya"
    assert reader_punctuation("@Budi 山,明天早上來", "zh", names) == "@Budi 山，明天早上來"
    before = ("cek", "宏泰", "316LJ", "7", "(ok)", *names)
    after = ("cek", "宏泰", "I13", "(ok)", "", "\nlalu", *names)
    for left, right, mark, gap, space in itertools.product(before, after, "、，。；：！？", ("", " "), ("", " ")):
        sent = reader_punctuation(left + gap + mark + space + right, "id", names)
        assert all(name in sent for name in names if name in (left, right)), sent
        for name in names:
            sent = sent.replace(name, "N")
        assert not re.search(r"[、，。；：！？]|[,.;:!?](?=[^\s,.;:!?)])| [,.;:!?]|  ", sent), sent


def test_every_translation_leaves_with_the_readers_punctuation(monkeypatch):
    monkeypatch.setattr(app, "_translate_unsanitized", lambda text, src, tgt: "Pelanggan: 宏泰、KOMEX。")
    assert app.translate("客戶：宏泰、KOMEX。", "zh", "id") == "Pelanggan: 宏泰, KOMEX."
    monkeypatch.setattr(app, "_translate_unsanitized", lambda text, src, tgt: "@Budi 、 @Santo makan dulu。")
    assert app.translate("@Budi 、 @Santo 先吃飯。", "zh", "id") == "@Budi, @Santo makan dulu."


def test_a_sentence_after_a_mention_starts_with_a_capital(monkeypatch):
    monkeypatch.setattr(app._tl, "line_mentions", ["@All", "@Budi 阿布"], raising=False)
    glossary = {"處長": {"idn": "kepala divisi"}, "捆": {"idn": "bundel"}}
    monkeypatch.setattr(app, "GLOSSARY_LOOKUP", glossary)
    for sent, shown in (
            ("@All kepala divisi hari ini datang.", "@All Kepala divisi hari ini datang."),      # As sent on 2026-12-28.
            ("@All, @Budi 阿布 Kepala Divisi datang.", "@All, @Budi 阿布 Kepala divisi datang."),
            ("Baik.\n1. kepala divisi datang\n- bundel ini dulu", "Baik.\n1. Kepala divisi datang\n- Bundel ini dulu"),
            ("Tolong @Budi 阿布 beri tahu Kepala Divisi.", "Tolong @Budi 阿布 beri tahu kepala divisi."),
            ("3 Bundel belum dikemas.", "3 bundel belum dikemas."),
            ("@All 3 Bundel belum dikemas.", "@All 3 bundel belum dikemas.")):
        assert app._normalize_glossary_case("@All @Budi 阿布 處長 捆", sent) == shown


def test_a_colleague_is_shown_with_the_half_of_his_name_the_reader_knows(monkeypatch):
    """Owner, 2026-12-28: a Chinese half typed alone becomes the whole LINE name, "Budi 阿布"."""
    group = "C" + "4" * 32
    members = {"U1": "Budi 阿布", "U2": "阿義 Yanto🐯", "U3": "小陳（班長）", "U4": "大明 Rudi", "U5": "阿寶 A1", "U6": "志成 Kevin", "U7": "志成 Tono",
               "U8": "Cahyo  阿吉"}
    monkeypatch.setitem(app.group_user_names, group, members)
    monkeypatch.setattr(app, "CUSTOMER_NAMES", ["大明"])
    monkeypatch.setattr(app._tl, "group_id", group, raising=False)
    for answer, shown in (
            ("@Agus 阿布 kurang enak badan.", "@Agus Budi 阿布 kurang enak badan."),
            ("阿義 dan 小陳 cuti.", "阿義 Yanto dan 小陳 cuti."),
            ("@Budi 阿布 tolong cek.", "@Budi 阿布 tolong cek."),       # Already the whole name.
            ("Budi 阿布 dan 阿義Yanto cuti.", "Budi 阿布 dan 阿義 Yanto cuti."),
            ("Barang 大明 sudah siap.", "Barang 大明 sudah siap."),     # A customer of the same name.
            ("志成 dan 阿寶 cuti.", "志成 dan 阿寶 cuti."),             # Two people; no Latin half.
            ("阿義明 cuti.", "阿義明 cuti.")):                          # Somebody else.
        monkeypatch.setattr(app, "_translate_unsanitized", lambda text, src, tgt: answer)
        assert app.translate("今天有人請假", "zh", "id") == shown
    # A mention is sent letter for letter, or LINE no longer tags the person.
    monkeypatch.setattr(app._tl, "line_mentions", ["@Cahyo  阿吉"], raising=False)
    monkeypatch.setattr(app, "_translate_unsanitized", lambda text, src, tgt: "@Cahyo  阿吉 tolong bantu 阿吉.")
    assert app.translate("@Cahyo  阿吉 幫忙一下", "zh", "id") == "@Cahyo  阿吉 tolong bantu Cahyo 阿吉."
    monkeypatch.setattr(app._tl, "line_mentions", [], raising=False)
    monkeypatch.setattr(app, "_translate_unsanitized", lambda text, src, tgt: "阿布今天請假。")
    assert app.translate("Budi hari ini cuti", "id", "zh") == "阿布今天請假。"
    monkeypatch.setattr(app._tl, "group_id", "C" + "5" * 32, raising=False)
    monkeypatch.setattr(app, "_translate_unsanitized", lambda text, src, tgt: "阿布 cuti.")
    assert app.translate("阿布請假", "zh", "id") == "阿布 cuti."            # Not a member of this group.
