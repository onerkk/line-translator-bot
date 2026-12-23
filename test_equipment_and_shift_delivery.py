"""Anonymized plant messages through the compiler, reuse and LINE boundaries."""
from datetime import datetime
from types import SimpleNamespace

import pytest

import active_learning
import app
import factory_chat_notice_semantics as chat
import factory_equipment_operator as operator
import factory_message_semantics as messages
import factory_record_semantics as records
import factory_station_catalog as catalog
import factory_translation_guard as guard
import translation_quality_gate as gate
from test_translation_notice_availability import clean_translation_context, delivered_text, event, runtime
from test_translation_station_catalog_20261012 import prompt_document


POST = ("@All 開始使用輔助入帳前，各站電腦手幫忙注意一下入庫時間跟四小時入庫量。\n\n"
        "中班優先入異型棒，日入庫量幫忙入到172")
WATCH = "早上姜小安應該還是會進來，今日拋光機被緊迫盯了一整個早上，0630～0800拋光設備不要被看到停機。"
OP = "E6拋光機蘇小山開的😅"
GOOD = "Mesin polishing E6 dioperasikan oleh 蘇小山 😅"
MONITOR = "入庫時間跟每四小時入庫量再幫忙注意一下"


@pytest.mark.parametrize("source,src,code,station,process", [
    ("E6拋光機維修中", "zh", "E6", 452, "polishing"),
    ("抛光机 e7", "zh", "E7", 452, "polishing"),
    ("Mesin polishing E6 sedang diperbaiki", "id", "E6", 452, "polishing"),
    ("E6倒角機", "zh", "E6", 421, "chamfer"),
    ("倒角機 E1", "zh", "E1", 421, "chamfer"),
    ("E6", "zh", "E6", 420, "cold drawing"),
    ("E6冷抽機", "zh", "E6", 420, "cold drawing"),
    ("E6-1", "zh", "E6-1", 421, "chamfer"),
    ("B6-P", "zh", "B6-P", 452, "polishing"),
    ("E6今天停止使用，另外一台拋光機維修中", "zh", "E6", 420, "cold drawing"),
])
def test_explicit_label_shared_by_both_prompt_routes(source, src, code, station, process):
    document, _ = prompt_document(source, src, "zh" if src == "id" else "id")
    facts = [row for row in document["facts"] if "equipment" in row]
    assert len(facts) == 1 and facts[0]["equipment"] == code
    assert facts[0]["station"] == station and process in facts[0]["id"]
    legacy = app.detect_station_context(source)
    assert f"{code}(站號 {station})" in legacy and process in legacy
    if code in ("E6", "E7") and station == 452:
        assert all(name not in str(facts) + legacy for name in ("冷抽機", "cold drawing", "B6-P", "B7-P"))


def test_machine_records_are_local_and_long_codes_are_atomic():
    source = "E6拋光機、E6倒角機、E6、E6-1、B6-P、E6-19、XXE6、E60、E6_2"
    assert [(code, row["station"]) for _, code, row in catalog.equipment_mentions(source)] == [
        ("E6", 452), ("E6", 421), ("E6", 420), ("E6-1", 421), ("B6-P", 452)]
    assert catalog.STATION_CODES["E6"]["station"] == 420


@pytest.mark.parametrize("source,good,bad", [
    ("E6拋光機維修中", "Mesin polishing E6 sedang diperbaiki.", "Mesin cold drawing E6 sedang diperbaiki."),
    ("E7倒角機已停機", "Mesin chamfer E7 sudah berhenti.", "Mesin polishing E7 sudah berhenti."),
    ("冷抽機E6跟E7拋光機", "Mesin cold drawing E6 dan mesin polishing E7",
     "Mesin polishing E6 dan mesin cold drawing E7"),
])
def test_equipment_identity_outside_an_operator_sentence(source, good, bad):
    assert not catalog.translation_issues(source, good, "zh", "id")
    assert catalog.translation_issues(source, bad, "zh", "id")
    assert catalog.translation_issues(bad, source, "id", "zh")
    assert not gate.validate_translation(source, bad, "zh", "id").ok


@pytest.mark.parametrize("source,name,process", [
    (OP, "蘇小山", "polishing E6"),
    ("E7拋光機是由王小民負責操作的！", "王小民", "polishing E7"),
    ("冷抽機E6 姜小安開的", "姜小安", "cold drawing E6"),
    ("E2倒角機是陳小新開的", "陳小新", "chamfer E2"),
    ("@Rina E6拋光機林小安開的", "林小安", "polishing E6"),
])
def test_equipment_operator_preserves_person_and_action(source, name, process):
    raw = messages.translate_source_directly(source, "zh", "id")
    assert f"Mesin {process} dioperasikan oleh {name}" in raw
    assert not app._delivery_validation_issues(source, raw, "zh", "id")
    assert app._tm_bypass_integrity_ok(source, raw, "zh", "id")[0]
    assert app._final_delivery_guard(source, raw, "zh", "id") == raw


@pytest.mark.parametrize("candidate", [GOOD, GOOD.replace(" 😅", "😅"), "蘇小山 mengoperasikan mesin polishing E6.😅"])
def test_existing_correct_attribution_stays_valid(candidate):
    assert not operator.issues(OP, candidate, "zh", "id")
    assert operator.repair(OP, candidate, "zh", "id") == candidate


@pytest.mark.parametrize("text", [
    "E6", "E6拋光機", "E6拋光機先開", "E6拋光機王安沒開的", "E6拋光機林安不開的",
    "E6拋光機王小民沒有開的", "E6拋光機王主管開的", "E6拋光機王小民開機的",
    "E6拋光機王小民開的嗎？", "E6拋光機不是王小民開的", "E6拋光機王小民開的，先停機",
    "E6拋光機明天開的", "E6拋光機自動開的", "E6拋光機王小民要開的", "E6削皮機王小民開的",
    "E6王小民開的", "E6拋光機今天開的", "X99拋光機王小民開的",
])
def test_no_inference_from_incomplete_or_different_operation(text):
    assert not operator.direct(text, "zh", "id")
    assert not operator.issues(text, "other", "zh", "id")


@pytest.mark.parametrize("source,bad", [
    (OP, GOOD.replace("polishing", "cold drawing")), (OP, GOOD.replace("蘇小山", "林小安")),
    (OP, GOOD.replace("dioperasikan", "dinyalakan")), (OP, GOOD.replace("E6", "E7")),
    (OP, GOOD.replace("dioperasikan oleh", "milik")), (OP, GOOD.replace("😅", "")),
    (WATCH, "Pagi ini姜小安 sepertinya tetap akan masuk. Hari ini mesin polishing diawasi ketat sepanjang pagi. "
            "Pukul 0630～0800, jangan sampai peralatan polishing terlihat berhenti."),
    (POST, "Sebelum @All mulai menggunakan bantuan untuk memasukkan catatan material ke pencatatan stok, "
           "operator komputer di setiap stasiun bantu perhatikan waktu pemasukan gudang dan jumlah pemasukan "
           "gudang dalam empat jam.\n\nShift tengah prioritaskan pencatatan pemasukan gudang batang profil khusus. "
           "Mohon bantu target jumlah pemasukan gudang harian sampai 172 ton."),
])
def test_bad_candidate_cannot_be_reused_or_learned(runtime, source, bad):
    expected = messages.translate_source_directly(source, "zh", "id")
    assert expected and chat.build_prompt(source, "zh", "id")
    assert not gate.validate_translation(source, bad, "zh", "id").ok
    assert not guard.validate_translation(source, bad, "zh", "id").ok
    assert not active_learning.validate_correction(source, bad, "zh", "id")["ok"]
    assert not app._tm_bypass_integrity_ok(source, bad, "zh", "id")[0]
    app.cache_set(source, "zh", "id", bad)
    assert not app.cache_get(source, "zh", "id")
    assert app._final_delivery_guard(source, bad, "zh", "id") == expected
    assert not app._delivery_validation_issues(source, expected, "zh", "id")
    assert app._tm_bypass_integrity_ok(source, expected, "zh", "id")[0]


@pytest.mark.parametrize("source,parts", [
    (POST, ("@All Sebelum", "alat bantu pengemasan", "di setiap stasiun", "setiap empat jam",
            "Shift tengah", "pengemasan batang profil khusus", "hari ini untuk semua shift mencapai 172 ton")),
    (WATCH, ("Sepertinya 姜小安 tetap akan masuk besok pagi", "Hari ini", "Besok pagi pukul 0630～0800")),
    (OP, ("Mesin polishing E6 dioperasikan oleh 蘇小山", "😅")),
    ("@Rina " + OP, ("@Rina Mesin polishing E6 dioperasikan oleh 蘇小山", "😅")),
    (MONITOR, ("waktu pencatatan masuk gudang", "setiap empat jam")),
])
def test_whole_delivery_without_a_provider(runtime, source, parts):
    req = event(source)
    req.timestamp = int(datetime.fromisoformat("2026-12-23T20:11:00+08:00").timestamp()*1000)
    if source.startswith("@"):
        name = source.split()[0]
        req.message.mention = SimpleNamespace(mentionees=[SimpleNamespace(
            index=0, length=len(name), type="all" if name == "@All" else "user",
            user_id=None if name == "@All" else "worker")])
    runtime.provider_down = True
    app.handle_message(req)
    value = delivered_text(runtime)
    assert len(runtime.sends) == 1 and not runtime.generations
    assert all(part.casefold() in value.casefold() for part in parts), value
    assert "__MENTION" not in value
    if source.startswith("@"):
        assert value.count(name) == 1
    if source == POST:
        assert "\n\nShift tengah" in value


def test_tool_reference_does_not_cancel_an_actual_posting_instruction():
    assert records.build_transfers(POST) == []
    for action, prohibited in [("請先入帳", False), ("不要入帳", True)]:
        pairs = records.build_transfers("開始使用輔助入帳前，" + action)
        assert len(pairs) == 1 and pairs[0]["prohibited"] is prohibited


@pytest.mark.parametrize("source", [
    OP, WATCH, "@Rina " + OP, OP.rstrip("😅") + "\n" + WATCH, POST + "\n" + OP, WATCH + "\n" + MONITOR,
])
def test_name_is_exempt_from_script_count_only_in_its_role(runtime, source):
    good = messages.translate_source_directly(source, "zh", "id")
    assert app.is_translation_acceptable(source, good, "zh", "id")
    assert not app.is_translation_acceptable(source, good + "未翻譯", "zh", "id")
    assert not app.is_translation_acceptable(source, good.replace(chat.actor_names(source)[0], "王安明"), "zh", "id")


def test_shift_synonym_does_not_change_the_scope_of_the_target():
    text = POST.replace("中班", "晚班").replace("四小時", "4小時").replace("172", "165")
    result = messages.translate_source_directly(text, "zh", "id")
    assert "setiap 4 jam" in result and "Shift malam" in result
    assert "hari ini untuk semua shift mencapai 165 ton" in result
    assert not app._delivery_validation_issues(text, result, "zh", "id")


@pytest.mark.parametrize("source,bad,good", [
    ("@Rina E6拋光機維修中", "@Rina Mesin cold drawing E6 sedang diperbaiki.",
     "@Rina Mesin polishing E6 sedang diperbaiki."),
    ("E7倒角機停機", "E7 mesin polishing sudah berhenti.", "E7 mesin chamfer sudah berhenti."),
    ("冷抽機E6跟E7拋光機", "Mesin polishing E6 dan mesin cold drawing E7",
     "Mesin cold drawing E6 dan mesin polishing E7"),
    ("Mesin polishing E6 sedang diperbaiki.", "E6冷抽機維修中。", "E6拋光機維修中。"),
    ("Mesin chamfer E7", "倒角機 E7", "倒角機 E7"),
])
def test_final_output_repairs_only_a_unique_process(source, bad, good):
    src, tgt = ("id", "zh") if source.startswith("Mesin") else ("zh", "id")
    assert app._final_delivery_guard(source, bad, src, tgt) == good
    assert app._final_delivery_guard(source, good, src, tgt) == good


@pytest.mark.parametrize("source,candidate", [
    ("E6", "Mesin polishing E6"), ("E6拋光機", "E6"), ("E6拋光機", "Mesin cold drawing E7"),
    ("E6拋光機與E6冷抽機", "Mesin cold drawing E6"), ("E6拋光機", "Mesin cold drawing E6 dan E6"),
    ("「E6拋光機」", "Mesin cold drawing E6"), ("E6拋光機", "“Mesin cold drawing E6”"),
    ("E6拋光機跟E7倒角機", "E6 cold drawing E7"),
    ("E6拋光機", "Mesin cold drawing E6-1"), ("E6拋光機", "Mesin cold drawing E6 polishing"),
])
def test_no_machine_repair_without_two_unambiguous_labels(source, candidate):
    assert catalog.canonicalize_equipment(source, candidate, "zh", "id") == candidate
