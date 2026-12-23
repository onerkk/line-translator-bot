"""Source roles must survive LINE framing, old translations and mixed reports."""
from types import SimpleNamespace

import pytest

import active_learning as learning
import app
import factory_chat_notice_semantics as chat
import factory_message_semantics as messages
import factory_quantity_semantics as quantities
import factory_semantic_audit as audit
import factory_translation_guard as guard
import translation_quality_gate as gate
from test_translation_notice_availability import clean_translation_context, delivered_text, event, runtime
from translation_mentions import split_message

PLAN = "中班幫忙優先入異型棒，日入庫量大概157～159"
DISCIPLINE = "主管沒下班前注意一下工作紀律⋯玩手機跟睡覺不屬於跟上面談判的合理休息。"
LOCATION = "EH71不能放了。我放到EH70"
ROUTE = "削皮有料可以分流給圓棒"
POSTING = "開到兩台電腦自動入帳，移到剩六把了，看能不能再多包幾把讓帳入到七點半。"
UNIFORM = "新制服需要更換的話上班記得帶過來，0800～0900可以去廠務更換或登記尺寸，明天12/24截止"
OIL = "Minyak pembersih habis"
CLEAN = "Tidak dibersihkan"

WRONG = [
    (PLAN, "Shift tengah, bantu prioritaskan pencatatan pemasukan batang profil khusus ke gudang. "
           "Jumlah pemasukan gudang per hari sekitar 157～159 ton."),
    (DISCIPLINE, "Sebelum pulang, para atasan harap memperhatikan disiplin kerja. Bermain ponsel dan tidur "
                 "bukanlah waktu istirahat yang wajar untuk dinegosiasikan dengan atasan."),
    (LOCATION, "EH71 sudah tidak bisa ditaruh lagi. Saya taruh di EH70."),
    (ROUTE, "Di stasiun peeling ada material yang bisa dialihkan ke bagian batang bulat."),
    (POSTING, "Nyalakan dua komputer agar pencatatan stok berjalan otomatis. Setelah dipindahkan, tersisa enam bundel. "
              "Coba lihat apakah bisa mengemas beberapa bundel lagi agar pencatatan stok bisa sampai pukul 7.30 pagi."),
    (UNIFORM, "Jika perlu menukar seragam baru, ingat bawa ke tempat kerja. Pukul 0800～0900 bisa ke Bagian Umum "
              "Pabrik untuk menukar atau mencatat ukuran. Batas akhirnya besok, 12/24."),
    ("沒拍到裡面", "Tolong foto ulang bagian luarnya."),
    (OIL, "清洗用油用完了。"), (CLEAN, "未清洗"), ("等等處理", "Nanti tidak akan ditangani."),
]


@pytest.mark.parametrize("source,bad", WRONG)
def test_stale_translation_cannot_reenter_memory_or_learning(runtime, source, bad):
    src, tgt = ("id", "zh") if source in (OIL, CLEAN) else ("zh", "id")
    expected = messages.translate_source_directly(source, src, tgt)
    assert expected and chat.build_prompt(source, src, tgt)
    assert not gate.validate_translation(source, bad, src, tgt).ok
    assert not guard.validate_translation(source, bad, src, tgt).ok
    assert not learning.validate_correction(source, bad, src, tgt)["ok"]
    assert not app._tm_bypass_integrity_ok(source, bad, src, tgt)[0]
    app.cache_set(source, src, tgt, bad)
    assert not app.cache_get(source, src, tgt)
    assert app._final_delivery_guard(source, bad, src, tgt) == expected
    assert not app._delivery_validation_issues(source, expected, src, tgt)
    assert app._tm_bypass_integrity_ok(source, expected, src, tgt)[0]
    assert app._final_delivery_guard(source, expected, src, tgt) == expected


@pytest.mark.parametrize("prefix,source,visible", [
    ("@Rina ", PLAN, "pengemasan batang profil khusus"),
    ("@All ", DISCIPLINE, "Selama atasan belum pulang"),
    ("@小陳（班長） ", LOCATION, "EH71 sudah penuh. Saya sudah menaruhnya di EH70"),
    ("", "好，集中一個角落放", "kumpulkan di satu sudut"),
    ("@小周 ", ROUTE, "ke stasiun packing batang bulat untuk dikemas"),
    ("@小王 Bima ", "沒拍到裡面", "Bagian dalamnya tidak terlihat di foto"),
    ("", POSTING, "hanya tersisa 6 bundel"),
    ("", UNIFORM, "Bagian Umum Pabrik untuk menukar seragam atau mendaftarkan ukuran"),
    ("", CLEAN, "沒有清理"), ("", OIL, "清洗劑用完了"), ("", "等等處理", "Nanti akan ditangani"),
])
def test_line_delivery_without_external_requests(runtime, prefix, source, visible):
    request = event(prefix + source)
    if prefix:
        name = prefix.strip()
        request.message.mention = SimpleNamespace(mentionees=[SimpleNamespace(
            index=0, length=len(name.encode("utf-16-le")) // 2,
            type="all" if name == "@All" else "user", user_id=None if name == "@All" else "worker")])
    runtime.provider_down = True
    app.handle_message(request)
    value = delivered_text(runtime)
    assert len(runtime.sends) == 1 and not runtime.generations
    assert visible.lower() in value.lower()
    assert not prefix or value.count(prefix.strip()) == 1
    assert "__MENTION" not in value


@pytest.mark.parametrize("source,target", [
    ("Minyak pembersih sudah habis", "清洗劑用完了。"), ("Minyak pembersih hampir habis", "清洗劑快用完了。"),
    ("Cairan pembersih belum habis", "清洗劑還沒用完。"), ("Stok minyak pembersih tinggal sedikit!", "清洗劑只剩一點了！"),
    ("Belum dibersihkan", "還沒清理。"), ("Sudah dibersihkan", "已經清理過了。"),
    ("Tidak dicuci", "沒有清洗。"), ("Jangan dicuci!", "不要清洗！"), ("Tidak perlu dibersihkan", "不用清理。"),
    ("@Dedi Cairan pembersih habis🙏", "@Dedi 清洗劑用完了。🙏"),
])
def test_consumable_and_cleaning_state(source, target):
    assert messages.translate_source_directly(source, "id", "zh") == target
    assert not app._delivery_validation_issues(source, target, "id", "zh")


@pytest.mark.parametrize("text", ["清洗劑還沒完全用完。", "清洗劑差不多用完了。", "清洗劑快用完了。",
                                 "清洗油用完了。", "清洗劑用完了。請去買。"])
def test_contradictory_or_unsupported_product_status(text):
    assert chat.translation_issues(OIL, text, "id", "zh")
    assert chat.canonicalize(OIL, text, "id", "zh") == "清洗劑用完了。"


@pytest.mark.parametrize("source", [
    "Minyak habis", "Minyak pelumas habis", "Minyak pembersih wajah habis", "Minyak pembersih habis?",
    "Jika minyak pembersih habis", "Tidak dibersihkan oleh dia", "Tidak dibersihkan, tolong diperiksa",
    "Belum dicuci?", "Tidak dibersihkan. Kalau habis, kabari.",
])
def test_never_invent_product_or_drop_qualifiers(source):
    assert not chat.direct(source, "id", "zh")
    assert chat.canonicalize(source, "原有內容", "id", "zh") == "原有內容"


@pytest.mark.parametrize("source", ["沒拍到", "拍到裡面了", "裡面沒拍到嗎？", "不要拍到裡面",
                                    "等等處理嗎？", "晚點處理完再說", UNIFORM + "，限早班", UNIFORM.replace("12/24", "13/40")])
def test_unknown_context_stays_with_the_full_translator(source):
    assert not chat.direct(source, "zh", "id")


def test_photo_and_service_are_slot_based():
    assert chat.direct("還沒拍到背面", "zh", "id") == "Bagian belakangnya belum terlihat di foto."
    assert chat.direct("外面沒照到", "zh", "id") == "Bagian luarnya tidak terlihat di foto."
    source = "新制服要更換的話，上班記得帶過來，08:05～09:35可以去廠務更換或登記尺寸，今天1/16截止"
    expected = messages.translate_source_directly(source, "zh", "id")
    assert "08:05～09:35" in expected and "hari ini, 1/16" in expected
    assert not app._delivery_validation_issues(source, expected, "zh", "id")
    for old, new in (("08:05", "08:50"), ("atau", "dan"), ("hari ini", "besok"),
                     ("1/16", "1/15"), ("bisa", "wajib"), ("Bagian Umum Pabrik", "HR")):
        assert chat.translation_issues(source, expected.replace(old, new), "zh", "id")


@pytest.mark.parametrize("source", ["兩台電腦", "兩臺電腦", "2台电脑"])
def test_computer_counts_require_the_noun_with_the_right_number(source):
    frame = quantities.build_frame(source + "，六捆料", "zh", "id")
    for good in ("Dua komputer", "2 unit komputer", "Dua buah komputer"):
        assert quantities.validate_translation(frame, good + ", enam bundel material.")[0]
    for bad in ("Dua buah", "Dua data", "Enam komputer", "Dua belas komputer", "Tiga unit komputer"):
        assert not quantities.validate_translation(frame, bad + ", enam bundel material.")[0]


@pytest.mark.parametrize("phrase", ["看能不能", "可不可以", "要不要"])
def test_a_not_a_questions_do_not_erase_a_separate_prohibition(phrase):
    source = "中班" + phrase + "再多包兩捆"
    assert not audit.build_source_frame(source, "zh", "id")["flags"]["prohibition"]
    assert audit.build_source_frame(source + "，不要混料", "zh", "id")["flags"]["prohibition"]


@pytest.mark.parametrize("body", ["EH71沒辦法放了，我放到EH70", "EH71 sudah penuh.", "Tiga komputer",
                                   "4 komputer", "Selama atasan belum pulang", "Cairan pembersih habis"])
def test_mention_ends_before_operational_subject(body):
    assert split_message("@Dedi " + body)[:2] == ("@Dedi ", body)


@pytest.mark.parametrize("sep", ["。", "\n", "。\n"])
def test_independent_reports_keep_roles_and_do_not_borrow_each_others_facts(sep):
    source = sep.join(("@小陳（班長） EH71不能放了", "我放到EH70", ROUTE, "沒拍到裡面"))
    out = messages.translate_source_directly(source, "zh", "id")
    assert out.startswith("@小陳（班長） EH71 sudah penuh.")
    assert "di EH70" in out and "ke stasiun packing batang bulat" in out and "di foto" in out
    assert not app._delivery_validation_issues(source, out, "zh", "id")
    for wrong in (out.replace("EH70", "EH71"), out.replace("belum dikemas", "sudah dikemas"),
                  out.replace("dalamnya", "luarnya"), out.split("Bagian dalamnya")[0]):
        assert chat.translation_issues(source, wrong, "zh", "id")
        assert app._final_delivery_guard(source, wrong, "zh", "id") == out
    assert not chat.direct(source + "。再確認一下庫存", "zh", "id")


def test_id_reports_cannot_donate_or_reverse_polarity():
    source = CLEAN + ". " + OIL
    target = "沒有清理。清洗劑用完了。"
    assert messages.translate_source_directly(source, "id", "zh") == target
    for wrong in ("清洗劑還沒用完。已經清理過了。", "沒有清理。", "沒有清理。清洗劑還沒用完。"):
        assert chat.translation_issues(source, wrong, "id", "zh")
        assert chat.canonicalize(source, wrong, "id", "zh") == target


def test_correct_arrival_notice_is_preserved_without_making_broadcast_a_person():
    source, text = "@All 王大明來了", "@All 王大明 sudah datang."
    assert app._final_delivery_guard(source, text, "zh", "id") == text
    assert not app._delivery_validation_issues(source, text, "zh", "id")


@pytest.mark.parametrize("source,src,tgt,hint", [
    ("Minyak pembersih hampir habis, tolong cek lagi.", "id", "zh", "清洗劑"),
    ("Kalau belum dibersihkan, kabari saya.", "id", "zh", "清理"),
    ("這兩台電腦有自動入帳嗎？請回報。", "zh", "id", "operating state"),
    ("等我通知後再優先入異型棒，今天先不要入帳", "zh", "id", "what to pack first"),
    ("主管還沒下班前，不要離開", "zh", "id", "person in the time condition"),
    ("確認EH71還能不能放", "zh", "id", "locations"),
    ("如果削皮有料可以分流給圓棒，請通知我", "zh", "id", "receiving packing station"),
    ("制服可以去廠務換嗎？", "zh", "id", "Bagian Umum Pabrik"),
])
def test_uncovered_conditions_use_provider_guidance_without_partial_translation(source, src, tgt, hint):
    assert not chat.direct(source, src, tgt)
    assert hint in chat.build_prompt(source, src, tgt)


def test_product_clarification_is_not_a_global_oil_glossary():
    for other in ("Minyak pelumas habis", "Minyak pembersih wajah habis", "Minyak mesin habis"):
        assert "清洗劑" not in chat.build_prompt(other, "id", "zh")
