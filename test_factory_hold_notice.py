"""Anonymous quality instructions, partial clauses and unrelated station numbers."""
import pytest

from factory_hold_notice import hints, issues, repair


def test_only_the_inspection_actor_is_expanded_in_a_quality_notice():
    source = ("@All 先確認品質，連續被480 HOLD就要去了解原因。如果透過調整可以改善品質就馬上調整，"
              "不要一直大量產出異常。如果沒法處理要跟我說一下。最後通知 452。")
    candidate = ("@All Periksa dulu kualitasnya. Jika terus-menerus di-HOLD oleh 480, cari tahu penyebabnya. "
                 "Jika kualitas bisa diperbaiki dengan penyesuaian, segera lakukan penyesuaian. "
                 "Jangan terus memproduksi banyak produk cacat. Jika masalahnya tidak bisa ditangani, "
                 "beri tahu saya. Terakhir, beri tahu 452.")
    adjusted = repair(source, candidate, "zh-TW", "id-ID")
    assert adjusted == candidate.replace("oleh 480", "oleh stasiun inspeksi 480")
    assert repair(source, adjusted, "zh", "id") == adjusted
    assert not issues(source, candidate, "zh", "id")
    assert not issues(source, adjusted, "zh", "id")
    prompt = " ".join(hints(source, "zh", "id"))
    assert "Jika berulang kali di-HOLD oleh stasiun inspeksi 480, cari tahu penyebabnya" in prompt
    assert "if an adjustment" in prompt and "large quantities" in prompt and "beri tahu saya" in prompt


@pytest.mark.parametrize("source", [
    "接連被480HOLD就查原因", "反覆被 480 檢驗站 HOLD 就要查明原因", "多次被４８０站判為ＨＯＬＤ就得找出原因",
    "连续被480检验站 hold 就要去了解原因", "一直被480那邊打成HOLD，就查原因",
])
def test_inspection_station_is_the_actor_and_never_the_destination(source):
    wrong = "Jika berulang kali di-HOLD ke 480, cari penyebabnya."
    fixed = "Jika berulang kali di-HOLD oleh stasiun inspeksi 480, cari penyebabnya."
    assert issues(source, wrong, "zh", "id") == ["factory_hold:station_as_destination"]
    assert repair(source, wrong, "zh", "id") == fixed
    assert not issues(source, fixed, "zh", "id")
    assert "Jika berulang kali" in " ".join(hints(source, "zh", "id"))


def test_no_added_frequency_cause_or_escalation_on_a_completed_hold():
    source = "材料已被480HOLD。"
    candidate = "Material sudah di-HOLD oleh 480."
    assert repair(source, candidate, "zh", "id") == "Material sudah di-HOLD oleh stasiun inspeksi 480."
    prompt = " ".join(hints(source, "zh", "id"))
    assert "di-HOLD oleh" in prompt
    assert not any(word in prompt for word in ("Jika", "berulang", "penyebabnya", "saya", "improve"))


def test_missing_frequency_repair_needs_a_bare_condition_and_matching_followup():
    source = "連續被480 HOLD就要去了解原因"
    before = "Jika di-HOLD oleh 480, cari tahu penyebabnya."
    fixed = "Jika berulang kali di-HOLD oleh stasiun inspeksi 480, cari tahu penyebabnya."
    assert issues(source, before, "zh", "id") == ["factory_hold:repeat_missing"]
    assert repair(source, before, "zh", "id") == fixed
    assert not issues(source, fixed, "zh", "id")
    assert repair(source, fixed, "zh", "id") == fixed
    one = "Jika di-HOLD oleh stasiun inspeksi 480, cari tahu penyebabnya."
    assert repair("如果被480 HOLD就要去了解原因", one, "zh", "id") == one
    assert repair("連續被480 HOLD了", one, "zh", "id") == one


@pytest.mark.parametrize("candidate", [
    "Jika stasiun inspeksi 480 berulang kali memberi status HOLD, periksa penyebabnya.",
    "Kalau produk sering diberi status HOLD oleh petugas 480, selidiki penyebabnya.",
    "Cari tahu penyebabnya bila produk terus di-HOLD oleh tim stasiun inspeksi 480.",
    "Jika berulang kali di-HOLD oleh stasiun 480, cari tahu penyebabnya.",
    "Jika di-HOLD oleh stasiun 480 berkali-kali, cari tahu penyebabnya.",
    "JIKA DI-HOLD OLEH  TIM 480, CARI TAHU PENYEBABNYA SETIAP KALI ITU TERJADI.",
])
def test_natural_alternatives_are_preserved(candidate):
    source = "連續被480 HOLD就找出原因"
    assert repair(source, candidate, "zh", "id") == candidate
    assert not issues(source, candidate, "zh", "id")


@pytest.mark.parametrize("source", [
    "480把兩捆都標成HOLD", "有480支被HOLD", "被480人HOLD", "被4800 HOLD", "被480-1 HOLD",
    "連續被490 HOLD就要查原因", "到480站等HOLD", "被480 HOLDER擋住", "連續被480 HOLD-01",
    "這批不是被480 HOLD", "不會被480 HOLD", "被480 HOLD嗎？", "被480 HOLD又被490 HOLD",
    "被480 HOLD後改為RELEASE", "請確認「被480HOLD」的拼法", "品質異常要跟我說",
])
def test_unrelated_ambiguous_or_competing_events_are_ignored(source):
    candidate = "Jika hanya sekali di-HOLD ke 480, cari penyebabnya."
    assert not hints(source, "zh", "id")
    assert repair(source, candidate, "zh", "id") == candidate
    assert not issues(source, candidate, "zh", "id")


@pytest.mark.parametrize("candidate", [
    "Di-HOLD oleh 480 orang.", "Di-HOLD oleh 480.5.", "Di-HOLD oleh 480/1.", "Di-HOLD oleh 4800.",
    "Di-HOLD oleh 480 kg.", "Di-HOLD oleh 490.", "Di-HOLD oleh 480 dan 490.",
    "Di-HOLD ke 480 oleh petugas lain.", "480 bundel di-HOLD oleh 480.", "Di-HOLD oleh 480. HOLD lagi.",
])
def test_ambiguous_target_numbers_are_never_relabelled(candidate):
    source = "被480 HOLD了"
    assert repair(source, candidate, "zh", "id") == candidate
    assert not issues(source, candidate, "zh", "id")


def test_only_chinese_to_indonesian_repairs_the_passive_and_keeps_existing_team_name():
    candidate = "Di-HOLD oleh 480."
    for src, tgt in (("zh", "en"), ("id", "zh")):
        assert not hints("被480 HOLD", src, tgt)
        assert repair("被480 HOLD", candidate, src, tgt) == candidate
        assert not issues("被480 HOLD", candidate, src, tgt)
    assert repair("被480 HOLD", "Diberi status HOLD kepada pihak stasiun 480.", "zh", "id") == (
        "Diberi status HOLD oleh pihak stasiun 480.")


def test_report_recipient_frequency_and_status_diagnostics_need_source_evidence():
    source = "一直被480 HOLD就要查原因，若無法處理，請通知我。"
    once = "Jika hanya sekali di-HOLD oleh stasiun 480, cari penyebabnya."
    scrap = "Jika terus di-scrap oleh stasiun inspeksi 480, cari penyebabnya."
    wrong = "Jika masalahnya tidak bisa ditangani, beri tahu mereka."
    assert issues(source, once, "zh", "id") == ["factory_hold:once_instead_of_repeated"]
    assert issues(source, scrap, "zh", "id") == ["factory_hold:status_changed"]
    assert issues(source, wrong, "zh", "id") == ["factory_hold:recipient_changed"]
    assert not issues("只被480 HOLD一次", once, "zh", "id")
    assert not issues("被480 HOLD後如果沒法處理，請通知他們。", wrong, "zh", "id")
    assert not issues(source, "Jika tidak dapat diatasi, kabari saya.", "zh", "id")


@pytest.mark.parametrize("station", ["480 HOLD", "480HOLD", "480檢驗站 HOLD", "４８０ ＨＯＬＤ"])
def test_delivery_repairs_a_missing_trigger_without_approving_the_raw_candidate(station):
    import app

    source = f"@All 連續被{station}就要去了解原因。"
    raw = "@All Jika di-HOLD ke 480, cari tahu penyebabnya."
    fixed = "@All Jika berulang kali di-HOLD oleh stasiun inspeksi 480, cari tahu penyebabnya."
    assert "factory_hold:station_as_destination" in app._delivery_validation_issues(source, raw, "zh", "id")
    assert app._final_delivery_guard(source, raw, "zh", "id") == fixed
    assert not app._delivery_validation_issues(source, fixed, "zh", "id")
    assert app._final_delivery_guard(source, fixed, "zh", "id") == fixed
