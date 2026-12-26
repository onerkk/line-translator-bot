"""Every card the bot can send, checked for the limits that make LINE refuse it.

A refused card is a message nobody receives, so each builder is exercised with
its longest realistic content, without artwork, and through the official SDK.
"""
import json
import re
from pathlib import Path

import pytest
from linebot.v3.messaging import FlexMessage

import app
import line_card_design as ui
import line_chat_cards as chat
import line_command_catalog as catalog
import line_message_ui as notices

STATIC = Path(__file__).resolve().parent / "static"
ASSETS = "https://line-translator-bot-long-service-name.onrender.com/static/"
NAMES = {code: name for code, name in app.LANG_NAMES_ZH.items() if code in app.VALID_TARGETS}
TOKEN = "k7Qm2xZ9abCd"
BUTTONS = [("了解/Paham", "factory_ack"), ("查看回覆/Status", "factory_receipts"), ("停止提醒/Stop", "factory_stop")]


def record(**changes):
    return {"token": TOKEN, "src": "zh", "original": "I9 換料前先量第一支尺寸，合格才能開始做。",
            "translated": "[id] Sebelum ganti material di I9, ukur dulu batang pertama.", "sender_name": "陳班長",
            "sender_id": "U0", "recipient_scope": "mentioned", "recipient_ids": ["U0", "U1", "U2"], **changes}


def view(done, waiting, *notes):
    return {"understood": done, "pending": waiting, "selected": True, "sender": "陳班長", "notes": list(notes)}


def samples(assets):
    long_zh, long_id = "料" * 1800, "Tolong dorong material ke gudang. " * 52
    people = ["Muhammad Abdul Rahman " + str(n) for n in range(60)]
    foot = notices.notice_footer(TOKEN, BUTTONS)
    yield "translation", chat.translation_bubble("收到", [("id", "Baik")], "zh", sender="陳班長")
    yield "translation long", chat.translation_bubble(long_zh, [("id", long_id)], "zh", quoted=long_zh, sender="名" * 90)
    yield "translation languages", chat.translation_bubble("明天 07:50 集合", [(c, "I9 07:50 3 bundel") for c in app.VALID_TARGETS[:5]], "zh")
    yield "translation pages", chat.translation_carousel("明天盤點", [(c, "Besok stock opname") for c in app.VALID_TARGETS[:5]], "zh")
    yield "photo", chat.image_question("9" * 24, assets)
    yield "languages", chat.language_panel(["id", "vi"], app.VALID_TARGETS, NAMES, banner="已加入越南文 / Ditambahkan", assets=assets)
    yield "welcome", chat.welcome(NAMES, assets=assets)
    yield "group status", chat.group_status([("圖片", "Gambar", "先詢問 / Tanya", "ask"), ("語音", "Pesan suara", "關閉 / Nonaktif", "off")],
                                            app.VALID_TARGETS, NAMES, assets=assets)
    yield "form", chat.form_invitation("每日點檢" * 80, "Pemeriksaan harian " * 30, 24, "https://liff.line.me/1-a?id=x", assets=assets)
    yield "picture", chat.context_picture("提醒", "Tolong cek " * 30, "https://bot.example.com/a.jpg")
    yield "notice", notices.notice_card(TOKEN, "", record(), foot, assets=assets)
    yield "notice long", notices.notice_card(TOKEN, "", record(original="字" * 1500, translated="[id] " + "kata " * 650), foot, assets=assets)
    yield "notice again", notices.notice_card(TOKEN, "", record(), foot, view(people[:30], people[30:], ("info", "名單完整性尚未確認")), assets=assets)
    yield "status", notices.receipt_message(view(people, people, ("ok", "0"), ("stop", "停"), ("warn", "!")), record(), assets=assets)["contents"]
    yield "complete", notices.completion_message(record(), 43, 1798280000, assets=assets)["contents"]
    yield "stopped", notices.stopped_message(record(), 1798280000)["contents"]
    for lang in ("zh", "id"):
        for admin in (False, True):
            for topic in ("", "cmd:ack", "cmd:status", *catalog.CATEGORIES):
                yield "help " + lang + str(admin) + topic, catalog.build_help(lang, admin, topic, assets)[1]


def walk(node):
    if isinstance(node, dict):
        yield node
        for child in node.values():
            yield from walk(child)
    elif isinstance(node, list):
        for child in node:
            yield from walk(child)


@pytest.mark.parametrize("assets", ["", ASSETS])
def test_every_card_is_accepted_by_the_sdk_and_inside_line_limits(assets):
    for name, contents in samples(assets):
        assert contents is not None, name
        message = ui.message(name, contents)
        assert FlexMessage.from_dict(message).to_dict() == message, name   # Nothing the SDK would drop.
        assert ui.fits(contents), (name, ui.weight(contents))
        for page in contents.get("contents", [contents]) if contents["type"] == "carousel" else [contents]:
            assert ui.weight(page) <= ui.BUBBLE_BYTES, name
        for node in walk(contents):
            if node.get("type") == "text":
                shown = ui.words(node)
                assert 0 < len(shown.encode("utf-16-le")) // 2 <= 2000, name
            if node.get("type") == "span":
                assert node["text"], name
            if "action" in node and "label" in node["action"]:
                assert 0 < len(node["action"]["label"].encode("utf-16-le")) // 2 <= 20, name
                assert len(node["action"].get("data", "")) <= 300, name
            if node.get("type") == "image":
                assert node["url"].startswith("https://"), name


def test_a_card_too_long_for_line_falls_back_to_complete_plain_text():
    assert chat.translation_bubble("料" * 5000, [("id", "kata " * 3000)], "zh") is None
    assert app.build_translation_flex_v2("料" * 5000, "kata " * 3000, "zh", "id", group_id="C1") is None


def test_long_words_are_split_and_never_lost():
    text = "\n".join("第" + str(n) + "項：先量尺寸，再開始生產。" for n in range(400))
    parts = ui.pieces(text)
    assert len(parts) > 1 and all(len(part) <= ui.TEXT_UNITS for part in parts)
    assert "".join(parts).replace("\n", "") == text.replace("\n", "")


def test_all_artwork_is_bundled_and_light_enough_for_a_phone():
    files = set(ui.ART.values()) | {"card-icon-" + key + "-v1.png" for key in catalog.CATEGORIES}
    files |= {"reminder-calendar-v1.png", "reminder-group-v1.png"}
    for name in files:
        path = STATIC / name
        assert path.is_file(), name
        assert path.stat().st_size < 90_000, name
    used = {node["url"].rsplit("/", 1)[1] for _, card in samples(ASSETS) for node in walk(card)
            if node.get("type") == "image" and node["url"].startswith(ASSETS)}
    assert used <= files


def test_buttons_are_large_enough_and_bilingual_labels_are_never_cut():
    foot = notices.notice_footer(TOKEN, BUTTONS)
    actions = [node for node in walk(foot) if node.get("type") == "box" and "action" in node]
    assert [node["action"]["data"].split("&")[0] for node in actions] == [
        "action=factory_ack", "action=factory_receipts", "action=factory_stop"]
    assert all(int(node["height"][:-2]) >= 44 for node in actions)
    assert ui.words(actions[1]) == "查看回覆\nStatus" and ui.words(actions[2]) == "停止提醒\nStop"


def test_translation_card_puts_the_translation_first_and_marks_the_figures():
    card = chat.translation_bubble("I9 少 3 把，明天 07:50 前補秤", [("id", "I9 kurang 3 bundel, timbang sebelum pukul 07.50")], "zh")
    assert ui.words(card["body"]).endswith("I9 kurang 3 bundel, timbang sebelum pukul 07.50")
    assert "少 3 把" in ui.words(card["footer"]) and "少 3 把" not in ui.words(card["body"])
    marked = [span["text"] for node in walk(card["body"]) for span in node.get("contents", [])
              if span.get("type") == "span" and span.get("weight") == "bold"]
    assert marked == ["I9", "3 bundel", "07.50"]
    plain = chat.translation_bubble("I9 少 3 把", [("id", "I9 kurang 3 bundel")], "zh", options={"span": False})
    assert not any(node.get("type") == "span" for node in walk(plain))


def test_group_card_choices_change_the_card_they_describe(monkeypatch):
    monkeypatch.setattr(app, "group_flex_v2", {"C1": {"header": False, "quote": False, "carousel": True, "hero": True}})
    options = app.get_flex_v2_all("C1")
    assert options["header"] is False and options["span"] is True and "hero" not in options
    card = app.build_translation_flex_v2("收到", "Baik", "zh", "id", quoted_text="料好了嗎", group_id="C1").to_dict()["contents"]
    assert "header" not in card and "↩ 料好了嗎" in ui.words(card)
    pages = app.build_multilang_flex_v2("收到", [("id", "Baik"), ("vi", "Vâng"), ("en", "OK")], "zh", group_id="C1")
    assert pages.to_dict()["contents"]["type"] == "carousel"


def test_notice_keeps_every_language_under_its_own_name():
    card = notices.notice_card(TOKEN, "", record(translated="[id] Ukur dulu.\n[vi] Đo trước."), notices.notice_footer(TOKEN, BUTTONS))
    shown = ui.words(card["body"])
    assert shown.index("繁體中文") < shown.index("BAHASA INDONESIA") < shown.index("Ukur dulu.") < shown.index("TIẾNG VIỆT") < shown.index("Đo trước.")
    assert "[id]" not in shown and "追蹤：指定 2 人" in ui.words(card["footer"])
    typed_in_indonesian = notices.notice_sections({"original": "Tolong cek mesin.", "translated": "請檢查機台。"})
    assert typed_in_indonesian == [("id", "Tolong cek mesin."), ("zh", "請檢查機台。")]


def test_a_long_roster_keeps_its_count():
    shown = ui.words(notices.receipt_message(view(["A"], ["同事" + str(n) for n in range(40)]), record())["contents"])
    assert "1 / 41" in shown and "另有 16 人 / 16 orang lagi" in shown and "· 40" in shown


def test_language_panel_shows_the_chosen_languages_and_posts_the_toggle():
    card = chat.language_panel(["id"], app.VALID_TARGETS, NAMES)
    tiles = [node for node in walk(card["body"]) if "action" in node]
    assert [node["action"]["data"] for node in tiles] == ["action=langtoggle&v=" + code for code in app.VALID_TARGETS]
    assert [("✓" in ui.words(node)) for node in tiles] == [code == "id" for code in app.VALID_TARGETS]
    assert tiles[0]["action"]["label"].startswith("移除") and tiles[1]["action"]["label"].startswith("加入")


def test_status_command_answers_with_the_groups_real_switches(monkeypatch):
    monkeypatch.setattr(app, "group_settings", {"C1": False})
    monkeypatch.setattr(app, "group_audio_settings", {"C1": True})
    monkeypatch.setattr(app, "get_group_image_mode", lambda group: "ask")
    monkeypatch.setattr(app, "get_group_target_langs", lambda group: ["id"])
    shown = ui.words(app.build_group_status_message("C1").to_dict()["contents"]).split("\n")
    state = {name: shown[shown.index(name) + 2] for name in ("翻譯總開關", "圖片", "語音", "工單資訊查詢")}
    assert state == {"翻譯總開關": "關閉 / Nonaktif", "圖片": "先詢問 / Tanya", "語音": "開啟 / Aktif", "工單資訊查詢": "關閉 / Nonaktif"}
    monkeypatch.setattr(app, "get_group_image_mode", lambda group: 1 / 0)
    assert app.build_group_status_message("C1") is None   # The caller then sends the text version.


def test_picture_question_never_leaves_words_in_the_group():
    card = chat.image_question("123")
    actions = [node["action"] for node in walk(card) if "action" in node]
    assert len(actions) == 1 and actions[0]["data"] == "img_translate=123" and "displayText" not in actions[0]


def test_artwork_address_accepts_only_a_plain_https_origin(monkeypatch):
    for name in ("RENDER_EXTERNAL_URL", "PUBLIC_URL"):
        monkeypatch.delenv(name, raising=False)
    assert ui.asset_base() == ""
    for bad in ("http://bot.example.com", "https://bot.example.com/x", "https://user@bot.example.com", "https://localhost"):
        monkeypatch.setenv("PUBLIC_URL", bad)
        assert ui.asset_base() == "", bad
    monkeypatch.setenv("PUBLIC_URL", "https://bot.example.com/")
    assert ui.asset_base() == "https://bot.example.com/static/"


def test_time_pattern_matches_the_editor_preview():
    """The admin preview repeats this rule in JavaScript; both must agree."""
    script = (STATIC / "admin_reminders.js").read_text(encoding="utf-8")
    assert "早上|上午|下午|晚上" in script and "pukul|jam" in script
    found = lambda text: [match.group() for match in ui.CLOCK.finditer(text)]
    assert found("早上0750 集合，07:50 開始") == ["0750", "07:50"]
    assert found("Kumpul pukul 07.50, diameter 07.50") == ["07.50"]
    assert found("工單 0750，尺寸 17:957") == []


def test_colours_come_from_the_shared_scheme():
    """A card that invents its own colour breaks the family again."""
    allowed = {value for name, value in vars(ui).items() if isinstance(value, str) and re.fullmatch(r"#[0-9A-Fa-f]{6}", value)}
    allowed |= {shade for _, accent, tint in ui.LANGUAGES.values() for shade in (accent, tint)}
    used = {}
    for name, card in samples(ASSETS):
        for node in walk(card):
            for key in ("color", "backgroundColor"):
                if isinstance(node.get(key), str):
                    used.setdefault(node[key][:7], name)
    extra = {shade: name for shade, name in used.items() if shade not in allowed}
    assert set(extra) <= {"#49468D", "#334265", "#465471", "#DFE3F1", "#A9B2D0", "#8D97B8", "#E9ECF5", "#FFFFFF"}, extra
