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
