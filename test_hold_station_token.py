"""The same digits can denote a station, a product code or a real count."""
import pytest

import factory_station_catalog as stations
import factory_translation_guard as guard
import translation_quality_gate as gate


def roles(text, lang):
    return [(r["code"], r["role"], r["event"]) for r in stations.station_facts(text, lang)]


@pytest.mark.parametrize("source", [
    "連續被480HOLD", "連續被480 HOLD", "連續被 480 檢驗站 HOLD", "連續被480站打成HOLD",
    "連續被480那邊判為hold", "連續被４８０HOLD", "连续被４８０检验站ＨＯＬＤ",
])
def test_passive_station_actor_is_separate_from_the_status(source):
    target = "Material berulang kali di-HOLD oleh stasiun inspeksi 480."
    assert roles(source, "zh") == roles(target, "id") == [("480", "actor", "hold")]
    assert '"event":"hold"' in stations.build_prompt(source, "zh", "id")
    envelope = gate.protect_immutable_spans(source)
    assert "480HOLD" not in envelope.mapping.values()
    assert gate.restore_immutable_spans(envelope.protected, envelope.mapping) == source
    for check in (gate.validate_translation, guard.validate_translation):
        report = check(source, target, "zh", "id")
        assert report.ok, report.issues


@pytest.mark.parametrize("source,target", [
    ("產品被480HOLD了。", "Produk di-HOLD oleh 480."),
    ("產品被480HOLD了。", "Produk diberi status HOLD oleh petugas 480."),
    ("產品被４８０ＨＯＬＤ了。", "Produk di-HOLD oleh stasiun 480."),
    ("產品被480HOLD了。", "Stasiun inspeksi 480 memberi status HOLD pada produk."),
    ("產品連續被480HOLD。", "Stasiun 480 berulang kali menetapkan status HOLD pada produk."),
])
def test_active_and_passive_hold_keep_the_same_station_in_both_directions(source, target):
    for a, b, src, tgt in ((source, target, "zh", "id"), (target, source, "id", "zh")):
        report = gate.validate_translation(a, b, src, tgt)
        assert report.ok, report.issues


@pytest.mark.parametrize("target", [
    "Material di-HOLD ke stasiun 480.", "Material di-HOLD oleh stasiun 490.",
    "Material diperiksa oleh stasiun inspeksi 480.", "Material di-HOLD oleh 480 orang.",
    "Material di-HOLD oleh 480.5.", "Material di-HOLD oleh 480,5.", "Material di-HOLD oleh X480HOLD.",
    "Material di-HOLD oleh 480-HOLD.", "Material di-HOLD oleh 480 1/2.",
])
def test_number_must_own_the_hold_action(target):
    source = "這批被480檢驗站 HOLD"
    assert stations.translation_issues(source, target, "zh", "id")
    assert not gate.validate_translation(source, target, "zh", "id").ok
    assert not guard.validate_translation(source, target, "zh", "id").ok


@pytest.mark.parametrize("source,code", [
    ("料號480HOLD", "480HOLD"), ("被X480HOLD擋住", "X480HOLD"), ("被999HOLD擋住", "999HOLD"),
    ("被480HOLD-02擋住", "480HOLD-02"), ("被480HOLD/3擋住", "480HOLD/3"),
    ("被480HOLD.1擋住", "480HOLD.1"), ("被480HOLDER擋住", "480HOLDER"),
    ("標籤「被480HOLD」", "480HOLD"), ("被「測試」480HOLD", "480HOLD"),
])
def test_no_global_exception_for_identifiers_or_quoted_labels(source, code):
    assert not stations.station_facts(source, "zh")
    assert code in gate.inspect_immutable_spans(source).mapping.values()
    bad = gate.validate_translation(source, "Material di-HOLD oleh 480.", "zh", "id")
    assert "missing_literal:" + code in bad.hard_issues


def test_identical_opaque_code_and_station_action_in_one_message():
    source = "料號480HOLD，連續被480HOLD。"
    target = "Produk 480HOLD berulang kali di-HOLD oleh stasiun inspeksi 480."
    assert sorted(gate.inspect_immutable_spans(source).mapping.values()) == ["480", "480HOLD"]
    for check in (gate.validate_translation, guard.validate_translation):
        report = check(source, target, "zh", "id")
        assert report.ok, report.issues
        assert not check(source, target.replace("480HOLD ", ""), "zh", "id").ok


def test_station_number_does_not_replace_a_count_or_authorize_an_invented_status():
    source = "480支材料被480HOLD。"
    assert roles(source, "zh") == [("480", "actor", "hold")]
    assert gate.validate_translation(source, "480 batang material di-HOLD oleh 480.", "zh", "id").ok
    assert not gate.validate_translation(source, "Material di-HOLD oleh 480.", "zh", "id").ok
    assert not gate.validate_translation("Jangan tahan material.", "不要HOLD材料。", "id", "zh").ok


@pytest.mark.parametrize("source", [
    "PRODUK DI-HOLD OLEH STASIUN 480.", "STASIUN 480 MENG-HOLD PRODUK.",
])
def test_uppercase_indonesian_predicate_is_not_an_opaque_hyphenated_code(source):
    assert "HOLD" in gate.inspect_immutable_spans(source).mapping.values()
    assert gate.validate_translation(source, "產品被480HOLD。", "id", "zh").ok
    assert "DI-HOLD" in gate.inspect_immutable_spans("MODEL DI-HOLD").mapping.values()


@pytest.mark.parametrize("polish,pack", [
    ("Stasiun polishing 452", "Stasiun packing 490"),
    ("stasiun pemolesan 452", "stasiun pengemasan 490"),
    ("Stasiun 452 (polishing)", "Stasiun 490 (packing)"),
])
def test_inventory_station_names_remain_bound_to_their_numbers(polish, pack):
    source = "452拋光庫存量很高，490包裝站缺料。"
    target = f"Stok di {polish} sangat tinggi. {pack} kekurangan material."
    assert roles(source, "zh") == [("452", "identifier", ""), ("490", "identifier", "")]
    assert not stations.translation_issues(source, target, "zh", "id")
    assert not stations.translation_issues(target, source, "id", "zh")
    swapped = target.replace("452", "tmp").replace("490", "452").replace("tmp", "490")
    assert set(stations.translation_issues(source, swapped, "zh", "id")) == {
        "factory_station:process_changed:452", "factory_station:process_changed:490",
    }


@pytest.mark.parametrize("source", [
    "452支拋光棒", "#452拋光輪", "＃452拋光庫存", "工單452拋光庫存", "數量452拋光庫存",
    "452公斤", "452拋光輪", "被480人HOLD", "被480支材料擋住", "480件被HOLD",
])
def test_counts_and_specs_do_not_become_stations(source):
    assert not stations.station_facts(source, "zh")
