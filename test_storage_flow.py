"""Anonymous storage and packing turns. The two location roles are not interchangeable."""
import json
from pathlib import Path

import pytest

from factory_storage_flow import capacity_report, direct, hints, issues, repair


_REPORT = "@測試員（班長） EH71不能放了。我放到EH70"
_DONE = "@測試員（班長） EH71 sudah penuh. Saya sudah menaruhnya di EH70."
_OLD = "@測試員（班長） EH71 sudah tidak bisa ditaruh lagi. Saya taruh di EH70."
_ROUTE = "@測試員 削皮有料可以分流給圓棒"
_AVAILABLE = ("@測試員 Di stasiun packing peeling masih ada material yang belum dikemas. "
              "Sebagian bisa dialihkan ke stasiun packing batang bulat untuk dikemas di sana.")


@pytest.mark.parametrize("source,bad,expected", [
    (_REPORT, _OLD, _DONE),
    (_ROUTE, "@測試員 Ada bahan untuk dikupas, bisa dialihkan ke batang bulat.", _AVAILABLE),
])
def test_original_candidate_remains_invalid_while_the_local_result_is_stable(source, bad, expected):
    assert issues(source, bad, "zh", "id")
    assert direct(source, "zh-TW", "id-ID") == expected
    assert repair(source, bad, "zh", "id") == expected
    assert not issues(source, expected, "zh", "id")
    assert repair(source, expected, "zh", "id") == expected
    prompt = " ".join(hints(source, "zh", "id"))
    assert expected.split(" ", 1)[1].rstrip(".") in prompt and "@測試員" not in prompt


def test_every_catalog_location_can_have_either_role_without_a_customer_lookup():
    codes = set()
    for filename in ("storage_data.json", "storage_reference.json"):
        customers = json.loads(Path(__file__).with_name(filename).read_text(encoding="utf-8"))
        for entries in customers.values():
            for _, area in entries:
                codes.update(area.split("、"))
    ordered = sorted(codes)
    assert {"EC", "EG", "EH", "EI"}.issubset({code[:2] for code in codes})
    for full, destination in zip(ordered, ordered[1:] + ordered[:1]):
        source = f"{full}放不下了，我改放到{destination}了"
        target = direct(source, "zh", "id")
        assert target == f"{full} sudah penuh. Saya sudah menaruhnya di {destination}."
        assert not issues(source, target, "zh", "id")


@pytest.mark.parametrize("prefix", ["", "@測試員 ", "@測試員（班長） ", "@All  ", "__MENTION_1__ "])
@pytest.mark.parametrize("report", [
    "EH71不能放了。我放到EH70", "EH71不能再放了， 我已經改放在 EH70",
    "EH71放不下了\n我放到EH70了", "EH71滿了，我已放在EH70",
])
def test_boundaries_keep_mentions_and_emoji_outside_the_report(prefix, report):
    source = prefix + report + "！ 👍"
    result = direct(source, "zh", "id")
    assert capacity_report(source)
    assert result == prefix + "EH71 sudah penuh. Saya sudah menaruhnya di EH70! 👍"
    assert not issues(source, result, "zh", "id")
    assert issues(source, result[:-1], "zh", "id")


@pytest.mark.parametrize("candidate", [
    "EH71 sudah penuh. Saya sudah taruh barangnya di EH70.",
    "Area EH71 sudah penuh, jadi barangnya sudah saya letakkan di area EH70.",
    "Di EH71 sudah tidak ada tempat lagi. Saya telah menaruhnya di EH70.",
    "Tidak ada ruang kosong lagi di EH71. Sudah saya taruh di EH70.",
    "Karena EH71 sudah penuh, saya sudah meletakkannya di EH70.",
])
def test_preserve_equivalent_capacity_and_completed_placement(candidate):
    source = "EH71沒位子了，所以我把它放到EH70"
    assert not issues(source, candidate, "zh", "id")
    assert repair(source, candidate, "zh", "id") == candidate


@pytest.mark.parametrize("candidate", [
    "EH70 sudah penuh. Saya sudah menaruhnya di EH71.",
    "EH71 tidak boleh dipakai. Saya sudah menaruhnya di EH70.",
    "EH71 belum penuh. Saya sudah menaruhnya di EH70.",
    "Material EH71 sudah penuh. Saya sudah menaruhnya di EH70.",
    "EH71 sudah penuh. Saya taruh di EH70.",
    "EH71 sudah penuh. Saya akan menaruhnya di EH70.",
    "EH71 sudah penuh. Dia sudah menaruhnya di EH70.",
    "EH71 sudah penuh. Saya sudah menaruh EH70 di sana.",
    "EH71 sudah penuh. Saya sudah menaruhnya dari EH70.",
    "EH71 sudah penuh. Saya sudah menaruhnya di EH70-1.",
    "EH71 sudah penuh. Saya sudah menaruhnya di EH70?",
    "EH71 sudah penuh. Saya sudah menaruhnya di EH70 atau EI25.",
])
def test_both_roles_and_completed_action_are_mandatory(candidate):
    bad = "@測試員（班長） " + candidate
    assert issues(_REPORT, bad, "zh", "id")
    assert repair(_REPORT, bad, "zh", "id") == _DONE


@pytest.mark.parametrize("source,target", [
    ("儲區EG14已經放滿了", "EG14 sudah penuh."),
    ("ＥＣ４０沒有空間了，所以我已把料放到ＥＩ２５", "ＥＣ４０ sudah penuh, jadi saya sudah menaruh materialnya di ＥＩ２５."),
    ("库位eg33放不下了，我已经把棒材放在eh70", "eg33 sudah penuh. Saya sudah menaruh batangnya di eh70."),
])
def test_explicit_objects_and_original_identifier_glyphs_survive(source, target):
    assert capacity_report(source)
    assert direct(source, "zh", "id") == target
    assert not issues(source, target, "zh", "id")


@pytest.mark.parametrize("source", [
    "EH71不能放了", "EH71禁止放料。我放到EH70", "EH71不得再放，我改放到EH70",
    "EH71不可以放了。我放到EH70", "EH71不能放這批料，我放到EH70", "EH71不能放了。我會放到EH70",
    "EH71不能放了。我等一下放到EH70", "EH71滿了，我還沒放到EH70", "EH71滿了，我要放到EH70",
    "EH71滿了，請改放EH70", "EH71不能放了。我放到EH70嗎？", "如果EH71滿了，我放到EH70",
    "EH71滿了，我放到EH71", "EH71滿了，我放到EH70。不要再搬", "EH71滿了嗎？", "工單EH71滿了",
    "EH710滿了，我放到EH70", "EH7 1滿了，我放到EH70", "EH71滿了，我放到EH70-A", "I15滿了，我放到I16",
    "「EH71不能放了。我放到EH70」是什麼意思", "好，集中一個角落放到EH70", "不要集中一個角落放",
    "削皮有料可以分流給圓棒嗎", "如果削皮有料可以分流給圓棒", "削皮沒有料可以分流給圓棒",
    "削皮有料不可以分流給圓棒", "削皮有料已經分流給圓棒", "削皮有料可以分流給圓棒，注意品質",
    "削皮加工站有料可以分流給圓棒", "削皮股有料可以分流給圓棒", "削皮棒有料可以分流給圓棒",
    "圓棒拋光有料可以分流給削皮", "削皮有料可以分流給削皮站", "削皮有料可以分流給圓棒加工",
    "削皮有料可以全部分流給圓棒", "削皮有料可以分流三捆給圓棒", "切斷後全部分流包裝",
])
def test_no_guess_when_a_slot_is_uncertain_or_additional_content_remains(source):
    assert not direct(source, "zh", "id")
    assert not capacity_report(source)
    assert not hints(source, "zh", "id")
    assert not issues(source, _OLD, "zh", "id")
    assert repair(source, _OLD, "zh", "id") == _OLD


@pytest.mark.parametrize("candidate", [
    "Baik, kumpulkan di satu sudut.", "Oke, taruh semuanya di satu pojok.",
    "Baik, letakkan semuanya di satu sudut.", "Baik, dikumpulkan di sudut yang sama.",
])
def test_corner_reply_keeps_natural_wording_and_never_guesses_a_storage_area(candidate):
    source = "好，集中一個角落放"
    assert direct(source, "zh", "id") == "Baik, kumpulkan di satu sudut."
    assert not issues(source, candidate, "zh", "id")
    assert repair(source, candidate, "zh", "id") == candidate
    for bad in ("Baik, kumpulkan di satu sudut EH70.", "Baik, taruh terpisah di dua sudut."):
        assert issues(source, bad, "zh", "id")
        assert repair(source, bad, "zh", "id") == direct(source, "zh", "id")


@pytest.mark.parametrize("source,origin,dest,optional", [
    ("削皮包裝站還有待包裝的料，分流給圓形包裝站包裝", "peeling", "batang bulat", False),
    ("剝皮站還有物料，請幫忙分流到圓型站", "peeling", "batang bulat", False),
    ("圓型包裝站有待包裝材料，可以分流一部分給異型包裝站", "batang bulat", "barang bentuk khusus", True),
    ("异型那边有料可以分流给削皮", "barang bentuk khusus", "peeling", True),
    ("圓棒有料可以分流給削皮包裝站", "batang bulat", "peeling", True),
])
def test_dispatch_binds_packing_stations_direction_and_modality(source, origin, dest, optional):
    target = direct(source, "zh", "id")
    assert target.startswith(f"Di stasiun packing {origin} masih ada material yang belum dikemas.")
    assert ("Sebagian bisa dialihkan" if optional else "Tolong alihkan sebagian") in target
    assert target.endswith(f"ke stasiun packing {dest} untuk dikemas di sana.")
    assert not issues(source, target, "zh", "id")
    assert not capacity_report(source)


@pytest.mark.parametrize("old,new", [
    ("stasiun packing peeling", "mesin peeling"), ("stasiun packing peeling", "Bagian Peeling"),
    ("stasiun packing batang bulat", "batang bulat"), ("stasiun packing peeling", "stasiun packing batang bulat"),
    ("ke stasiun", "dari stasiun"), ("masih ada", "tidak ada"), ("belum dikemas", "sudah dikemas"),
    ("belum dikemas", "belum dikupas"), ("untuk dikemas di sana", "untuk dipoles"),
    ("Sebagian bisa dialihkan", "Tolong alihkan sebagian"), ("bisa dialihkan", "tidak bisa dialihkan"),
    ("bisa dialihkan", "sudah dialihkan"), ("Sebagian", "Semuanya"), ("Sebagian", "Seluruhnya"),
])
def test_a_movement_word_or_station_name_cannot_hide_a_changed_fact(old, new):
    bad = _AVAILABLE.replace(old, new)
    assert issues(_ROUTE, bad, "zh", "id")
    assert repair(_ROUTE, bad, "zh", "id") == _AVAILABLE


def test_equivalent_route_and_mention_are_unchanged():
    good = ("@測試員 Masih ada bahan yang menunggu untuk dikemas di stasiun pengemasan peeling. "
            "Sebagiannya dapat dipindahkan untuk dikemas di stasiun pengemasan batang bulat.")
    assert not issues(_ROUTE, good, "zh", "id")
    assert repair(_ROUTE, good, "zh", "id") == good


@pytest.mark.parametrize("src,tgt", [("zh", "en"), ("id", "zh"), ("en", "id")])
def test_language_scope(src, tgt):
    assert not direct(_REPORT, src, tgt)
    assert not hints(_REPORT, src, tgt)
    assert not issues(_REPORT, _OLD, src, tgt)
    assert repair(_REPORT, _OLD, src, tgt) == _OLD
