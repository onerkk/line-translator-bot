"""Synthetic contrasts for incoming material, polishing adjustments and maintenance."""
from types import SimpleNamespace

import pytest

import active_learning as learning
import app
import factory_chat_wording as wording
import factory_material_relations as materials
import factory_message_semantics as messages
import factory_polishing_settings as settings
import factory_translation_guard as guard
import translation_quality_gate as gate
from test_translation_notice_availability import clean_translation_context, delivered_text, event, runtime

MARK = "Barang i15 bergaris dari belakang"
MARK_ZH = "I15 的料從前製程送來時就已經有線痕。"
SETUP = "用兩顆紅色#240拋光輪，降生產，下壓力9～10"
SETUP_ID = ("Gunakan dua roda polishing merah #240. Perlambat laju batang saat melewati mesin. "
            "Atur tekanan ke bawah pada 9～10.")
CRANE = "圓棒這排天車先不要開，要斷電維修"
CRANE_ID = ("Untuk sementara, jangan operasikan crane di jalur batang bulat ini. "
            "Aliran listriknya harus diputus untuk perbaikan.")


@pytest.mark.parametrize("source,expected", [
    (MARK, MARK_ZH),
    ("MATERIAL I16 SUDAH BERGARIS DARI BELAKANG!", MARK_ZH.replace("I15", "I16").replace("。", "！")),
    ("Barang BF3 ada garis dari belakang.", MARK_ZH.replace("I15", "BF3")),
    ("Batang I5 bergaris dari proses sebelumnya", MARK_ZH.replace("I15", "I5")),
    ("@Ana " + MARK, "@Ana " + MARK_ZH),
    (MARK + "🙏", MARK_ZH + "🙏"),
    ("__MENTION_0__ " + MARK, "__MENTION_0__ " + MARK_ZH),
])
def test_incoming_report_keeps_machine_and_does_not_assign_responsibility(source, expected):
    assert messages.translate_source_directly(source, "id", "zh") == expected
    assert app._delivery_validation_issues(source, expected, "id", "zh") == []
    assert gate.canonicalize_source_terms(source, expected, "id", "zh") == expected
    assert "刮" not in expected and "造成" not in expected
    assert app._tm_bypass_integrity_ok(source, expected, "id", "zh")[0]


@pytest.mark.parametrize("source", [
    "Barang rusak dari belakang", "Batang rusak dari belakang", "Barang i15 bergaris di belakang",
    "Barang I15 bergaris di bagian belakang", "Barang I15 bergaris dari depan",
    "Barang I15 tidak bergaris dari belakang", "Barang I15 bergaris dari belakang?",
    "Barang X999 bergaris dari belakang", "Saya dari belakang", "Barang I15 bengkok dari belakang",
    "Barang I15 bergaris dari belakang mesin", MARK + ", tolong diperiksa", "Kalau " + MARK,
    "Label bertuliskan \"" + MARK + "\".", "Barang I15 bergaris", "I15 rusak",
])
def test_do_not_infer_an_upstream_defect_from_a_direction_or_partial_report(source):
    assert not materials.incoming_mark_translation(source)
    assert not wording.direct(source, "id", "zh")
    assert not any(f.get("defect") for f in materials.build_facts(source, "id"))


def test_contradictory_end_damage_examples_stay_out_of_the_current_prompt():
    prompt = app.build_translation_semantic_contract_prompt(app.build_translation_semantic_contract(MARK, "id", "zh"))
    assert "前製程" in prompt and "線痕" in prompt
    assert "料件後端損傷" not in prompt and "棒材後端損傷" not in prompt
    assert app.factory_semantic_translate_id_zh("batang rusak dari belakang") == "棒材後端損傷"
    assert app._retrieve_verified_translation_cases("Barang rusak dari belakang", "id", "zh")
    alt = "I15 的棒材從上一道製程送來時就有線痕。"
    assert gate.canonicalize_source_terms(MARK, alt, "id", "zh") == alt
    assert not app._delivery_validation_issues(MARK, alt, "id", "zh")
    longer = MARK + ". Tolong periksa lagi."
    assert "前製程" in str(materials.build_facts(longer, "id"))
    assert not wording.direct(longer, "id", "zh")
    assert gate.canonicalize_source_terms(longer, "I15 料件後端有刮痕，請再檢查。", "id", "zh").endswith("請再檢查。")


@pytest.mark.parametrize("source,expected", [
    (SETUP, SETUP_ID),
    ("用3顆白色#320拋光輪，降生產，下壓力7~8", SETUP_ID.replace("dua", "3").replace(
        "merah", "putih").replace("#240", "#320").replace("9～10", "7~8")),
    ("用一個#180拋光輪，下壓力設為6，降生產",
     "Gunakan satu roda polishing #180. Atur tekanan ke bawah pada 6. Perlambat laju batang saat melewati mesin."),
    ("使用兩顆紅色 #240 拋光輪，降低棒材進料速度", SETUP_ID.split(" Atur")[0]),
    ("請用兩顆紅色#240拋光輪，下壓力9～10", "Tolong gunakan dua roda polishing merah #240. Atur tekanan ke bawah pada 9～10."),
    ("@Ana " + SETUP + "🙏", "@Ana " + SETUP_ID + "🙏"),
    ("__MENTION_0__ " + SETUP, "__MENTION_0__ " + SETUP_ID),
])
def test_polishing_instruction_keeps_each_value_with_the_correct_parameter(source, expected):
    assert messages.translate_source_directly(source, "zh", "id") == expected
    assert app._delivery_validation_issues(source, expected, "zh", "id") == []
    assert gate.canonicalize_source_terms(source, expected, "zh", "id") == expected
    assert app._tm_bypass_integrity_ok(source, expected, "zh", "id")[0]


@pytest.mark.parametrize("change", [
    ("dua", "tiga"), ("#240", "#220"), ("merah", "biru"),
    ("Perlambat laju batang", "Percepat laju batang"),
    ("Perlambat laju batang", "Turunkan kecepatan produksi"),
    ("Perlambat laju batang", "Turunkan putaran roda"),
    ("Atur tekanan ke bawah pada", "tekanan tekan"),
    ("Atur tekanan ke bawah pada", "Turunkan tekanan ke bawah sebesar"),
    ("9～10", "9～10 bar"), ("9～10", "9～10 kg"), ("9～10", "10～9"), ("9～10", "10"),
])
def test_wrong_attachments_polarity_or_extra_unit_are_repaired_locally(change):
    bad = SETUP_ID.replace(*change)
    assert settings.issues(SETUP, bad, "zh", "id")
    assert settings.repair(SETUP, bad, "zh", "id") == SETUP_ID
    assert settings.repair(SETUP, bad, "zh", "en") == bad


@pytest.mark.parametrize("source", [
    "降生產", "降生產，下壓力9～10", "用兩顆紅色#240拋光輪，降產量",
    SETUP.replace("降生產", "降低拋光輪轉速"), SETUP.replace("降生產", "不要降生產"),
    SETUP.replace("下壓力", "壓力降低"), SETUP + " bar", SETUP + "，請回報",
    SETUP.replace("9～10", "9 10"), SETUP.replace("#240", "#24 0"),
    SETUP + "嗎？", "如果" + SETUP, "用兩顆紅色#240拋光輪，降生產，降生產",
])
def test_never_rebuild_an_extra_condition_unit_or_other_parameter(source):
    assert not wording.direct(source, "zh", "id")
    assert settings.repair(source, "Periksa ulang.", "zh", "id") == "Periksa ulang."


def test_correct_only_aligned_settings_when_another_request_follows():
    source = SETUP + "，請再檢查品質"
    wrong = ("Gunakan dua roda polishing merah #240, kurangi kecepatan produksi, "
             "tekanan tekan 9～10. Tolong periksa lagi kualitasnya.")
    fixed = ("Gunakan dua roda polishing merah #240, perlambat laju batang saat melewati mesin. "
             "Atur tekanan ke bawah pada 9～10. Tolong periksa lagi kualitasnya.")
    assert settings.issues(source, wrong, "zh", "id")
    assert settings.repair(source, wrong, "zh", "id") == fixed
    assert not settings.issues(source, fixed, "zh", "id")
    assert app._final_delivery_guard(source, wrong, "zh", "id") == fixed
    for other in ("如果" + source, source + "嗎？", source + "，速度不要再降"):
        assert settings.repair(other, wrong, "zh", "id") == wrong
    for other in (wrong.replace("9～10", "8～9"), wrong.replace("9～10", "9～10 bar"),
                  wrong.replace("#240", "#320"), "Jangan " + wrong):
        assert settings.repair(source, other, "zh", "id") == other


@pytest.mark.parametrize("source,bad,expected,src,tgt", [
    (MARK, "I15的料件後端有刮痕", MARK_ZH, "id", "zh"),
    (MARK, "I15 的料從前製程送來時就已經有刮痕。", MARK_ZH, "id", "zh"),
    (MARK, "I15 的料從前製程送來時就已經有線痕，這是前製程造成的。", MARK_ZH, "id", "zh"),
    (MARK, "I15 的料件尾端有線痕。", MARK_ZH, "id", "zh"),
    (SETUP, "Gunakan dua roda polishing merah #240, kurangi kecepatan produksi, tekanan tekan 9～10.",
     SETUP_ID, "zh", "id"),
    (CRANE, CRANE_ID.replace("jangan operasikan", "silakan operasikan"), CRANE_ID, "zh", "id"),
    (CRANE, CRANE_ID.replace("harus diputus", "sudah diputus"), CRANE_ID, "zh", "id"),
    (CRANE, CRANE_ID.replace("harus diputus", "jangan diputus"), CRANE_ID, "zh", "id"),
    (CRANE, CRANE_ID.replace("harus diputus", "tidak boleh dimatikan"), CRANE_ID, "zh", "id"),
    (CRANE, CRANE_ID.replace("batang bulat", "packing"), CRANE_ID, "zh", "id"),
])
def test_old_translations_are_excluded_from_automatic_learning_and_cache(runtime, source, bad, expected, src, tgt):
    assert not gate.validate_translation(source, bad, src, tgt).ok
    assert not guard.validate_translation(source, bad, src, tgt).ok
    assert not learning.validate_correction(source, bad, src, tgt)["ok"]
    assert not app._tm_bypass_integrity_ok(source, bad, src, tgt)[0]
    app.cache_set(source, src, tgt, bad)
    assert not app.cache_get(source, src, tgt)
    assert app._final_delivery_guard(source, bad, src, tgt) == expected
    standalone = gate.ensure_delivery_safe_translation(source, bad, src, tgt, model="offline")
    assert standalone["text"] == expected and standalone["cacheable"]
    assert not app._delivery_validation_issues(source, expected, src, tgt)
    assert app._final_delivery_guard(source, expected, src, tgt) == expected


@pytest.mark.parametrize("source,expected", [(MARK, MARK_ZH), (SETUP, SETUP_ID), (CRANE, CRANE_ID)])
def test_line_without_provider_calls(runtime, source, expected):
    runtime.provider_down = True
    app.handle_message(event(source))
    assert len(runtime.sends) == 1 and not runtime.generations
    assert expected.rstrip("。") in delivered_text(runtime)
    assert "__MENTION" not in delivered_text(runtime)


def test_line_settings_keep_native_mixed_display_name(runtime):
    prefix = "@Ana 小青"
    message = event(prefix + " " + SETUP)
    message.message.mention = SimpleNamespace(mentionees=[SimpleNamespace(
        index=0, length=len(prefix.encode("utf-16-le")) // 2, type="user", user_id="worker")])
    runtime.provider_down = True
    app.handle_message(message)
    assert len(runtime.sends) == 1 and not runtime.generations
    assert prefix + " " + SETUP_ID in delivered_text(runtime)


def test_crane_alert_only_applies_to_the_stated_notice():
    previous = "Crane di barisan batang bulat ini jangan dioperasikan dulu. Listriknya harus diputus untuk perbaikan."
    assert app._final_delivery_guard(CRANE, previous, "zh", "id") == previous
    for other in ("可以了", "圓棒這排天車可以開了", "圓棒這排天車先不要開，已斷電維修",
                  "圓棒這排天車先不要開，要斷電維修嗎？", CRANE + "，另一排可用"):
        assert not wording.direct(other, "zh", "id")
        assert not wording.issues(other, previous, "zh", "id")
