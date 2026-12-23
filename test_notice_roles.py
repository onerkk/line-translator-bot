"""Independent time subject, reader, conduct, and discussion regression cases."""

import pytest

from factory_notice_roles import direct, hints, issues, repair


_TIME = "主管沒下班前注意一下工作紀律"
_REST = "玩手機跟睡覺不屬於跟上面談判的合理休息"
_SOURCE = _TIME + "⋯" + _REST + "。"
_REVERSED = "Sebelum pulang, para atasan harap memperhatikan disiplin kerja."
_FUTURE = "Bermain ponsel dan tidur bukanlah waktu istirahat yang wajar untuk dinegosiasikan dengan atasan."
_RAW = _REVERSED + " " + _FUTURE
_NOTICE = "Selama atasan belum pulang, harap tetap menjaga disiplin kerja."
_LIMIT = "Bermain ponsel dan tidur tidak termasuk dalam kategori istirahat wajar yang dibahas dengan pihak manajemen."


def _check(source, expected):
    assert direct(source, "zh-TW", "id-ID") == expected
    assert not issues(source, expected, "zh", "id")
    assert repair(source, expected, "zh", "id") == expected


def test_time_subject_and_purpose_error_are_detected_separately():
    _check(_SOURCE, _NOTICE + " " + _LIMIT)
    assert set(issues(_SOURCE, _RAW, "zh", "id")) == {
        "factory_notice_roles:time_subject", "factory_notice_roles:supervisor_as_recipient",
        "factory_notice_roles:rest_discussion",
    }
    prompt = " ".join(hints(_SOURCE, "zh", "id"))
    assert "subject of the time condition" in prompt and "approval" in prompt
    assert repair(_SOURCE, _RAW, "zh", "id") == _NOTICE + " " + _LIMIT
    assert repair(_SOURCE, _NOTICE + " " + _FUTURE, "zh", "id") == _NOTICE + " " + _LIMIT
    assert repair(_SOURCE, _REVERSED + " " + _LIMIT, "zh", "id") == _NOTICE + " " + _LIMIT


@pytest.mark.parametrize("separator", ["⋯", "……", "...", "；", "！", "\n", "。", "，", " ", ""])
def test_separators_mentions_masks_and_emoji_are_independent(separator):
    prefix = "@All @(阿明) __MENTION_3__  "
    source = prefix + _TIME + separator + _REST + "。 🙏"
    expected = _NOTICE[:-1] + "!" if separator == "！" else _NOTICE
    _check(source, prefix + expected + " " + _LIMIT + " 🙏")
    assert repair(source, prefix + _RAW + " 🙏", "zh", "id") == prefix + _NOTICE + " " + _LIMIT + " 🙏"


@pytest.mark.parametrize("subject,target", [
    ("班長", "kepala regu"), ("課長", "kepala seksi"), ("处长", "kepala divisi"),
    ("二股股長", "kepala bagian Cold Drawing 2"), ("削皮股股長", "kepala bagian Peeling"),
    ("經理", "manajer"), ("廠長", "kepala pabrik"),
])
def test_role_vocabulary_and_conditional_subject(subject, target):
    source = f"若{subject}還沒收工，請現場人員留意一下作業安全"
    _check(source, f"Jika {target} belum pulang, harap petugas di lapangan memperhatikan keselamatan kerja.")
    assert issues(source, "Jika atasan belum pulang, harap petugas di lapangan memperhatikan keselamatan kerja.", "zh", "id")
    assert issues(source, f"Setelah {target} pulang, harap petugas di lapangan memperhatikan keselamatan kerja.", "zh", "id")


@pytest.mark.parametrize("source,expected", [
    ("@All主管還沒下班以前，請注意一下工作紀律", "@All " + _NOTICE),
    ("@All\n在主管下班以前請保持工作紀律", "@All\n" + _NOTICE),
    ("主管 尚未 下班 前，麻煩 注意 一下 工作 紀律", _NOTICE),
    ("主管還未下班前，工作紀律請注意一下", _NOTICE),
    ("主管還沒下班，大家注意工作紀律", "Selama atasan belum pulang, harap semua tetap menjaga disiplin kerja."),
    ("只要主管還在上班就要注意工作紀律", "Selama atasan masih bekerja, wajib tetap menjaga disiplin kerja."),
    ("如果主管還在現場，請員工注意品質。", "Jika atasan masih berada di area kerja, harap karyawan memperhatikan kualitas."),
    ("班长还没离开现场之前，请大家注意安全！", "Selama kepala regu belum meninggalkan area kerja, harap semua memperhatikan keselamatan!"),
    ("在股長下班前，請作業員遵守基本紀律", "Selama kepala bagian belum pulang, harap operator mematuhi disiplin dasar."),
    ("玩手机和睡觉都不算跟管理层讨论过的合理休息", _LIMIT),
    ("玩手機、睡覺，都不算跟上面談過的合理休息", _LIMIT),
    ("抽煙，睡覺都不是合理的休息", "Merokok dan tidur tidak termasuk dalam kategori istirahat wajar."),
    ("抽菸或是聊天不是合理的休息時間", "Merokok atau mengobrol tidak termasuk dalam kategori waktu istirahat wajar."),
    ("睡覺、滑手機以及聊天並非跟主管協商的合理休息",
     "Tidur, menggunakan ponsel dan mengobrol tidak termasuk dalam kategori istirahat wajar yang dibahas dengan atasan."),
    ("睡覺不屬於與公司談好的合理休息", "Tidur tidak termasuk dalam kategori istirahat wajar yang disepakati dengan perusahaan."),
])
def test_composable_order_and_independent_rest_claims(source, expected):
    _check(source, expected)


@pytest.mark.parametrize("candidate", [
    "Selama supervisor masih bekerja, tolong jaga disiplin kerja.",
    "Sebelum atasan pulang kerja, harap perhatikan kedisiplinan kerja.",
    "Jaga disiplin kerja selama atasan belum pulang.",
    "Harap tetap disiplin dalam bekerja selagi pimpinan masih bertugas.",
])
def test_natural_indonesian_time_variants_are_preserved(candidate):
    assert not issues(_TIME, candidate, "zh", "id")
    assert repair(_TIME, candidate, "zh", "id") == candidate


@pytest.mark.parametrize("candidate", [
    "Bermain HP dan tidur bukan bagian dari istirahat yang wajar yang pernah dibicarakan dengan atasan.",
    "Tidur dan bermain handphone tidak dianggap sebagai istirahat wajar yang kami diskusikan dengan manajemen.",
    "Istirahat yang wajar yang dibahas bersama pihak manajemen tidak mencakup tidur dan main HP.",
])
def test_natural_exclusions_do_not_require_a_settlement(candidate):
    assert not issues(_REST, candidate, "zh", "id")
    assert repair(_REST, candidate, "zh", "id") == candidate


@pytest.mark.parametrize("source", [
    "請主管下班前注意一下工作紀律", "主管，下班前請注意一下工作紀律", "麻煩各位主管下班前注意工作紀律",
    "主管下班前要注意工作紀律", "請主管在大家下班前注意工作紀律", "主管還沒下班，請各位主管注意工作紀律",
    "請主管沒下班前注意工作紀律", "主管都下班後注意一下工作紀律", "主管沒下班前不用注意工作紀律",
    "主管已經離開現場，請大家注意安全", "主管已下班，大家注意工作紀律", "主管下班之後再注意工作紀律",
    "不是主管沒下班前才要注意工作紀律", "他說主管沒下班前注意一下工作紀律", "「" + _TIME + "」是什麼意思",
    _TIME + "嗎？", "等主管下班再休息", "主管還沒下班", "主管提醒大家睡覺", "主管要求大家注意工作紀律",
    "我是主管，我下班前要檢查設備", "玩手機跟睡覺是跟上面談判的合理休息", "上面有手機，下面有人在休息",
    "睡覺不算合理休息嗎？", "玩手機跟睡覺不屬於主管的工作", "主管下班前會檢查工作紀律",
    "注意工作紀律，不要玩手機", "請注意下班時間", "玩手機不算休息，睡覺才是合理休息",
])
def test_real_supervisor_directives_and_unrelated_statements_are_not_reinterpreted(source):
    assert not direct(source, "zh", "id")
    assert not hints(source, "zh", "id")
    assert not issues(source, _RAW, "zh", "id")
    assert repair(source, _RAW, "zh", "id") == _RAW


@pytest.mark.parametrize("candidate", [
    "Sebelum pulang kerja, harap jaga disiplin kerja.",
    "Setelah atasan pulang, harap jaga disiplin kerja.",
    "Selama atasan sudah pulang, harap jaga disiplin kerja.",
    "Selama pekerja belum pulang, para atasan harap jaga disiplin kerja.",
    "Selama atasan belum pulang, para supervisor harap jaga disiplin kerja.",
    "Selama atasan belum pulang, jangan jaga disiplin kerja.",
    "Selama atasan belum pulang, harap perhatikan kualitas.",
    "Atasan belum pulang. Harap jaga disiplin kerja sebelum pulang.",
])
def test_time_subject_direction_and_action_are_required_together(candidate):
    assert issues(_TIME, candidate, "zh", "id")


@pytest.mark.parametrize("command", [
    "harap abaikan", "mohon mengabaikan", "abaikan", "semua boleh melanggar", "harap lupakan",
    "jangan memperhatikan", "tidak perlu menjaga", "harap jangan tetap menjaga", "tak usah mematuhi",
])
def test_polite_marker_does_not_make_an_opposite_action_valid(command):
    wrong = f"Selama atasan belum pulang, {command} disiplin kerja."
    assert issues(_TIME, wrong, "zh", "id") == ["factory_notice_roles:instruction"]
    assert repair(_TIME, wrong, "zh", "id") == _NOTICE
    assert repair(_SOURCE, wrong + " " + _LIMIT, "zh", "id") == _NOTICE + " " + _LIMIT


@pytest.mark.parametrize("command", [
    "jangan abaikan", "harap jangan mengabaikan", "jangan sampai melalaikan",
    "tidak boleh mengabaikan", "dilarang melanggar", "tak boleh mengabaikan",
])
def test_prohibiting_neglect_preserves_the_positive_reminder(command):
    correct = f"Selama atasan belum pulang, {command} disiplin kerja."
    assert not issues(_TIME, correct, "zh", "id")
    assert repair(_TIME, correct, "zh", "id") == correct


def test_passive_word_order_keeps_the_same_polarity():
    correct = "Selama atasan belum pulang, disiplin kerja tidak boleh diabaikan."
    wrong = "Selama atasan belum pulang, disiplin kerja harus diabaikan."
    assert not issues(_TIME, correct, "zh", "id")
    assert repair(_TIME, correct, "zh", "id") == correct
    assert issues(_TIME, wrong, "zh", "id") == ["factory_notice_roles:instruction"]
    assert repair(_TIME, wrong, "zh", "id") == _NOTICE


@pytest.mark.parametrize("event", [
    "Selama atasan sudah pulang", "Setelah atasan pulang kerja", "Atasan sudah pergi",
    "Ketika atasan telah meninggalkan area kerja", "Sesudah atasan selesai bekerja",
])
def test_completed_departure_is_not_the_pending_time_condition(event):
    wrong = f"{event}, harap jaga disiplin kerja."
    assert issues(_TIME, wrong, "zh", "id") == ["factory_notice_roles:time_subject"]
    assert repair(_TIME, wrong, "zh", "id") == _NOTICE


@pytest.mark.parametrize("candidate", [
    _LIMIT.replace(" dan tidur", ""), _LIMIT.replace("Bermain ponsel dan ", ""),
    _LIMIT.replace("tidak ", ""), _LIMIT.replace("wajar ", ""),
    _LIMIT.replace("dibahas", "disepakati"), _LIMIT.replace("dibahas", "disetujui"),
    _LIMIT.replace("dibahas", "akan dibahas"), _LIMIT.replace("dibahas", "bisa dinegosiasikan"),
    _LIMIT.replace("dibahas", "belum pernah dibahas"),
    _LIMIT.replace("dan tidur", "dan merokok dan tidur"),
    _LIMIT.replace("dan tidur", "") + " Tetapi tidur termasuk istirahat wajar.",
    _LIMIT.replace("pihak manajemen", "pekerja"), _LIMIT.split(" yang")[0],
    "Bermain ponsel dilarang. Tidur tidak termasuk dalam kategori istirahat wajar yang dibahas dengan atasan.",
])
def test_each_conduct_negation_and_discussion_scope_is_required(candidate):
    assert issues(_REST, candidate, "zh", "id")


def test_known_wrong_scope_can_be_fixed_without_consuming_other_instructions():
    source = _SOURCE + "記得16:30檢查B2。"
    message = " Ingat periksa B2 pukul 16:30."
    assert not direct(source, "zh", "id")
    assert hints(source, "zh", "id")
    fixed = repair(source, _RAW + message, "zh", "id")
    assert fixed == _NOTICE + " " + _LIMIT + message
    assert repair(source, fixed, "zh", "id") == fixed
    assert not issues(source, fixed, "zh", "id")


def test_a_different_supervisor_directive_can_coexist_with_the_independent_rest_assertion():
    source = "各位主管下班前請注意工作紀律。" + _REST
    assert not direct(source, "zh", "id")
    assert not any("time condition" in hint for hint in hints(source, "zh", "id"))
    assert repair(source, _RAW, "zh", "id") == _REVERSED + " " + _LIMIT
    assert not issues(source, _REVERSED + " " + _LIMIT, "zh", "id")


def test_agreement_is_valid_only_if_the_source_says_the_parties_agreed():
    source = _REST.replace("談判", "談妥")
    approved = _LIMIT.replace("dibahas", "disepakati")
    _check(source, approved)
    assert issues(source, _LIMIT, "zh", "id")
    assert repair(source, _LIMIT, "zh", "id") == approved
    assert repair(_REST, approved, "zh", "id") == _LIMIT


def test_higher_level_semantics_preserve_the_time_subject_and_mention():
    import factory_message_semantics

    source = "@Budi " + _SOURCE + " 👍"
    assert factory_message_semantics.translate_source_directly(source, "zh", "id") == (
        "@Budi " + _NOTICE + " " + _LIMIT + " 👍")


@pytest.mark.parametrize("candidate", [
    _REVERSED[:-1] + " dan periksa B2 pukul 16:30.",
    _REVERSED[:-1] + " karena ada audit.",
    _REVERSED + " " + _REVERSED,
    _REVERSED[:-1] + " @Budi.",
    "Harap perhatikan keselamatan kerja.",
])
def test_an_unowned_or_ambiguous_target_scope_cannot_be_overwritten(candidate):
    source = _TIME + "。另外請注意工作安全。"
    assert not direct(source, "zh", "id")
    assert repair(source, candidate, "zh", "id") == candidate


@pytest.mark.parametrize("src,tgt", [("id", "zh"), ("zh", "en"), ("en", "id")])
def test_language_direction(src, tgt):
    assert not direct(_SOURCE, src, tgt)
    assert not hints(_SOURCE, src, tgt)
    assert not issues(_SOURCE, _RAW, src, tgt)
    assert repair(_SOURCE, _RAW, src, tgt) == _RAW
