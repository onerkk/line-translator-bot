"""Synthetic contrasts for recording, release and physical arrival in factory chat."""
import pytest

import conversation_context as conversation
import factory_record_followup as followup
import factory_message_semantics as messages
import factory_translation_guard as guard
import translation_quality_gate as gate


@pytest.fixture(autouse=True)
def factory_mode(monkeypatch):
    monkeypatch.setenv("FACTORY_TRANSLATION_MODE", "always")


@pytest.mark.parametrize("source,expected", [
    ("資料已經在422", "Di sistem, datanya sudah ada di stasiun 422."),
    ("資料目前在 453 站", "Di sistem, datanya sudah ada di stasiun 453."),
    ("資料在490包裝站", "Di sistem, datanya sudah ada di stasiun 490."),
    ("系統資料還沒有到480", "Di sistem, datanya belum tersedia di stasiun 480."),
    ("資料已在422，料還沒到", "Di sistem, datanya sudah ada di stasiun 422, tetapi materialnya belum tiba."),
    ("資料還沒到422，料已經到了", "Di sistem, datanya belum tersedia di stasiun 422, tetapi materialnya sudah tiba."),
    ("資料已經在 ４２２ 站，材料還沒有到",
     "Di sistem, datanya sudah ada di stasiun ４２２, tetapi materialnya belum tiba."),
    ("資料還沒到453，實料也還沒到", "Di sistem, datanya belum tersedia di stasiun 453, dan materialnya belum tiba."),
    ("幫忙催一下", "Tolong minta agar datanya segera di-release ke stasiun 490 (packing)."),
    ("麻煩你再幫忙催一下，謝謝", "Tolong minta lagi agar datanya segera di-release ke stasiun 490 (packing). Terima kasih."),
    ("請幫我催資料放行到480站", "Tolong minta agar datanya segera di-release ke stasiun 480."),
    ("資料還沒放行到490包裝站，幫忙催一下",
     "Datanya belum di-release ke stasiun 490 (packing). Tolong minta agar segera di-release."),
    ("資料還沒到422，幫忙催一下",
     "Datanya belum tersedia di stasiun 422. Tolong minta agar segera di-release ke sana."),
])
def test_complete_turns_survive_both_validators(source, expected):
    assert messages.translate_source_directly(source, "zh", "id") == expected
    assert gate.canonicalize_source_terms(source, expected, "zh", "id") == expected
    assert not gate.validate_translation(source, expected, "zh", "id").hard_issues
    assert guard.validate_translation(source, expected, "zh", "id").ok


@pytest.mark.parametrize("source", [
    "先不要催", "催款", "幫忙催一下司機", "幫忙催料", "請催一下出貨", "催一下", "幫忙催一下嗎？",
    "幫忙催一下到490公斤", "催資料到987", "幫忙催資料到422包裝站", "資料到了嗎？", "資料到422",
    "資料已經在422件", "資料已經在422包裝站", "資料已在422，料還沒到，提醒班長", "資料還沒到422，幫忙催到490",
    "資料已經在422，料還沒到453", "資料已經在422，幫忙催一下", "資料已經放行到422，幫忙催一下",
])
def test_ambiguous_or_unconsumed_text_is_left_to_contextual_translation(source):
    assert followup.parse(source, source) is None


@pytest.mark.parametrize("prior", [
    "請幫忙催款", "還有一捆料沒搬過來", "生產線設備異常請聯絡廠商", "同一張工單的料要先送貨",
    "資料還沒到422", "資料送到480", "先放行資料至 453 站", "資料已經放行到490", "資料已經在490站",
    "Datanya belum di-release ke 480", "Data sudah di-release ke stasiun 490", "Tolong antar barang.",
])
def test_conflicting_topic_or_destination_prevents_inserting_a_station(prior):
    source = "幫忙催一下"
    snapshot = conversation.empty("test", source)
    snapshot.update(selection="quoted_original", entries=[{"text": prior}])
    with conversation.scope(snapshot):
        assert followup.parse(source, source) is None
        assert not gate.canonicalize_source_terms(source, "Tolong dibantu.", "zh", "id").count("490")
    assert followup.parse(source, source).code == "490"


def test_non_factory_profile_and_confirmed_context(monkeypatch):
    source = "幫忙催一下"
    monkeypatch.setenv("FACTORY_TRANSLATION_MODE", "auto")
    assert followup.parse(source, source) is None
    snapshot = conversation.empty("test", source)
    snapshot.update(selection="quoted_original", entries=[{"text": "資料未放行至490包裝站"}])
    with conversation.scope(snapshot):
        assert followup.parse(source, source).code == "490"
        monkeypatch.setenv("FACTORY_TRANSLATION_MODE", "off")
        assert followup.parse(source, source) is None


@pytest.mark.parametrize("source,wrong", [
    ("資料已經在422", "Materialnya sudah ada di stasiun 422."),
    ("資料還沒到422", "Datanya sudah tersedia di stasiun 422."),
    ("資料尚未在422", "Datanya ada di stasiun 422."),
    ("資料已經在422", "Datanya akan tiba di stasiun 422."),
    ("資料已經在422", "Datanya sudah ada di stasiun 422, dan materialnya juga sudah tiba."),
    ("資料已在422，料還沒到", "Datanya belum tersedia di stasiun 422, tetapi materialnya sudah tiba."),
    ("資料還沒到422，料已經到了", "Datanya sudah ada di stasiun 422, tetapi materialnya belum tiba."),
    ("資料還沒到422，料已經到了", "Datanya belum tersedia di stasiun 422."),
    ("資料已在422，料還沒到", "Datanya sudah tersedia, tapi materialnya belum tiba di stasiun 422."),
    ("資料已在422，料還沒到", "Datanya sudah ada di stasiun 422, tapi materialnya belum dikemas."),
    ("幫忙催一下", "Tolong bantu ingatkan secepatnya."),
    ("幫忙催一下", "Tolong jangan minta datanya di-release ke stasiun 490."),
    ("幫忙催一下", "Tolong ingatkan, datanya sudah di-release ke stasiun 490."),
    ("幫忙催一下", "Tolong minta agar datanya segera di-release dari stasiun 490."),
    ("幫忙催一下", "Tolong minta data di-release ke 480 untuk 490."),
    ("資料未放行到490包裝站，幫忙催一下", "Tolong minta data di-release ke stasiun 490."),
    ("再幫忙催一下", "Tolong minta data di-release ke stasiun 490."),
])
def test_old_errors_cannot_reenter_memory_and_are_repaired(source, wrong):
    assert followup.issues(followup.parse(source, source), wrong)
    assert not gate.validate_translation(source, wrong, "zh", "id").ok
    fixed = gate.canonicalize_source_terms(source, wrong, "zh", "id")
    assert fixed != wrong and gate.validate_translation(source, fixed, "zh", "id").ok


@pytest.mark.parametrize("source,target", [
    ("資料已經在422", "Data material sudah ada di stasiun 422."),
    ("資料已經在422", "Datanya sudah ada di 422."),
    ("資料還沒到422，料已經到了", "Materialnya sudah tiba, tetapi data sistem belum tersedia di stasiun 422."),
    ("幫忙催一下", "Mohon minta agar data segera dirilis ke stasiun packing 490."),
])
def test_equivalent_indonesian_is_kept(source, target):
    assert not followup.issues(followup.parse(source, source), target)
    assert gate.canonicalize_source_terms(source, target, "zh", "id") == target
