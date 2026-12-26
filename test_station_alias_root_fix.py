"""異型站 is one station; 異型那邊 depends on the sentence; nobody rewrites the author's words."""
import json
from pathlib import Path

import pytest

import app
import factory_station_catalog as stations
import translation_brief

ROOT = Path(__file__).resolve().parent
OFFICIAL = "Stasiun packing barang bentuk khusus"


@pytest.mark.parametrize("short", ["異型站", "異型那站", "異型這一站", "異型包裝站", "异型那站"])
def test_wording_that_names_the_station_is_given_to_the_model_as_a_term(short):
    assert [row["original"] for row in stations.station_aliases(short + "可以支援裝箱")] == [short]
    terms = translation_brief.terms_block(short + "可以支援裝箱", "zh", "id", app.GLOSSARY_LOOKUP)
    assert short == "異型包裝站" or f"{short} = {OFFICIAL}" in terms


@pytest.mark.parametrize("source", [
    "異型那邊今天可能還會大量出",      # owner, 2026-11-09: that line still turns out steel
    "異型那邊缺料，先做圓棒",
    "異型幫忙先包，晚上要出貨",        # the bars, not the people of the station
    "異型棒不擋", "異型矯直機異常", "異型拋光機停機", "異型區放不下了",
])
def test_the_profile_bar_line_is_not_turned_into_the_packing_station(source):
    assert stations.station_aliases(source) == []
    contract = app.build_translation_semantic_contract(source, "zh", "id")
    assert not any(risk.get("sense") == "factory_station_canonical_name" for risk in contract["risks"])


def test_a_correct_sentence_about_the_line_is_not_rewritten():
    source = "異型那邊缺料，先做圓棒"
    contract = app.build_translation_semantic_contract(source, "zh", "id")
    for good in ("Bagian barang khusus kekurangan material, kerjakan batang bulat dulu.",
                 "Bagian batang profil khusus kekurangan material, kerjakan batang bulat dulu."):
        assert app.enforce_translation_semantic_contract(contract, source, good) == good


def test_semantic_contract_blocks_stale_or_generic_station_translation():
    contract = app.build_translation_semantic_contract("異型那站可以支援裝箱", "zh", "id")
    assert contract["has_risk"] and contract["requires_llm"]
    assert not contract["tm_bypass_allowed"] and not contract["nmt_allowed"]
    assert not app.translation_satisfies_semantic_contract(contract, "Stasiun barang khusus bisa bantu packing.")[0]
    assert app.translation_satisfies_semantic_contract(contract, OFFICIAL + " bisa membantu pengemasan ke dalam peti kayu.")[0]


def test_last_safety_net_only_replaces_the_station_name_fragment():
    assert app._repair_factory_station_canonical_name(
        "Stasiun barang khusus bisa bantu kasih barang untuk dikemas.", "stasiun packing barang bentuk khusus",
    ) == "stasiun packing barang bentuk khusus bisa bantu kasih barang untuk dikemas."


def test_external_glossary_contains_persistent_factory_terms():
    glossary = json.loads((ROOT / "glossary_data.json").read_text(encoding="utf-8"))
    for source, target in {
        "異型包裝站": OFFICIAL, "前站": "stasiun sebelumnya", "料源不足": "pasokan material tidak cukup",
        "木箱": "peti kayu", "裝箱": "memasukkan material ke dalam peti kayu",
        "支援裝箱": "membantu proses pengemasan ke dalam peti kayu", "木箱包": "pengemasan dengan peti kayu",
    }.items():
        assert glossary[source]["idn"] == target
