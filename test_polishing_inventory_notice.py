"""Stock and priority are independent of a later camera warning."""
from types import SimpleNamespace

import pytest

import app
import factory_polishing_inventory as inventory
import factory_semantic_audit as audit
import translation_quality_gate as gate
from test_translation_notice_availability import delivered_text, event, runtime


SOURCE = ("452拋光庫存量很高要注意一下，小尺寸庫存50噸左右…各設備優先從大到小生產。\n\n"
          "490包裝站缺料…上面主管盯著拋光產出效率，監視器下不要有違規行為。")
TARGET = ("Stok di Stasiun polishing 452 sangat tinggi, perlu diperhatikan. "
          "Stok material ukuran kecil sekitar 50 ton... "
          "Setiap mesin harus memprioritaskan produksi dari ukuran besar ke kecil.\n\n"
          "Stasiun packing 490 kekurangan material... "
          "Atasan sedang memantau ketat efisiensi hasil produksi polishing. "
          "Jangan melakukan pelanggaran di bawah pengawasan kamera.")
ORDER = "各設備優先從大到小生產"
ID_ORDER = "Setiap mesin harus memprioritaskan produksi dari ukuran besar ke kecil."


@pytest.fixture(autouse=True)
def isolated_context():
    previous = dict(app._tl.__dict__)
    app._tl.__dict__.clear()
    try:
        yield
    finally:
        app._tl.__dict__.clear()
        app._tl.__dict__.update(previous)


def test_source_has_no_ban_on_small_material_and_the_natural_notice_is_accepted():
    frame = audit.build_source_frame(SOURCE, "zh", "id")
    assert frame["active"]
    assert "prohibited_small_size_schedule" not in {c["claim_id"] for c in frame["claims"]}
    assert "不可以吊小尺寸慢慢跑" not in audit.build_prompt(frame)
    assert audit.validate_translation(frame, TARGET) == (True, [])
    hints = " ".join(inventory.hints(SOURCE, "zh-TW", "id-ID"))
    for phrase in ("452", "sekitar 50 ton", "besar ke kecil", "490", "efisiensi", "CCTV"):
        assert phrase in hints
    assert app._delivery_validation_issues(SOURCE, TARGET, "zh", "id") == []
    assert app._tm_bypass_integrity_ok(SOURCE, TARGET, "zh", "id") == (True, [])
    assert app._final_delivery_guard(SOURCE, TARGET, "zh", "id") == TARGET


@pytest.mark.parametrize("separator", ["。", "，", "…", "\n", ";", "..."])
def test_independent_prohibitions_do_not_share_a_production_object(separator):
    source = "拋光小尺寸庫存很多" + separator + "禁止違規操作"
    frame = audit.build_source_frame(source, "zh", "id")
    assert "prohibited_small_size_schedule" not in {c["claim_id"] for c in frame["claims"]}
    assert frame["flags"]["prohibition"]


@pytest.mark.parametrize("instruction", ["不要生產小尺寸", "小尺寸不要先做", "禁止先吊小尺寸占機慢跑"])
def test_actual_local_prohibition_keeps_its_own_evidence(instruction):
    frame = audit.build_source_frame("拋光站請注意。" + instruction, "zh", "id")
    assert [c["source_evidence"] for c in frame["claims"]
            if c["claim_id"] == "prohibited_small_size_schedule"] == [instruction]


@pytest.mark.parametrize("wrong,replacement,issue", [
    ("sangat tinggi", "sangat rendah", "high_stock"),
    (", perlu diperhatikan", "", "high_stock"),
    ("452", "453", "high_stock"),
    ("Stok material ukuran kecil", "Target produksi ukuran kecil", "size_stock"),
    ("ukuran kecil sekitar", "ukuran besar sekitar", "size_stock"),
    ("sekitar 50 ton", "50 ton", "size_stock"),
    ("sekitar 50 ton", "minimal 50 ton", "size_stock"),
    ("sekitar 50 ton", "sekitar 150 ton", "size_stock"),
    ("sekitar 50 ton", "sekitar 50 kg", "size_stock"),
    ("besar ke kecil", "kecil ke besar", "production_order"),
    ("Setiap mesin", "Satu mesin", "production_order"),
    ("harus memprioritaskan", "boleh memprioritaskan", "production_order"),
    ("harus memprioritaskan", "harus melakukan", "production_order"),
    ("kekurangan material", "kekurangan data", "material_shortage"),
    ("kekurangan material", "tidak kekurangan material", "material_shortage"),
    ("kekurangan material", "kelebihan material", "material_shortage"),
    ("hasil produksi polishing", "hasil produksi packing", "supervision"),
    ("Atasan sedang memantau", "Atasan tidak memantau", "supervision"),
    ("Jangan melakukan", "Boleh melakukan", "camera_prohibition"),
    ("di bawah pengawasan kamera", "", "camera_prohibition"),
    ("Jangan melakukan pelanggaran", "Jangan makan. Ada pelanggaran", "camera_prohibition"),
    ("Jangan melakukan pelanggaran", "Jangan makan dan lakukan pelanggaran", "camera_prohibition"),
])
def test_raw_candidate_cannot_borrow_evidence_from_the_other_sentence(wrong, replacement, issue):
    candidate = TARGET.replace(wrong, replacement)
    expected = "factory_inventory:" + issue
    assert expected in inventory.issues(SOURCE, candidate, "zh", "id")
    assert expected in app._factory_guard_report(SOURCE, candidate, "zh", "id").hard_issues


def test_single_reversed_direction_is_fixed_only_at_delivery():
    before = TARGET.replace("besar ke kecil", "kecil ke besar")
    assert not app._tm_bypass_integrity_ok(SOURCE, before, "zh", "id")[0]
    assert not gate.validate_translation(SOURCE, before, "zh", "id").ok
    assert app._final_delivery_guard(SOURCE, before, "zh", "id") == TARGET
    assert inventory.repair(SOURCE, TARGET, "zh", "id") == TARGET


def test_shared_sentence_does_not_allow_the_two_statuses_to_trade_places():
    source = "452拋光庫存量很高，490包裝站缺料"
    correct = "Stok di stasiun polishing 452 tinggi, sedangkan stasiun packing 490 kekurangan material."
    swapped = "Stok di stasiun packing 490 tinggi, sedangkan stasiun polishing 452 kekurangan material."
    assert not inventory.issues(source, correct, "zh", "id")
    assert inventory.issues(source, swapped, "zh", "id") == [
        "factory_inventory:high_stock", "factory_inventory:material_shortage"]
    assert inventory.repair(source, swapped, "zh", "id") == swapped
    assert inventory.issues("小尺寸庫存50噸左右",
                            "Stok tinggi, target produksi ukuran kecil sekitar 50 ton.", "zh", "id")


def test_natural_alternative_word_order_and_camera_context():
    candidate = ("Harap perhatikan stok di stasiun 452 (polishing) yang sangat tinggi. "
                 "Stok material berukuran kecil sekitar 50 ton. "
                 "Di setiap mesin, utamakan produksi dari ukuran terbesar hingga yang terkecil.\n\n"
                 "Stasiun 490 (packing) kekurangan bahan. Pimpinan terus mengawasi produktivitas polishing. "
                 "Di area yang dipantau CCTV, jangan melanggar peraturan.")
    assert not app._delivery_validation_issues(SOURCE, candidate, "zh", "id")
    assert app._final_delivery_guard(SOURCE, candidate, "zh", "id") == candidate


def test_reversed_source_changes_the_repair_and_retains_line_and_identity():
    source = "@All 各機台優先由小到大加工。\n明天開會。"
    before = "@All Di semua mesin, utamakan proses dari ukuran terbesar hingga yang terkecil.\nBesok rapat."
    after = before.replace("terbesar hingga yang terkecil", "terkecil hingga yang terbesar")
    assert inventory.repair(source, before, "zh", "id") == after
    assert inventory.issues(source, after, "zh", "id") == []
    assert inventory.repair(source, after, "zh", "id") == after


@pytest.mark.parametrize("source", [
    "不要優先從大到小生產", "各設備優先從大到小生產嗎？", "請從大到小排好工具",
    "小尺寸庫存低於50噸時通知", "工單452拋光庫存量很高", "490包裝站不缺料",
    "大尺寸先做。小尺寸庫存不少。", "主管要看監視器，請勿違規。", "不是拋光站缺料。",
])
def test_other_scopes_do_not_create_a_notice_requirement(source):
    candidate = ID_ORDER.replace("besar ke kecil", "kecil ke besar")
    assert not inventory.hints(source, "zh", "id")
    assert not inventory.issues(source, candidate, "zh", "id")
    assert inventory.repair(source, candidate, "zh", "id") == candidate
    assert not inventory.hints(SOURCE, "id", "zh")


@pytest.mark.parametrize("candidate", [
    ID_ORDER.replace("harus", "tidak boleh"),
    ID_ORDER.replace("Setiap mesin", "Mesin A"),
    ID_ORDER.replace("harus", "mungkin"),
    "Jika sudah selesai, " + ID_ORDER,
    ID_ORDER.rstrip(".") + "?",
    ID_ORDER + " Kemudian dari ukuran besar ke kecil.",
    "Dari ukuran besar ke kecil. Setiap mesin harus memprioritaskan produksi.",
])
def test_not_safe_to_edit_ambiguous_or_partial_instructions(candidate):
    before = candidate.replace("besar ke kecil", "kecil ke besar")
    assert inventory.repair(ORDER, before, "zh", "id") == before


def test_decimal_approximation_and_natural_alternate_terms():
    source = ("４５２抛光站库存量偏高，大规格库存约12.5吨。各设备优先从小到大生产。\n"
              "４９０包装站材料不足，主管正在关注抛光生产效率。监视器下禁止违规。")
    target = ("Persediaan di stasiun pemolesan 452 cukup tinggi. Persediaan material berukuran besar "
              "kurang lebih 12,5 ton. Di semua mesin, utamakan produksi dari yang kecil sampai yang besar.\n"
              "Bahan di stasiun pengemasan 490 tidak cukup. Pimpinan mengawasi efisiensi produksi "
              "pemolesan. Dilarang melanggar aturan di area yang dipantau CCTV.")
    assert len(inventory.hints(source, "zh", "id")) == 6
    assert not inventory.issues(source, target, "zh", "id")
    assert inventory.repair(source, target, "zh", "id") == target


def test_line_metadata_keeps_all_three_mixed_names_and_two_paragraphs(runtime):
    names = ("@Ana 阿佳", "@小陳 putra", "@Rio Sari 阿豪")
    prefix = " ".join(names) + " "
    message = event(prefix + SOURCE)
    message.message.mention = SimpleNamespace(mentionees=[
        SimpleNamespace(index=prefix.index(name), length=len(name), user_id=f"u{i}", type="user")
        for i, name in enumerate(names)])
    runtime.provider_result = "__MENTION_0__ __MENTION_1__ __MENTION_2__ " + TARGET
    app.handle_message(message)
    actual = delivered_text(runtime)
    assert len(runtime.generations) == len(runtime.sends) == 1
    assert prefix + TARGET in actual
    assert all(actual.count(name) == 1 for name in names)
