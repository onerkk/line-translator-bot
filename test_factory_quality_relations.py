"""Anonymous factory chat cases, including role inversions and negative controls."""
import pytest

from factory_quality_relations import hints, issues, repair


def test_late_discovery_preserves_station_time_and_unrelated_instruction():
    source = "@All 兩天前到 452 站，今天趕出貨才發現直度不能生產。請回報。"
    before = ("@All Material ini tiba di stasiun 452 dua hari lalu. Hari ini, saat pengiriman sudah harus dikejar, "
              "baru diketahui bahwa kelurusan material ini tidak memungkinkan untuk diproduksi. Tolong laporkan.")
    after = repair(source, before, "zh-TW", "id-ID")
    assert after == ("@All Material ini tiba di stasiun 452 dua hari lalu. Hari ini, saat jadwal pengiriman sudah "
                     "mendesak, baru diketahui bahwa material ini tidak bisa diproses karena kurang lurus. Tolong laporkan.")
    assert issues(source, before, "zh", "id") == ["quality_relation:straightness_as_product"]
    assert issues(source, after, "zh", "id") == []
    assert repair(source, after, "zh", "id") == after
    assert "jadwal pengiriman" in " ".join(hints(source, "zh", "id"))


@pytest.mark.parametrize("source", [
    "這批直度不合格，無法繼續加工", "直線度不良導致不能生產", "材料不够直，没办法加工", "直度不符規格不能加工",
])
def test_processing_blocked_is_local_to_the_workpiece(source):
    candidate = "Kelurusan batang tersebut tidak dapat lagi diproses di I01."
    fixed = repair(source, candidate, "zh", "id")
    assert fixed == "Batang tersebut tidak bisa lagi diproses di I01 karena kurang lurus."
    assert not issues(source, fixed, "zh", "id")
    assert issues(source, "Batang itu masih dapat diproses meskipun kurang lurus.", "zh", "id") == [
        "quality_relation:processing_polarity"]
    natural = "Bahan tidak bisa dikerjakan karena kelurusannya tidak memenuhi syarat."
    assert repair(source, natural, "zh", "id") == natural
    assert not issues(source, natural, "zh", "id")


@pytest.mark.parametrize("source", [
    "直度沒問題，不能生產是因為沒電", "不是直度不能生產", "直度不好不代表不能生產",
    "直度不良就不能生產嗎？", "垂直度不能生產", "今天要趕出貨，先量真直度",
    "提報給 480", "會被480人提報", "可能被480支材料擋住", "被984提報", "被480提報後要向453提報",
])
def test_unrelated_or_ambiguous_contexts_are_not_changed(source):
    candidate = "Kelurusan tidak bisa diproduksi. Bisa dilaporkan kepada 480."
    assert not hints(source, "zh", "id")
    assert repair(source, candidate, "zh", "id") == candidate
    assert not issues(source, candidate, "zh", "id")


@pytest.mark.parametrize("code", ["480", "453", "422"])
def test_reporting_actor_follows_source_and_keeps_conditional_and_mention(code):
    source = f"@All 堆放方式影響品質，可能被{code}通報。"
    before = f"@All Penempatan yang memengaruhi kualitas bisa dilaporkan kepada {code}."
    after = repair(source, before, "zh", "id")
    assert after == f"@All Cara penataan yang memengaruhi kualitas bisa dilaporkan oleh pihak stasiun {code}."
    assert issues(source, before, "zh", "id") == ["quality_relation:report_to_instead_of_by"]
    assert not issues(source, after, "zh", "id")
    assert repair(source, after, "zh", "id") == after
    assert f"stasiun {code}" in " ".join(hints(source, "zh", "id"))
    natural = f"@All Pihak stasiun {code} bisa melaporkannya jika cara menatanya memengaruhi kualitas."
    assert repair(source, natural, "zh", "id") == natural
    assert not issues(source, natural, "zh", "id")


def test_report_modality_kept_independent_of_direction():
    possible = "擺放影響品質，可能會被 480 站提報"
    before = "Cara penempatan yang memengaruhi kualitas sudah dilaporkan oleh 480."
    fixed = repair(possible, before, "zh", "id")
    assert fixed == "Cara penempatan yang memengaruhi kualitas sudah dilaporkan oleh pihak stasiun 480."
    assert issues(possible, fixed, "zh", "id") == ["quality_relation:report_modality"]
    assert not issues("已經被480站提報", fixed, "zh", "id")
    assert repair("不會被480提報", "Tidak akan dilaporkan oleh 480.", "zh", "id") == (
        "Tidak akan dilaporkan oleh pihak stasiun 480.")
    opposite = "Dilaporkan kepada 480 oleh tim lain."
    assert repair(possible, opposite, "zh", "id") == opposite
    assert issues(possible, opposite, "zh", "id") == ["quality_relation:report_to_instead_of_by"]


def test_explicit_station_and_non_factory_numbers():
    assert repair("已被987站提報", "Sudah dilaporkan oleh 987.", "zh", "id") == (
        "Sudah dilaporkan oleh pihak stasiun 987.")
    for candidate in ("Sudah dilaporkan oleh 480 orang.", "Sudah dilaporkan oleh 480.5.",
                      "480 kg sudah dilaporkan oleh 480.", "Sudah dilaporkan oleh 4800."):
        assert repair("已被480提報", candidate, "zh", "id") == candidate
    assert not hints("被480提報", "id", "zh")
    assert not hints("被480提報", "zh", "en")
