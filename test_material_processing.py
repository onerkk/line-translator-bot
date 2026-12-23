"""Material feed reports and changeovers, with external transport disabled."""
import pytest

import app
import factory_chat_notice_semantics as chat
import factory_material_processing as processing
import factory_message_semantics as messages
import factory_translation_guard as guard
import translation_quality_gate as gate
from test_translation_notice_availability import clean_translation_context, delivered_text, event, runtime

REPORT = "Barang ini terlalu banyak oli, nya susah untuk di jalan kan"
REPLY = "重新清洗，先換一把料生產，不要停機等待"
STALE_REPORT = "這批料油太多了，很難跑。"
STALE_REPLY = ("Cuci ulang. Ganti dulu dengan 1 bundel material untuk diproduksi. "
               "Jangan hentikan mesin untuk menunggu.")


@pytest.mark.parametrize("source,subject", [
    (REPORT, "這批棒材"),
    ("Barang ini olinya terlalu banyak, jadi susah dijalankan.", "這批棒材"),
    ("Material itu kebanyakan oli. Sulit untuk di jalankan!", "那批棒材"),
    ("Batang ini terlalu berminyak sehingga susah di jalan kan", "這支棒材"),
    ("Oli pada batang itu terlalu banyak, susah dijalankan.", "那支棒材"),
    ("BAHAN INI TERLALU BANYAK OLI NYA\nSULIT UNTUK DIJALAN KAN", "這批棒材"),
])
def test_oil_and_feed_are_a_report_about_the_workpiece(source, subject):
    out = processing.direct(source, "id", "zh")
    assert out.startswith(subject)
    assert "油太多" in out and "容易打滑" in out and "很難順利送進機台" in out
    assert not processing.issues(source, out, "id", "zh")
    assert not app._delivery_validation_issues(source, out, "id", "zh")


@pytest.mark.parametrize("source", [
    "Mesin ini terlalu banyak oli, susah dijalankan",
    "Barang ini terlalu banyak oli, mesinnya susah dinyalakan",
    "Barang ini terlalu banyak minyak pembersih, sulit dijalankan",
    "Barang ini terlalu banyak oli mesin, susah dijalankan",
    "Barang ini susah dijalankan", "Olinya terlalu banyak, susah dijalankan",
    "Barang ini terlalu banyak oli", "Barang ini tidak terlalu banyak oli, susah dijalankan",
    "Barang ini terlalu banyak oli, masih bisa dijalankan",
    "Barang ini terlalu banyak oli, tidak bisa dijalankan",
    "Minyak pembersih habis", "Kalau " + REPORT, REPORT + "?", REPORT + ", tolong dicek",
])
def test_no_slipping_inference_from_unrelated_oil_machine_or_partial_claims(source):
    assert not processing.direct(source, "id", "zh")
    assert processing.repair(source, "原有譯文", "id", "zh") == "原有譯文"


def test_processing_and_cleaner_inventory_are_independent():
    for verb, sense in (("diproses", "加工"), ("di produksi", "生產")):
        source = "Material itu terlalu banyak oli, jadi sulit " + verb
        assert processing.direct(source, "id", "zh") == f"那批料上的油太多，很難{sense}。"
    source = REPORT + ". Minyak pembersih hampir habis."
    out = chat.direct(source, "id", "zh")
    assert out == processing.direct(REPORT, "id", "zh") + "清洗劑快用完了。"
    assert not chat.translation_issues(source, out, "id", "zh")
    assert chat.translation_issues(source, out.replace("油太多", "清洗劑太多"), "id", "zh")


def test_qualified_messages_get_context_without_dropping_the_condition():
    question = "Kenapa " + REPORT + "?"
    changeover = "確認沒問題再" + REPLY
    assert not chat.direct(question, "id", "zh")
    assert not chat.direct(changeover, "zh", "id")
    assert "打滑" in chat.build_prompt(question, "id", "zh")
    assert "different material" in chat.build_prompt(changeover, "zh", "id")
    for unrelated in (REPORT.replace("oli", "minyak pembersih"), REPORT.replace("Barang", "Mesin"),
                      "Barang ini terlalu banyak oli, susah dijalankan mesinnya"):
        assert not processing.hints(unrelated, "id", "zh")


@pytest.mark.parametrize("target", [
    STALE_REPORT, "這批棒材油太多，無法開機。", "這批棒材油太多，機台故障。",
    "這批料清洗劑太多，容易打滑，很難送入機台。",
    "這批料太油，不會打滑，很難進料。", "那批料太油，容易打滑，很難進料。",
    "這批棒材太油，容易打滑，無法進料。", "這批棒材太油，容易打滑，很難進料，請停機。",
])
def test_oil_candidate_must_keep_deixis_feed_difficulty_and_no_added_command(target):
    assert processing.issues(REPORT, target, "id", "zh")
    assert processing.repair(REPORT, target, "id", "zh") == processing.direct(REPORT, "id", "zh")


@pytest.mark.parametrize("source,original,replacement,waiting", [
    (REPLY, "material itu", "satu bundel material lain", True),
    ("這批料重洗。先換另外兩捆材料來生產。別停機等！", "batch material ini", "dua bundel material lain", True),
    ("请把那把料重新洗\n先换3把料生产\n不要停机等待", "bundel material itu", "3 bundel material lain", True),
    ("重新清洗這把料，先用另一批料生產", "bundel material ini", "satu batch material lain", False),
    ("重洗，換另一把料先生產，禁止停機等", "material itu", "satu bundel material lain", True),
    ("先換一把料生產", "", "satu bundel material lain", False),
    ("先換12捆料生產，勿停機等", "", "12 bundel material lain", True),
])
def test_original_and_replacement_have_independent_scope_and_counts(source, original, replacement, waiting):
    out = processing.direct(source, "zh", "id")
    assert ("cuci ulang" in out.lower()) == bool(original)
    if original:
        assert "cuci ulang " + original in out.lower()
        assert "Sementara itu" in out
    assert "gunakan dulu " + replacement + " untuk produksi" in out.lower()
    assert ("Jangan hentikan mesin untuk menunggu" in out) == waiting
    assert not processing.issues(source, out, "zh", "id")
    assert not app._delivery_validation_issues(source, out, "zh", "id")


@pytest.mark.parametrize("source", [
    "重新清洗", "先換一把刀生產，不要停機等待", "重新清洗，先換一把料生產，要停機等待",
    "重新清洗，先換一把料生產，不用停機等待", "不要" + REPLY, "已經" + REPLY,
    "如果有空就" + REPLY, REPLY + "？", REPLY + "，但有危險就停機", "「" + REPLY + "」",
    "重新清洗，先換一把料生產，不要停機等待下班", "重新清洗，先換一把料生產，先停機等",
])
def test_partial_changeover_never_drops_a_condition_or_changes_a_stop_order(source):
    assert not processing.direct(source, "zh", "id")
    assert processing.repair(source, "Original.", "zh", "id") == "Original."


@pytest.mark.parametrize("old,new", [
    ("Cuci ulang material itu", "Cuci ulang"), ("Cuci ulang", "Sudah dicuci ulang"),
    ("material itu", "material lain"), ("satu bundel", "dua bundel"), ("satu bundel", "satu batang"),
    ("material lain", "material itu"), ("gunakan dulu", "gunakan"), ("untuk produksi", "untuk dicuci"),
    ("Jangan hentikan", "Hentikan"), ("untuk menunggu", ""), ("Jangan hentikan", "Jangan nyalakan"),
    ("Cuci ulang", "Segera cuci ulang"), ("menunggu.", "menunggu. Jalankan mesin sekarang."),
])
def test_unsupported_actions_and_swapped_operational_roles_are_rejected(old, new):
    expected = processing.direct(REPLY, "zh", "id")
    assert old in expected
    wrong = expected.replace(old, new)
    assert processing.issues(REPLY, wrong, "zh", "id")
    assert processing.repair(REPLY, wrong, "zh", "id") == expected


@pytest.mark.parametrize("source,src,tgt,good", [
    (REPORT, "id", "zh", "這批料太油，進料時容易打滑，棒材很難通過機台。"),
    (REPLY, "zh", "id", "Cuci ulang material tersebut. Untuk sementara, pakai 1 bundel material yang lain dulu "
                        "untuk produksi. Jangan menghentikan mesin hanya untuk menunggu."),
])
def test_natural_alternatives_and_mention_boundaries(source, src, tgt, good):
    source, good = "@Zeta " + source + "🙏", "@Zeta " + good + "🙏"
    assert not processing.issues(source, good, src, tgt)
    assert processing.repair(source, good, src, tgt) == good
    assert processing.issues(source, good.replace("@Zeta", "@Delta"), src, tgt)
    assert processing.issues(source, good[:-1], src, tgt)
    assert not processing.direct(source, tgt, src)


@pytest.mark.parametrize("source,src,tgt,old", [
    (REPORT, "id", "zh", STALE_REPORT), (REPLY, "zh", "id", STALE_REPLY),
])
def test_stale_cache_and_delivery_guards_share_the_material_parse(runtime, source, src, tgt, old):
    expected = processing.direct(source, src, tgt)
    assert expected and messages.translate_source_directly(source, src, tgt) == expected
    assert chat.build_prompt(source, src, tgt)
    assert not guard.validate_translation(source, old, src, tgt).ok
    assert not gate.validate_translation(source, old, src, tgt).ok
    assert not app._tm_bypass_integrity_ok(source, old, src, tgt)[0]
    app.cache_set(source, src, tgt, old)
    assert not app.cache_get(source, src, tgt)
    assert app._final_delivery_guard(source, old, src, tgt) == expected
    assert app._tm_bypass_integrity_ok(source, expected, src, tgt)[0]
    runtime.provider_down = True
    app.handle_message(event(source))
    # LINE omits the final Chinese stop in short replies.
    assert expected.rstrip("。") in delivered_text(runtime)
    assert len(runtime.sends) == 1 and not runtime.generations
