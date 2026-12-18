"""Run shop-floor turns through admission, rendering, and a fake LINE transport."""
from types import SimpleNamespace

import pytest

import ai_provider
import app
import conversation_context as context
import factory_chat_wording as wording
import factory_message_semantics as semantics
import factory_translation_guard as guard
import translation_quality_gate as gate
import translation_request_cache
from test_translation_instruction_cost_quality import offline_transport, response
from test_translation_notice_availability import clean_translation_context, delivered_text, event, runtime

SHORT = "tidak ada tempat menaruh penyimpanan yang ukuran besar"
RACK = "Maaf, tadi " + SHORT + ", jadi saya taruh di situ🙏"
RACK_ZH = "抱歉，剛才沒有大型 U 型架可以放大捆的料，所以我就放在那裡了。🙏"
RELEASE = "Tolong minta agar datanya segera di-release ke stasiun 490 (packing)."
HERE = "Di sistem, datanya sudah ada di stasiun 422."


@pytest.mark.parametrize("source,expected", [
    (RACK, RACK_ZH),
    ("@Ana Sari " + RACK, "@Ana Sari " + RACK_ZH),
    ("@小陳 " + RACK, "@小陳 " + RACK_ZH),
    ("Tadi " + SHORT + " makanya kami letakkan di sini!",
     "剛才沒有大型 U 型架可以放大捆的料，所以我們就放在這裡了！"),
    ("Tidak ada rak U besar untuk bundel besar", "沒有大型 U 型架可以放大捆的料。"),
    ("Tidak ada rak berbentuk U ukuran besar untuk menaruh bundel besar.",
     "沒有大型 U 型架可以放大捆的料。"),
])
def test_large_bundle_and_large_rack_are_independent_facts(source, expected):
    assert semantics.translate_source_directly(source, "id", "zh") == expected
    assert "大型 U 型架" in " ".join(wording.hints(source, "id", "zh"))
    assert app._delivery_validation_issues(source, expected, "id", "zh") == []
    assert app._final_delivery_guard(source, expected, "id", "zh") == expected
    assert app._tm_bypass_integrity_ok(source, expected, "id", "zh")[0]


@pytest.mark.parametrize("source", [
    "Tidak ada tempat menaruh material ukuran besar", "Penyimpanan yang ukuran besar sudah penuh.",
    "Tidak ada tempat menaruh penyimpanan yang ukuran besar untuk file.", "Bukan karena " + SHORT,
    "Tidak ada rak U kecil untuk bundel besar", "Kalau " + SHORT + ", pakai rak lain.",
    SHORT + " tapi sudah ada rak baru.", "Ada tempat menaruh penyimpanan yang ukuran besar.",
    "Penyimpanan data tidak cukup.", "Tidak ada tempat untuk batang berdiameter besar.",
])
def test_size_or_storage_alone_does_not_invent_a_rack(source):
    assert not wording.direct(source, "id", "zh")
    assert not wording.hints(source, "id", "zh")
    assert wording.repair(source, "內容", "id", "zh") == "內容"


def test_only_the_rack_letter_is_licensed():
    assert not gate.validate_translation("Tidak ada tempat.", "沒有大型 U 型架。", "id", "zh").ok
    assert not gate.validate_translation(RACK, RACK_ZH + "要U檢查", "id", "zh").ok
    assert not gate.validate_translation(RACK, RACK_ZH + "要BOLEH檢查", "id", "zh").ok
    assert wording.direct("大捆的料沒有大型U型架放置", "zh", "id") == (
        "Tidak ada rak berbentuk U ukuran besar untuk menaruh bundel besar.")
    assert not wording.direct("大尺寸的料沒有地方放", "zh", "id")


@pytest.mark.parametrize("source,bad,expected,src,tgt", [
    (RACK, "抱歉，剛才沒有地方放尺寸大的儲存料件，所以我就放在那裡了🙏", RACK_ZH, "id", "zh"),
    (RACK, RACK_ZH.replace("沒有大型", "有大型"), RACK_ZH, "id", "zh"),
    (RACK, RACK_ZH.replace("大捆的料", "大尺寸的料"), RACK_ZH, "id", "zh"),
    ("資料已經在422", "Barangnya sudah di stasiun 422.", HERE, "zh", "id"),
    ("幫忙催一下", "Tolong bantu ingatkan secepatnya.", RELEASE, "zh", "id"),
    ("有覺得哪裡有問題嗎？", "merasa ada bagian mana yang bermasalah?",
     "Menurutmu, ada bagian yang bermasalah?", "zh", "id"),
])
def test_old_translation_cannot_be_relearned(runtime, source, bad, expected, src, tgt):
    assert not guard.validate_translation(source, bad, src, tgt).ok
    assert not gate.validate_translation(source, bad, src, tgt).ok
    assert not app._tm_bypass_integrity_ok(source, bad, src, tgt)[0]
    app.cache_set(source, src, tgt, bad)
    assert app.cache_get(source, src, tgt) is None
    assert app._final_delivery_guard(source, bad, src, tgt) == expected
    assert app._delivery_validation_issues(source, expected, src, tgt) == []
    safe = gate.ensure_delivery_safe_translation(source, bad, src, tgt, model="offline")
    assert safe["text"] == expected and safe["cacheable"]


def test_known_mixed_alias_is_owned_but_other_words_remain_translatable(monkeypatch):
    monkeypatch.setattr(app, "CUSTOMER_NAMES", ["小柯"])
    for prefix in ("@Ana Sari 小柯 ", "__MENTION_0__ 小柯 "):
        source = prefix + "資料已經在422"
        assert semantics.translate_source_directly(source, "zh", "id") == prefix + HERE
        assert not app._tm_bypass_integrity_ok(source, prefix + "Barang sudah di 422.", "zh", "id")[0]
        assert wording.direct(prefix + "有覺得哪裡有問題嗎？", "zh", "id") == (
            prefix + "Menurutmu, ada bagian yang bermasalah?")
    for lead in ("不是", "明天", "如果", "還沒"):
        assert not wording.direct("@Ana Sari " + lead + " 資料已經在422", "zh", "id")


@pytest.mark.parametrize("source,fragment", [
    ("幫忙催一下", RELEASE),
    ("資料未放行到490包裝站，幫忙催一下", "Datanya belum di-release ke stasiun 490 (packing)."),
    ("資料已經在422", HERE),
    ("資料在422，料還沒到", "datanya sudah ada di stasiun 422, tetapi materialnya belum tiba"),
    ("資料還沒到422，料已經到了", "datanya belum tersedia di stasiun 422, tetapi materialnya sudah tiba"),
    ("有覺得哪裡有問題嗎？", "Menurutmu, ada bagian yang bermasalah?"),
    (RACK, RACK_ZH),
])
def test_complete_turn_can_reach_line_without_paid_translation(runtime, source, fragment):
    runtime.provider_down = True
    app.handle_message(event(source))
    assert len(runtime.sends) == 1 and not runtime.generations
    assert fragment in delivered_text(runtime)
    src, tgt = ("id", "zh") if source == RACK else ("zh", "id")
    target = semantics.translate_source_directly(source, src, tgt)
    assert app._delivery_validation_issues(source, target, src, tgt) == []


def test_native_mention_is_kept_with_system_record(runtime):
    name = "@Ana Sari 小柯"
    turn = event(name + " 資料已經在422")
    turn.message.mention = SimpleNamespace(mentionees=[SimpleNamespace(
        index=0, length=len(name.encode("utf-16-le")) // 2, type="user", user_id="recipient")])
    runtime.provider_down = True
    app.handle_message(turn)
    assert len(runtime.sends) == 1 and not runtime.generations
    assert name + " " + HERE in delivered_text(runtime)
    assert "__MENTION_" not in delivered_text(runtime)
    app.handle_message(turn)
    assert len(runtime.sends) == 1 and not runtime.generations


def _snapshot(reply, previous, author="same"):
    snap = context.empty("test", reply)
    snap.update(author="same", selection="recent_originals",
                entries=[{"author": author, "text": previous, "recipients": []}])
    return context.scope(snap)


def test_physical_reply_requires_an_original_from_the_same_conversation():
    reply = "Akan segera saya tata ulang"
    for prior, author in [(RACK, "someone"), ("Tadi saya taruh jadwal di situ", "same")]:
        with _snapshot(reply, prior, author):
            assert not wording.direct(reply, "id", "zh")
    with _snapshot(reply, RACK):
        assert semantics.translate_source_directly(reply, "id", "zh") == "我馬上重新擺好。"
        assert app._final_delivery_guard(reply, "我會盡快重新整理。", "id", "zh") == "我馬上重新擺好。"
        assert not wording.direct(reply + " jadwal", "id", "zh")
    assert not wording.direct(reply, "id", "zh")


def test_validation_cache_cannot_borrow_the_packing_context():
    source, candidate = "幫忙催一下", "Tolong bantu ingatkan."
    with translation_request_cache.scope():
        with _snapshot(source, "資料未放行到490包裝站"):
            assert not gate.validate_translation(source, candidate, "zh", "id").ok
        with _snapshot(source, "司機還沒來"):
            assert gate.validate_translation(source, candidate, "zh", "id").ok
            assert not wording.direct(source, "zh", "id")


def test_clothing_notice_keeps_options_and_conditional_timing(offline_transport, monkeypatch):
    source = "工作服修改如下\n100%純棉\n上衣改薄加透氣\n加魔鬼氈\n可選背心\n若沒問題下一季辦理"
    old = ("Perubahan seragam kerja\n100% katun murni\nBaju dibuat lebih tipis dan lebih sejuk\n"
           "Tambahkan perekat velcro\nBoleh memilih rompi\nJika tidak ada masalah, dilaksanakan kuartal depan.")
    fixed = old.replace("lebih sejuk", "lebih mudah dilalui udara").replace("Tambahkan", "Penambahan")
    calls = []
    monkeypatch.setattr(ai_provider, "_dispatch_provider", lambda *a, **k: calls.append(k) or response(old))
    assert app.translate_openai(source, "zh", "id") == fixed
    assert len(calls) == 1
    prompt = str(calls[0]["messages"])
    assert "sirkulasi udara" in prompt and "penambahan perekat velcro" in prompt
    assert app._final_delivery_guard(source, old, "zh", "id") == fixed
    assert wording.repair(source, fixed, "zh", "id") == fixed
    assert wording.repair("工作服要薄涼\n請加魔鬼氈", old, "zh", "id") == old
    assert not wording.hints("我不覺得哪裡有問題", "zh", "id")


@pytest.mark.parametrize("source,target", [
    ("好", "Baik."),
    ("靠右邊最上面", "Paling atas di sebelah kanan"),
    ("@All 有品質異常就跟班長反應並詢問怎麼處理。", "@All Jika ada masalah kualitas, laporkan kepada kepala regu dan tanyakan cara menanganinya."),
    ("向480提報", "Laporkan kepada petugas stasiun 480."),
])
def test_existing_correct_turns_are_not_rewritten(source, target):
    assert not app._delivery_validation_issues(source, target, "zh", "id")
    assert app._final_delivery_guard(source, target, "zh", "id") == target
