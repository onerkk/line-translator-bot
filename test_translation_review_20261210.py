"""2026-12-10 review: status vs instruction, hour-range intake window (user-confirmed)."""
import factory_knowledge as fk
import translation_reviews as reviews


def _cards(text):
    return [c for c in fk.retrieve(text, "zh", "id", limit=5)
            if str(c.get("id", "")).startswith("review_2026-12-10")]


def test_bundle_validates():
    for b in reviews.load_bundles():
        if b["review_id"] == "2026-12-10-customer-return-tag":
            assert len(b["items"]) == 3
            fk.validate_document({"schema_version": 1, "entries": reviews.knowledge_entries([b])})
            return
    raise AssertionError("bundle missing")


def test_status_report_card_on_paraphrase_and_blocks_imperative():
    src = "最近料很少，上面每天一直追放太久的料"
    cards = _cards(src)
    assert any("ongoing-review" in c["id"] for c in cards)
    ok, issues = fk.validate_translation(cards, src, "Akhir-akhir ini material sedikit, jadi terus tinjau material lama.")
    assert any("ongoing-review" in i for i in issues)


def test_status_card_off_for_real_instruction():
    assert not any("ongoing-review" in c["id"] for c in _cards("目前料多，麻煩一直盯放太久的料"))


def test_hour_range_card_on_other_hours_and_blocks_tons():
    src = "八點下班前留15噸，20~24入"
    cards = _cards(src)
    assert any("hour-range" in c["id"] for c in cards)
    orig = "包裝量再幫忙壓制一下，四點下班留20噸給我16~20入"
    ocards = _cards(orig)
    ok, issues = fk.validate_translation(ocards, orig, "Saat pulang pukul 4, sisakan 20 ton untuk saya dan masukkan 16–20 ton.")
    assert any("hour-range" in i for i in issues)
    ok, issues = fk.validate_translation(ocards, orig, "Saat pulang pukul 4, sisakan 20 ton untuk saya, untuk dicatat masuk gudang antara pukul 16.00–20.00.")
    assert not any("hour-range" in i for i in issues)


def test_hour_range_card_off_for_quantities():
    assert not any("hour-range" in c["id"] for c in _cards("中班幫忙入到161~163"))
    assert not any("hour-range" in c["id"] for c in _cards("下班前16~20噸入"))
