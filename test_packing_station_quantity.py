"""A numbered packing destination does not imply a package count."""

import pytest

import factory_quantity_semantics as quantity
import factory_station_catalog as stations
import translation_quality_gate as gate


@pytest.mark.parametrize("source,target", [
    ("資料未放行到490包裝站，幫忙催一下",
     "Datanya belum di-release ke stasiun packing 490. Tolong minta agar segera di-release."),
    ("催資料放行到490包裝站", "Tolong minta agar data segera di-release ke stasiun packing 490."),
    ("放行資料到 ４９０ 包裝站", "Release data ke stasiun packing 490."),
    ("請放行到490包裝", "Tolong release data ke stasiun packing 490."),
    ("放行資料至490包裝", "Release data ke stasiun packing 490."),
    ("资料放行到490包装站", "Data di-release ke stasiun packing 490."),
])
def test_destination_does_not_require_bungkus(source, target):
    frame = quantity.build_frame(source)
    assert not frame["atoms"]
    assert "bungkus" not in quantity.build_prompt(frame)
    assert [(f["code"], f["role"]) for f in stations.station_facts(source, "zh")] == [
        ("490", "destination")
    ]
    report = gate.validate_translation(source, target, "zh", "id")
    assert report.ok, report.issues
    assert not gate.validate_translation(
        source, target.replace("stasiun packing 490", "490 bungkus"), "zh", "id"
    ).ok


@pytest.mark.parametrize("source", [
    "490包", "總共490包", "490包裝袋", "490包裝好的料", "數量：490包裝站",
    "共490包裝站", "放行到490包裝袋", "放行到490包裝好的料",
])
def test_number_or_baozhuang_prefix_alone_does_not_erase_a_package_count(source):
    assert not stations.station_facts(source, "zh")
    frame = quantity.build_frame(source)
    assert [(a["value"], a["classifier"]) for a in frame["atoms"]] == [("490", "包")]
    assert quantity.validate_translation(frame, "Untuk 490 bungkus.")[0]
    assert not quantity.validate_translation(frame, "Stasiun packing 490.")[0]


@pytest.mark.parametrize("source,expected", [
    ("一包裝六雙手套", [("一包", "1"), ("六雙", "6")]),
    ("每包裝三支", [("每包", "1"), ("三支", "3")]),
    ("490包裝站另有兩包半", [("兩包半", "2.5")]),
    ("490包裝站需半包", [("半包", "0.5")]),
    ("給490包裝站兩包和3捆", [("兩包", "2"), ("3捆", "3")]),
])
def test_other_classifiers_remain_attached_to_their_values(source, expected):
    frame = quantity.build_frame(source)
    assert [(atom["source_text"], atom["value"]) for atom in frame["atoms"]] == expected


def test_station_number_cannot_stand_in_for_identical_package_count():
    source = "490包裝站收到490包"
    frame = quantity.build_frame(source)
    assert [a["source_text"] for a in frame["atoms"]] == ["490包"]
    good = "Stasiun packing 490 menerima 490 bungkus."
    assert gate.validate_translation(source, good, "zh", "id").ok
    for wrong in ("3", "tiga", ""):
        bad = good.replace("490 bungkus", wrong + " bungkus")
        assert not quantity.validate_translation(frame, bad)[0]
    assert quantity.validate_translation(frame, "490 bungkus diterima di stasiun packing 490.")[0]
