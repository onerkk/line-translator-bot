"""2026-12-11 review: 在 typed for 再 (again) — reviewed rules with a required concept."""
import pytest
import factory_knowledge as fk
import translation_reviews as reviews


def _card_ids(text):
    return [c["id"] for c in fk.retrieve(text, "zh", "id", limit=6)
            if str(c.get("id", "")).startswith("review_2026-12-11")]


def _issues(text, target):
    cards = [c for c in fk.retrieve(text, "zh", "id", limit=6)
             if str(c.get("id", "")).startswith("review_2026-12-11")]
    return fk.validate_translation(cards, text, target)[1]


@pytest.mark.parametrize("text", [
    "如果在被拍照將扣除你們的獎金",
    "下次在被主管抓到就記點",
    "不要在犯同樣的錯",
    "別在忘記刷卡了",
])
def test_repeat_card_on_for_zai_typo(text):
    assert any("repeat-warning" in i for i in _card_ids(text))


@pytest.mark.parametrize("text", [
    "不要在這裡抽菸",
    "他正在被主管約談",
    "如果在倉庫被拍到要說明",
    "我們在發生問題時要回報",
])
def test_repeat_card_off_for_real_zai(text):
    assert not any("repeat-warning" in i for i in _card_ids(text))


def test_missing_again_is_reported_and_fixed_text_passes():
    src = "@All 拋光機人員注意‼️每天上班前檢查一下是否有鎖好！如果在被拍照將扣除你們的獎金！"
    bad = "Jika sampai difoto, bonus kalian akan dipotong!"
    good = "Jika difoto lagi, bonus kalian akan dipotong!"
    assert any("repeat_meaning_missing" in i for i in _issues(src, bad))
    assert not any("repeat_meaning_missing" in i for i in _issues(src, good))


def test_polite_again_card():
    assert any("polite-request" in i for i in _card_ids("在麻煩大家空檔幫忙整理一下料架"))
    assert not any("polite-request" in i for i in _card_ids("現在麻煩大家空檔幫忙整理一下料架"))


def test_require_target_any_is_validated():
    bad = {"schema_version": 1, "review_id": "x", "items": [{
        "id": "a", "src": "zh", "tgt": "id", "source": "s", "observed": "o", "corrected": "c",
        "category": "tone", "reason": "r",
        "rule": {"when": [["s"]], "context": ["c"], "require_target_any": []}}]}
    with pytest.raises(reviews.ReviewError):
        reviews.validate_bundle(bad)
