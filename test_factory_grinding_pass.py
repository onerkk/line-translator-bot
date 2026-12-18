"""Synthetic variants of mixed production and stock-removal notices."""
import pytest

import factory_grinding_pass as grinding


def test_independent_edits_preserve_unrelated_output_size_and_lines():
    source = ("研磨站逐漸有積料。請留意產量。\n\n"
              "18mm～32mm 的單次研磨量應合理，請別多磨一趟！")
    bad = ("Material yang menumpuk di stasiun grinding semakin banyak. Perhatikan jumlah produksi.\n\n"
           "Untuk ukuran 18mm～32mm, jumlah material yang digerinda setiap kali harus wajar; "
           "jangan menggerinda!")
    good = ("Material perlahan mulai menumpuk di stasiun grinding. Perhatikan jumlah produksi.\n\n"
            "Untuk ukuran 18mm～32mm, pengurangan ukuran pada setiap lintasan gerinda harus wajar; "
            "jangan menambah satu lintasan gerinda!")
    assert len(grinding.hints(source, "zh", "id")) == 3
    assert grinding.issues(source, bad, "zh", "id") == [
        "factory_grinding:backlog_onset", "factory_grinding:per_pass_removal",
        "factory_grinding:extra_pass",
    ]
    assert grinding.repair(source, bad, "zh-TW", "id-ID") == good
    assert grinding.repair(source, good, "zh", "id") == good
    assert not grinding.issues(source, good, "zh", "id")


@pytest.mark.parametrize("source,bad,good", [
    ("研磨慢慢有積料了。", "@All Bahan yang tertumpuk di bagian grinding makin banyak.",
     "@All Bahan perlahan mulai menumpuk di bagian grinding."),
    ("研磨開始有積料", "Jumlah material yang menumpuk di area grinding makin banyak.",
     "Material perlahan mulai menumpuk di area grinding."),
    ("研磨量別低於0.03mm", "Jumlah material yang digerinda tiap kali jangan kurang dari 0,03mm.",
     "Pengurangan ukuran pada setiap lintasan gerinda jangan kurang dari 0,03mm."),
    ("單次研磨應保持合理的研磨量", "Jumlah material yang digerinda setiap kali harus wajar.",
     "Pengurangan ukuran pada setiap lintasan gerinda harus wajar."),
    ("不要多磨一道", "Jangan digerinda.", "Jangan menambah satu lintasan gerinda."),
    ("不要多磨一次", "Lakukan satu kali penggerindaan tambahan.", "Jangan menambah satu lintasan gerinda."),
])
def test_clear_wrong_meaning(source, bad, good):
    assert grinding.repair(source, bad, "zh", "id") == good
    assert not grinding.hints(source, "id", "zh")
    assert grinding.repair(source, bad, "zh", "en") == bad


@pytest.mark.parametrize("source,good", [
    ("研磨積料越來越多", "Material yang menumpuk di stasiun grinding semakin banyak."),
    ("研磨逐漸有積料，包裝積料增加。", "Material mulai menumpuk di bagian grinding. "
     "Material yang menumpuk di bagian packing semakin banyak."),
    ("每次研磨量5噸", "Jumlah material yang digerinda setiap kali adalah 5 ton."),
    ("單次研磨量要合理", "Pengurangan ukuran setiap kali gerinda harus wajar."),
    ("不要多磨一道", "Jangan melakukan satu kali gerinda tambahan."),
    ("不要再磨了", "Jangan menggerinda."),
    ("要不要多磨一道", "Jangan menggerinda."),
    ("不要多磨一道，異常料禁止研磨。", "Jangan menambah satu lintasan gerinda. Jangan digerinda."),
    ("不要多磨一道，異常料再磨一次。", "Jangan menambah satu lintasan gerinda. Lakukan penggerindaan tambahan."),
    ("別多磨一次", "Jangan menggerinda material I99."),
    ("不要多磨一道", "Jangan digerinda. Jangan menggerinda."),
])
def test_already_correct_or_ambiguous(source, good):
    assert grinding.repair(source, good, "zh", "id") == good
    assert not grinding.issues(source, good, "zh", "id")
