"""Confirmed shop-floor readings and close counterexamples for posting/packing."""
import pytest

import factory_warehouse_posting as posting
from test_translation_learned_policy import database, offline_transport, public_pipeline

LANG = ("zh", "id")
REPORT = "開到兩台電腦自動入帳，移到剩六把了，看能不能再多包幾把讓帳入到七點半。"
OLD = ("Nyalakan dua komputer agar pencatatan stok berjalan otomatis. "
       "Setelah dipindahkan, tersisa enam bundel. "
       "Coba lihat apakah bisa mengemas beberapa bundel lagi agar pencatatan stok bisa sampai pukul 7.30 pagi.")
PLAN = "中班幫忙優先入異型棒，日入庫量大概 157～159"
MONITOR = "開始使用輔助入帳前，各站電腦手幫忙注意一下入庫時間跟四小時入庫量。"
REQUEST = "中班優先入異型棒，日入庫量幫忙入到172"
NOTICE = "@All " + MONITOR + "\n\n" + REQUEST
REMINDER = "入庫時間跟每四小時入庫量再幫忙注意一下"


def render(source):
    result = posting.direct(source, *LANG)
    assert result
    assert not posting.issues(source, result, *LANG)
    assert posting.repair(source, result, *LANG) == result
    return result


def test_report_keeps_two_states_then_a_request():
    assert set(posting.issues(REPORT, OLD, *LANG)) == {
        "warehouse_posting:running", "warehouse_posting:pending", "warehouse_posting:pack_until",
    }
    target = render(REPORT)
    assert target.startswith("Dua komputer sudah mencatat stok secara otomatis.")
    assert "Di sistem, hanya tersisa 6 bundel" in target
    assert "datanya masih perlu dipindahkan keluar" in target
    assert "Coba kemas beberapa bundel lagi agar pencatatan stok di sistem" in target
    assert target.endswith("terus berjalan sampai pukul 7.30.")
    assert posting.repair(REPORT, OLD, *LANG) == target
    assert len(posting.hints(REPORT, *LANG)) == 3


@pytest.mark.parametrize("source, count, remaining, more, time", [
    ("已經開了三台電腦在自動入帳，目前移到只剩五捆，看看可不可以再多包2捆，讓系統持續入帳到8:15。",
     "Tiga", 5, "2", "8.15"),
    ("兩台電腦已在自動入帳，系統裡只剩 6 捆待移出，嘗試再多包幾捆讓系統入帳持續到 7:30.",
     "Dua", 6, "beberapa", "7.30"),
    ("开到４台电脑自动入账 移到剩十二把了 看能不能再包几把让账入到十九点四十五分",
     "4", 12, "beberapa", "19.45"),
    ("一臺電腦正在自動入帳。移到剩1把了。請多包三捆讓系統入帳到晚上八點半",
     "Satu", 1, "3", "8.30 malam"),
    ("已開2台電腦自動入帳\n移到剩11捆了\n可不可以多包5把讓帳入到早上六點",
     "2", 11, "5", "6.00 pagi"),
])
def test_changed_slots_keep_distinct_roles(source, count, remaining, more, time):
    target = render(source)
    assert target.startswith(f"{count} komputer sudah")
    assert f"tersisa {remaining} bundel" in target
    assert f"kemas {more} bundel lagi" in target
    assert target.endswith(f"sampai pukul {time}.")


@pytest.mark.parametrize("before,after,kind", [
    ("Dua komputer sudah", "Nyalakan dua komputer untuk", "running"),
    ("Dua komputer sudah", "Tiga komputer sudah", "running"),
    ("dipindahkan keluar", "dipindahkan masuk", "pending"),
    ("6 bundel", "7 bundel", "pending"),
    ("masih perlu dipindahkan", "sudah dipindahkan", "pending"),
    ("Coba kemas", "Wajib kemas", "pack_until"),
    ("beberapa bundel", "6 bundel", "pack_until"),
    ("7.30", "7.30 pagi", "pack_until"),
    ("7.30", "7.30 malam", "pack_until"),
    ("7.30", "19.30", "pack_until"),
    ("7.30", "7.35", "pack_until"),
    ("sampai pukul", "mulai pukul", "pack_until"),
])
def test_wrong_role_or_time_is_detected_in_its_own_clause(before, after, kind):
    target = render(REPORT)
    wrong = target.replace(before, after)
    assert posting.issues(REPORT, wrong, *LANG) == ["warehouse_posting:" + kind]
    assert posting.repair(REPORT, wrong, *LANG) == target


def test_valid_rewording_and_numeric_spellings_survive():
    alt = ("Pencatatan stok otomatis sudah berjalan di 2 komputer. "
           "Di sistem tinggal enam bundel yang datanya belum dikeluarkan. "
           "Coba kemas beberapa bundel tambahan supaya pencatatan di sistem tetap berjalan hingga jam 07:30.")
    assert not posting.issues(REPORT, alt, *LANG)
    assert posting.repair(REPORT, alt, *LANG) == alt


@pytest.mark.parametrize("before,after,kind", [
    ("sudah mencatat", "sudah berhenti mencatat", "running"),
    ("sudah mencatat", "sudah selesai mencatat", "running"),
    ("sudah mencatat", "sudah gagal mencatat", "running"),
    ("masih perlu", "tidak akan", "pending"),
    ("masih perlu", "belum perlu", "pending"),
    ("masih perlu", "bukan untuk", "pending"),
    ("masih perlu", "tidak harus", "pending"),
    ("dipindahkan keluar", "dipindahkan keluar dari gudang", "pending"),
    ("dipindahkan keluar", "dipindahkan keluar dari area gudang", "pending"),
    ("dipindahkan keluar", "dikeluarkan dari rak", "pending"),
])
def test_status_is_neither_stopped_nor_physical_motion(before, after, kind):
    source = "開到兩台電腦自動入帳，移到剩六把了"
    expected = render(source)
    bad = expected.replace(before, after)
    assert posting.issues(source, bad, *LANG) == ["warehouse_posting:" + kind]
    assert posting.repair(source, bad, *LANG) == expected


@pytest.mark.parametrize("state", ["正在開", "目前正在啟用", "在開", "現在正在開啟"])
def test_startup_in_progress_does_not_mean_already_posting(state):
    source = state + "兩台電腦自動入帳，移到剩六把了。"
    assert not posting.direct(source, *LANG)
    assert not posting.hints(source, *LANG)
    assert posting.repair(source, OLD, *LANG) == OLD
    assert "sudah mencatat" in render("兩台電腦正在自動入帳。")
    assert "sudah mencatat" in render("現在開到兩台電腦自動入帳，移到剩六把了。")


@pytest.mark.parametrize("start", ["請開", "幫忙開到", "麻煩先開啟", "先開"])
def test_explicit_start_is_an_order_even_with_same_equipment(start):
    source = start + "兩台電腦自動入帳。"
    target = render(source)
    assert "nyalakan dua komputer" in target and "sudah" not in target
    assert posting.issues(source, "Dua komputer sudah mencatat stok secara otomatis.", *LANG)


@pytest.mark.parametrize("source,shift,amount", [
    (PLAN, "tengah", "157–159"),
    ("早班，請先入異型棒。今天入庫量約145至149噸。", "pagi", "145–149"),
    ("小夜班麻煩異型棒優先入 當天總入庫量抓160-164", "sore", "160–164"),
    ("请夜班帮忙优先包装异型棒，今日入库量大约155吨", "malam", "155"),
])
def test_shift_packing_is_distinct_from_the_day_total(source, shift, amount):
    target = render(source)
    task, total = target.split(". ", 1)
    assert task == f"Shift {shift}, tolong prioritaskan pengemasan batang profil khusus"
    assert f"total pemasukan gudang hari ini sekitar {amount} ton" in total
    assert "shift" not in total.lower() and "per hari" not in total
    assert "801" not in target and "490" not in target


@pytest.mark.parametrize("before,after", [
    ("Shift tengah", "Shift pagi"), ("pengemasan", "pencatatan masuk gudang"),
    ("prioritaskan", "tunda"), ("hari ini", "per hari"), ("hari ini", "shift tengah hari ini"),
    ("157–159", "159–157"), ("159 ton", "159"), ("sekitar", "minimal"),
])
def test_priority_action_and_tonnage_cannot_borrow_a_different_scope(before, after):
    target = render(PLAN)
    wrong = target.replace(before, after)
    assert posting.issues(PLAN, wrong, *LANG)
    assert posting.repair(PLAN, wrong, *LANG) == target


@pytest.mark.parametrize("replacement", [
    "bukan sekitar", "tidak sekitar", "tidak boleh lebih dari sekitar", "maksimal sekitar",
    "paling banyak sekitar", "minimal sekitar", "batas atasnya sekitar", "untuk shift tengah sekitar",
    "sekitar 157–159 ton per shift, bukan", "dibatasi sekitar", "kuota shift tengah sekitar",
])
def test_approximate_day_total_is_not_a_limit_or_a_denial(replacement):
    target = render(PLAN)
    wrong = target.replace("sekitar", replacement)
    assert posting.issues(PLAN, wrong, *LANG) == ["warehouse_posting:day_total"]
    assert posting.repair(PLAN, wrong, *LANG) == target


@pytest.mark.parametrize("prefix", ["Untuk shift tengah, ", "Maksimal, ", "Bukan, "])
def test_qualifying_phrase_before_comma_belongs_to_day_total(prefix):
    target = render(PLAN)
    wrong = target.replace("Usahakan ", prefix)
    assert posting.issues(PLAN, wrong, *LANG) == ["warehouse_posting:day_total"]
    alt = target.replace("Usahakan ", "Untuk semua shift, ")
    assert not posting.issues(PLAN, alt, *LANG)


def test_monitoring_window_ends_before_tool_use_and_is_separate_from_day_target():
    target = render(NOTICE)
    reminder, plan = target.split("\n\n")
    assert reminder.startswith("@All Sebelum mulai menggunakan alat bantu pengemasan ")
    assert "untuk mencatat stok di sistem" in reminder
    assert "operator komputer di setiap stasiun" in reminder
    assert "waktu pencatatan masuk gudang" in reminder
    assert "tonase yang tercatat masuk gudang setiap empat jam" in reminder
    assert "otomatis" not in reminder and "172" not in reminder
    assert plan.startswith("Shift tengah, tolong prioritaskan pengemasan batang profil khusus.")
    assert plan.endswith("total pemasukan gudang hari ini untuk semua shift mencapai 172 ton.")
    assert "sekitar" not in plan and "jam" not in plan
    assert len(posting.hints(NOTICE, *LANG)) == 3


@pytest.mark.parametrize("source,interval,shift,amount", [
    ("@Dedi 在使用輔助入帳之前每一站的電腦操作員請留意入庫時間與每兩小時的入庫量。\n"
     "小夜班麻煩異型棒優先入 今天總入庫量請入到１８３噸。", "dua", "sore", "183"),
    ("@All： 启用辅助入账前，各站电脑手，请注意每4小时入库量和入库时间。\n\n"
     "早班请优先包装异型棒，今日入库量帮忙达到168吨", "4", "pagi", "168"),
    ("@(阿明) @Dedi 開始使用包裝輔助工具協助系統入帳前，請各站電腦手注意入庫時間及每隔六小時入庫量。\r\n\r\n"
     "夜班先包異型棒。當天入庫量入至154。", "enam", "malam", "154"),
])
def test_monitoring_and_one_day_targets_have_independent_slots(source, interval, shift, amount):
    result = render(source + " 🙏")
    assert result.startswith(source[:source.index(" ", source.rindex("@")) + 1])
    assert f"setiap {interval} jam." in result
    sep = "\r\n\r\n" if "\r" in source else "\n\n" if "\n\n" in source else "\n"
    assert f"{sep}Shift {shift}," in result
    assert result.endswith(f"untuk semua shift mencapai {amount} ton. 🙏")


@pytest.mark.parametrize("old,new,kind", [
    ("@All ", "@All dan ", "mention_as_actor"),
    ("Sebelum mulai", "Setelah mulai", "entry_monitor"),
    ("Sebelum mulai menggunakan", "Mulai gunakan", "entry_monitor"),
    ("alat bantu pengemasan", "alat bantu akuntansi", "entry_monitor"),
    ("mencatat stok di sistem", "mencatat stok secara otomatis", "entry_monitor"),
    ("operator komputer", "komputer", "entry_monitor"),
    ("setiap stasiun", "stasiun ini", "entry_monitor"),
    ("memperhatikan", "mengabaikan", "entry_monitor"),
    ("waktu pencatatan", "waktu kedatangan barang", "entry_monitor"),
    ("setiap empat jam", "selama empat jam", "entry_monitor"),
    ("setiap empat jam", "setiap dua jam", "entry_monitor"),
    ("setiap empat jam", "pukul empat", "entry_monitor"),
    ("tonase", "jumlah data", "entry_monitor"),
    ("pengemasan batang", "pencatatan batang", "packing_priority"),
    ("pengemasan batang", "pencatatan data pengemasan batang", "packing_priority"),
    ("mencapai", "sudah mencapai", "day_total"),
    ("mencapai", "mencapai sekitar", "day_total"),
    ("mencapai", "mencapai maksimal", "day_total"),
    ("untuk semua shift", "untuk shift tengah", "day_total"),
    ("hari ini", "per hari", "day_total"),
    ("172 ton", "172 ton setiap empat jam", "day_total"),
    ("172 ton", "172 ton per stasiun", "day_total"),
    ("172 ton", "172 ton untuk batang profil khusus", "day_total"),
    ("172 ton", "169 hingga 172 ton", "day_total"),
    ("172 ton", "172 bundel", "day_total"),
    ("172 ton", "171 ton", "day_total"),
])
def test_notice_rejects_wrong_actor_timing_action_and_period(old, new, kind):
    target = render(NOTICE)
    wrong = target.replace(old, new)
    assert posting.issues(NOTICE, wrong, *LANG) == ["warehouse_posting:" + kind]
    assert posting.repair(NOTICE, wrong, *LANG) == target


def test_operator_reminder_and_approximate_goal_are_composable():
    source = MONITOR.split("，")[1] + "\n\n" + PLAN
    result = render(source)
    assert result.startswith("Para operator komputer di setiap stasiun")
    assert "alat bantu" not in result and "sekitar 157–159 ton" in result
    alt = result.replace("setiap empat jam", "per 4 jam").replace("di setiap stasiun", "di tiap stasiun")
    assert not posting.issues(source, alt, *LANG)
    assert posting.repair(source, alt, *LANG) == alt
    assert "sekitar 158 ton" in render("中班先入異型棒，日入庫量幫忙入到大概158")
    assert "mencapai 162 ton" in render("日入庫量請入到162噸")


@pytest.mark.parametrize("source,interval", [
    (REMINDER, "empat"),
    ("每三小時的入庫量與入庫時間，請再留意。", "tiga"),
    ("请注意入库时间和每6小时入库量", "6"),
    ("麻煩再注意一下每兩小時入庫量、入庫時間", "dua"),
])
def test_reminders_do_not_invent_an_operator_or_a_tool(source, interval):
    target = render(source)
    assert target == ("Tolong perhatikan waktu pencatatan masuk gudang dan tonase yang tercatat "
                      f"masuk gudang setiap {interval} jam.")
    for wrong in (target.replace("Tolong", "Operator komputer di setiap stasiun, tolong"),
                  target.replace("Tolong", "Sebelum mulai menggunakan alat bantu pengemasan, tolong"),
                  target.replace("waktu pencatatan", "waktu"),
                  target.replace("setiap", "selama")):
        assert posting.issues(source, wrong, *LANG) == ["warehouse_posting:entry_monitor"]
        assert posting.repair(source, wrong, *LANG) == target


@pytest.mark.parametrize("source", [
    MONITOR.replace("前", "後"), MONITOR.replace("使用輔助入帳", "使用自動入帳"),
    MONITOR.replace("各站", "三站"), MONITOR.replace("電腦手", "電腦"),
    MONITOR.replace("注意一下", "不用注意"), MONITOR.replace("四小時", "四小時內"),
    MONITOR.replace("跟四小時入庫量", ""), MONITOR.replace("入庫時間跟", ""),
    REQUEST.replace("日入庫量", "每日入庫量"), REQUEST.replace("日入庫量", "中班入庫量"),
    REQUEST.replace("入到", "入到至少"), REQUEST + "件", REQUEST + "嗎？",
    "今天入庫量達到172噸。", "日入庫量已入到172噸。",
    "入庫時間跟每四小時入庫量", "請注意入庫時間跟每四小時入庫量再幫忙注意一下",
    "請注意入庫時間跟過去四小時入庫量", "入庫時間跟每四小時入庫量不用注意",
    NOTICE + "，另有通知再回報。", "如果" + MONITOR + REQUEST,
])
def test_unknown_or_changed_scope_never_authorizes_a_partial_rewrite(source):
    assert not posting.direct(source, *LANG)
    assert posting.repair(source, OLD, *LANG) == OLD


@pytest.mark.parametrize("source", [
    "開到兩台電腦自動入帳", "請不要開兩台電腦自動入帳。", "兩台電腦自動入帳了嗎？",
    "如果開到兩台電腦自動入帳，移到剩六把了。",
    "倉庫裡的材料移到剩六把了。", "請把系統裡剩的兩捆移出。",
    "中班幫忙優先入異型棒", "中班幫忙優先入異型棒，月底入庫量大概3000噸",
    "中班幫忙優先入異型棒，日入庫量大概157～159捆", "中班幫忙優先入異型棒，每日入庫量大概157～159",
    "中班幫忙優先入異型棒，日入庫量大概15 7～159", "中班幫忙優先入異型棒，日入庫量大概157～159？",
    "中班幫忙優先入庫異型棒，日入庫量大概157～159", "中班幫忙優先入帳異型棒，日入庫量大概157～159",
    "中班幫忙優先入19噸，日入庫量大概157～159", "中班幫忙優先把異型棒搬入倉庫，日入庫量大概157～159",
    "請多包三捆讓系統入帳到25:15", "請多包三捆讓系統入帳到12:61", "請多包三捆讓系統入帳到七點半前",
])
def test_do_not_force_ambiguous_or_different_actions(source):
    assert not posting.direct(source, *LANG)
    assert not posting.hints(source, *LANG)
    assert not posting.issues(source, OLD, *LANG)
    assert posting.repair(source, OLD, *LANG) == OLD


def test_unrecognized_clause_prevents_replacement_but_keeps_advice():
    source = REPORT + "移完記得回報。"
    candidate = OLD + " Ingat laporkan setelah selesai."
    assert not posting.direct(source, *LANG)
    assert posting.hints(source, *LANG)
    assert posting.issues(source, candidate, *LANG)
    assert posting.repair(source, candidate, *LANG) == candidate


@pytest.mark.parametrize("prefix", ["@All ", "@(阿明) @Dedi ", "__MENTION_1__ ", "@All： "])
def test_mentions_and_emoji_stay_outside_grammar(prefix):
    assert render(prefix + REPORT + " 🙏") == prefix + render(REPORT) + " 🙏"


def test_other_language_pairs_are_inactive():
    for pair in (("id", "zh"), ("zh", "en")):
        assert not posting.direct(REPORT, *pair)
        assert not posting.hints(REPORT, *pair)
        assert not posting.issues(REPORT, OLD, *pair)
        assert posting.repair(REPORT, OLD, *pair) == OLD


@pytest.mark.parametrize("source", [
    REPORT, PLAN, NOTICE, REMINDER, "@All " + MONITOR + "\n\n" + PLAN,
    "@Dedi " + MONITOR.replace("四小時", "每6小時") + "\n" + REQUEST.replace("172", "169噸") + " 🙏",
    "@Dedi 開到三台電腦自動入帳，移到剩8捆了，看看能不能再多包2把讓帳入到8:45。",
    "@Budi 四台電腦已在自動入帳，系統裡只剩12捆待移出，嘗試再多包幾捆讓系統入帳持續到19:05。 🙏",
    "@Dedi 開到4台電腦自動入帳，移到剩3把了，看能不能再多包4捆讓帳入到7:30。",
    "@Dedi 中班幫忙先入異型棒，日入庫量大概152至155噸。 🙏",
])
def test_complete_public_delivery_without_provider_or_exact_correction(source, public_pipeline, monkeypatch):
    import ai_provider
    app = public_pipeline
    monkeypatch.setattr(ai_provider, "_dispatch_provider", lambda *_a, **_k: pytest.fail("unexpected generation"))
    assert app.factory_translation_guard_module.exact_verified_target(source, *LANG) is None
    expected = render(source)
    delivered = app.translate(source, *LANG)
    # The public glossary normalizes "Shift" after a leading mention.
    assert delivered.casefold() == expected.casefold()
    assert not posting.issues(source, delivered, *LANG)
    assert not app._delivery_validation_issues(source, delivered, *LANG)
