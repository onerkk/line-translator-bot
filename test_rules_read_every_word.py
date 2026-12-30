"""The program may restore names, numbers and terms. It may not write or rewrite sentences.

/比較 of 2026-12-26 had every model fail the same sentence: a local rule had changed
「異型那邊」 to 「異型包裝站」 before any model saw it. The same search found rules that
answered although they did not understand the whole message: 「請勿在 I6 發料」 became
"please set it to OL", 「發料成功了嗎」 became "it succeeded" and 「這些ID退庫的原因是什麼」
became the table header "ID | Alasan". These tests hold every rule to one line:
explain each word, or leave the message to the model.
"""
import copy
import json
import re
from pathlib import Path
from types import SimpleNamespace

import pytest

import ai_provider
import app
import factory_message_semantics as relations
import factory_record_contract as records
import factory_semantic_audit as operational
import factory_structured_report as reports

ROOT = Path(__file__).resolve().parent

# Turns the rules answer without a model, one or two of every family.
DIRECT = {"zh": """發料成功
已經發料
請發料
這筆工單已經發料完成
資料已經在422
資料還沒到422，料已經到了
資料還沒放行到490包裝站，幫忙催一下
請放行這2把
這把麻煩他們放一下
這張工單幫忙先放
急單處理一下
急單看一下，幫忙處理
主管來了
主管還沒下班，大家注意工作紀律
我過去看看
我先到現場確認一下機台狀況
EH71不能放了。我放到EH70
儲區EG14已經放滿了
設備護網幫忙提醒一下
機台護罩用完要蓋回去，剛被提醒三台機台護罩沒關好
點名不會太早離開，設備護網要蓋好
16:40後電腦上不要再做任何資料異動
16:40～20:00需要異動的ID，在手寫報表背面寫上ID、重量、支數的紀錄，拍照傳到群組，9/2新系統開始使用，再用新系統異動資料
兩台電腦正在自動入帳
入庫時間跟每四小時入庫量再幫忙注意一下
用兩顆紅色#240拋光輪，降生產，下壓力9～10
先換一把料生產
削皮有料可以分流給圓棒
圓棒這排天車先不要開，要斷電維修
大捆的料沒有大型U型架放置
喝完不要亂丟
沒拍到裡面
玩手機跟睡覺不屬於跟上面談判的合理休息
補毛重
改端漆
原因：補毛重
ID | 原因
7H385503A | 改端漆
實重682 TAG入677
長度：6040
重量：1377kg""".splitlines(),
"id": """Mesin I9 rusak
Mesin I9 masih dalam perbaikan
Mesin I9 belum selesai diperbaiki
i15 rusak
barang rusak
Data sudah di OL
ID 7J576102A tidak bisa OL
Data ini jangan di OL di E6
Barang BF3 ada garis dari belakang.
Barang ini terlalu banyak oli, susah dijalankan
Karyawan shift malam belum buang sampah
shift pagi tidak melakukan pengecatan semprot
Tidak ada rak U besar untuk bundel besar
Di layar monitor 995 kg sedangkan di timbangan katrol 989 kg
Jumlah batang: 20 batang""".splitlines()}
# A name, an exception and the words that turn a statement around.
INSERTED = {"zh": ("阿明", "不", "別", "嗎", "除了"), "id": ("Budi", "tidak", "jangan", "belum", "kecuali", "apakah")}
# 「不要別亂丟」 is not a sentence anybody writes and means the same if they do.
SAME_MEANING = {("喝完不要亂丟", "別")}


def _rules(src, tgt):
    yield lambda s: relations.translate_source_directly(s, src, tgt)
    if src == "zh":
        yield lambda s: operational.translate_source_directly(s, src, tgt)
        yield app.factory_semantic_translate_zh_id
    else:
        yield app.factory_semantic_translate_equipment_status_id_zh
        yield app.factory_semantic_translate_id_zh
    yield lambda s: reports.translate_material_report(s, src, tgt)
    yield lambda s: records.render_complete(records.build_frame(s, src, tgt))
    yield lambda s: app.source_understanding_module.translate_complete_erp_status(s, src, tgt)


def _positions(text, src):
    if src == "id":
        return [m.start() for m in re.finditer(r"\S+", text)] + [len(text)]
    code = r"[A-Za-z0-9@#._:：/~～-]"
    return [i for i in range(len(text) + 1)
            if not (0 < i < len(text) and re.match(code, text[i - 1]) and re.match(code, text[i]))]


@pytest.mark.parametrize("src", ["zh", "id"])
def test_no_rule_answers_a_message_it_only_partly_understands(src):
    tgt = "id" if src == "zh" else "zh"
    answered, ignored = set(), []
    for text in DIRECT[src]:
        for rule in _rules(src, tgt):
            answer = rule(text)
            if not answer:
                continue
            answered.add(text)
            for word in INSERTED[src]:
                if (text, word) in SAME_MEANING:
                    continue
                for at in _positions(text, src):
                    changed = text[:at] + (word if src == "zh" else f"{word} ") + text[at:] if at < len(text) \
                        else text + ("" if src == "zh" else " ") + word
                    if rule(changed) == answer:
                        ignored.append((word, changed))
            extra = "，順便幫我買便當" if src == "zh" else ", sekalian belikan saya nasi"
            assert not rule(text.rstrip("。.") + extra), "a second request was dropped: " + text
    assert answered == set(DIRECT[src]), set(DIRECT[src]) - answered      # The list still exercises the rules.
    assert ignored == []


# -- through the whole pipeline, with a scripted model -----------------------
@pytest.fixture
def pipeline(monkeypatch):
    """translate() with a model that answers what the test says; returns (delivered, messages sent)."""
    config = copy.deepcopy(ai_provider.DEFAULT_CONFIG)
    config["active_provider"] = "openai"
    config["openai"]["api_key"] = "offline"
    monkeypatch.setattr(ai_provider, "_current_config", config)
    monkeypatch.setattr(ai_provider, "_ensure_initialized", lambda: None)
    saved = dict(app._tl.__dict__)

    def run(source, src, answer, button=""):
        sent = []

        def dispatch(provider, **kwargs):
            sent.append(kwargs["messages"])
            return SimpleNamespace(model=kwargs["model"], usage=SimpleNamespace(prompt_tokens=1, completion_tokens=1, total_tokens=2),
                                   choices=[SimpleNamespace(message=SimpleNamespace(content=answer), finish_reason="stop")])

        monkeypatch.setattr(ai_provider, "_dispatch_provider", dispatch)
        app._tl.__dict__.clear()
        app._tl.__dict__.update(eval_no_cache=True, group_id="G-rules", tone="factory", disable_tone_emoji=True)
        if button:
            context = {"original": source, "src": src, "tgt": "id" if src == "zh" else "zh", "translated": answer}
            return app._execute_translation_variant(context, button, "G-rules", "U-rules")[0], sent
        return app.translate(source, src, "id" if src == "zh" else "zh"), sent

    yield run
    app._tl.__dict__.clear()
    app._tl.__dict__.update(saved)


@pytest.mark.parametrize("source,src,good", [
    ("異型那邊今天可能還會大量出", "zh", "Hari ini bagian batang profil khusus mungkin masih akan keluar banyak."),
    ("異型那邊缺料，先做圓棒", "zh", "Bagian barang khusus kekurangan material, kerjakan batang bulat dulu."),
    ("異型幫忙先包，晚上要出貨", "zh", "Tolong batang profil khusus dikemas dulu, malam ini mau dikirim."),
    ("異型站缺人，誰可以過去幫忙", "zh", "Stasiun packing barang bentuk khusus kekurangan orang, siapa yang bisa ke sana membantu?"),
    ("請勿在 I6 發料", "zh", "Jangan ubah status data menjadi OL di I6."),
    ("發料成功了嗎", "zh", "Apakah status datanya sudah berhasil diubah menjadi OL?"),
    ("這些ID退庫的原因是什麼", "zh", "Apa alasan ID-ID ini dikembalikan dari gudang?"),
    ("把ID跟原因寫在單子上", "zh", "Tulis ID dan alasannya di lembar itu."),
    ("設備護網蓋好了", "zh", "Pelindung mesin sudah terpasang dengan benar."),
    ("他請客，等等去領飲料，一人一杯", "zh", "Dia yang bayarin, nanti ambil minumannya ya, satu orang satu gelas."),
    ("公司請的，麻煩自己去冰箱拿", "zh", "Ini ditraktir perusahaan, mohon ambil sendiri di kulkas."),
    ("誰請客", "zh", "Siapa yang traktir?"),
    ("水槽的水不要放掉", "zh", "Air di tangki jangan dibuang."),
    ("放輕鬆，慢慢做", "zh", "Santai saja, kerjakan pelan-pelan."),
    ("吊料的時候人不要站在下面", "zh", "Waktu material diangkat, jangan berdiri di bawahnya."),
    ("毛重", "zh", "Berat kotor."),
    ("I05 sensor pintu mati", "id", "I05 的門感測器沒反應。"),
    ("Lampu di area packing mati", "id", "包裝區的燈不亮了。"),
    ("Mesin I9 airnya tidak keluar", "id", "I9 機台的水出不來。"),
    ("Mesin I9 rusak apa?", "id", "I9 機台是哪裡壞了？"),
])
def test_the_model_reads_the_authors_words_and_its_answer_is_delivered(pipeline, source, src, good):
    delivered, sent = pipeline(source, src, good)
    assert len(sent) == 1                                    # One request, made by the model, not a rule.
    message = re.search(r"<message>\n(.*)\n</message>", sent[0][-1]["content"], re.S).group(1)
    assert message == source
    assert delivered.rstrip("。.") == good.rstrip("。.")


@pytest.mark.parametrize("button", ["", "natural", "literal", "formal"])
def test_chat_spelling_is_expanded_for_the_rules_not_for_the_model(pipeline, button):
    """「Kok lama sekali」 is surprise; the expanded 「mengapa」 asked for a reason."""
    source = "Kok lama sekali, datanya blm masuk"
    assert app.normalize_indonesian_text(source)[0] != source
    delivered, sent = pipeline(source, "id", "怎麼這麼久，資料還沒進來？", button=button)
    assert "<message>\n" + source + "\n</message>" in sent[0][-1]["content"]
    assert delivered.rstrip("？?") == "怎麼這麼久，資料還沒進來"


def test_owner_rules_and_handbook_agree():
    """Each pair was once told to the model in two contradicting ways."""
    zh_id, id_zh = app.plant_handbook.whole("zh", "id"), app.plant_handbook.whole("id", "zh")
    reviews = {item["id"]: item for path in (ROOT / "translation_reviews").glob("*.json")
               for item in json.loads(path.read_text(encoding="utf-8"))["items"]}
    # 吊: no crane unless the Chinese names one (2026-11-04).
    assert "不要自行補 crane" in "".join(reviews["hoist-back-for-rewash"]["rule"]["context"])
    assert "angkat dengan crane" not in zh_id and "name the crane only if the Chinese says 天車" in zh_id
    # 異型那邊: the line that still turns out steel (2026-11-09).
    assert "(還會出, 先做, 缺料) = bagian peeling / batang bulat / batang profil khusus" in zh_id
    # mati: a dead sensor is broken, not out of power (2026-11-18).
    assert "不動了" not in "".join(reviews["sensor-putus-broken"]["rule"]["context"])
    assert "停了 / 沒電" not in id_zh and "sensor / lamp / screen 壞了" in id_zh
    # pak: leaving it out loses nothing, a guessed title names the wrong person.
    assert all("班長" not in target or "ketua" in source for source, target in app.plant_handbook.ID_ZH_EXAMPLES)
    # 本月目標 without a unit is tons (2026-10-29).
    card = next(e for e in json.loads((ROOT / "factory_knowledge.json").read_text(encoding="utf-8"))["entries"]
                if e["id"] == "month_end_staffing_target_without_invented_unit")
    assert "寫 ton" in card["context"][0] and not any(p.endswith("ton") for p in card["forbidden_target_phrases"])


# A correction without a trigger is only an example of one sentence. What it teaches has to stand
# in the handbook and reach the message it was learned from; None = it fits that sentence only.
LESSONS_IN_THE_HANDBOOK = {
    "r1007-safety_notice": "material tercampur",
    "r1007-peeling_release": "削皮 (also 剝皮)",
    "r1007-window_observation": "stays in its Chinese characters",
    "r1007-issued_record": "發料 (= ubah status data menjadi OL)",
    "r1007-supervisor_warning": "scolding stays scolding",
    "r1007-apology": "an apology, even with 🙏",
    "r1007-phone_incident": "被抓到 ketahuan",
    "r1007-supervisor_visit": "kepala divisi",
    "r1007-cleared_packing_assistance": "異常澄清後放行 = disetujui",
    "r1007-walk_to_packing_station": "Where a person goes, is, packs",
    "r1007-kyt_photo": "Copy exactly, never translate or drop",
    "r1010-qa_hold_inspection": "HOLD.",
    "r1010-profile_bar_daily_packing": "hasil produksi mesin",
    "middle-shift-name": "shift tengah",
    "storage-transport-dept-term": "bagian pergudangan dan transportasi",
    "supervisor-also-may-come": "也 juga",
    "report-less-serious-moment": None,
    "crane-delay-slip": "滑落 = bergeser lalu jatuh",
    "bare-station-code-material": "A three-digit number with 站, 的料",
    "department-as-subject": "拋光也先做 = Bagian polishing juga",
    "ppe-photo-who-wears": "要 X 後面再 X = kalau mau X",
    "customer-return-subject": "退貨 (回來) = pelanggan ... mengembalikan barang",
    "top-speed-and-large-size": "dengan kecepatan maksimum yang diizinkan dan dahulukan ukuran besar",
    "maintenance-unit-tomorrow": "Besok saja bagian maintenance akan diminta menanganinya",
    "finish-then-that-id": "nanti kalau A, B = 等 A 再 B",
    "storage-area-written-on-tag": "sesuai area penyimpanan yang tertulis di TAG",
    "6d-is-the-old-v-packing": "Kode 6D adalah kemasan V yang dulu",
    "helper-program-for-records": "輔助移帳 = program bantu pemindahan catatan stok",
    "print-round-labels-before-weighing": "= pesanan [Customer1] yang 1,5 ton",
    "round-label-inch-or-metric": "satuan inci",
}


def test_every_confirmed_lesson_without_a_trigger_is_in_the_handbook():
    """「小趙走去削皮」 was corrected once; 「往削皮那站去了」 was wrong again two months later (2026-12-26)."""
    items = {item["id"]: item for path in (ROOT / "translation_reviews").glob("*.json")
             for item in json.loads(path.read_text(encoding="utf-8"))["items"]}
    assert {name for name, item in items.items() if not item.get("rule")} == set(LESSONS_IN_THE_HANDBOOK), \
        "write the lesson into plant_handbook.py and list it here"
    for name, phrase in LESSONS_IN_THE_HANDBOOK.items():
        # Not only written down: the message it was learned from is sent with it (no stored correction helps here).
        source = items[name]["source"]
        names = app.collect_visible_protected_names(source)
        envelope = app.translation_privacy_module.mask_sensitive_text(
            source, extra_literals=names, literal_kinds=app.protected_name_kinds(names))
        read = app.translation_brief.show_tokens(envelope.masked, app.translation_brief.readable_tokens(envelope))
        sent = "\n".join(app.translation_brief.compose(source, items[name]["src"], items[name]["tgt"],
                                                       glossary=app.GLOSSARY_LOOKUP, as_sent=read))
        assert phrase is None or phrase in sent, name
    # Rules with a narrow trigger, also stated for every message or every date.
    assert "is tons: always write ton" in app.plant_handbook.core("zh", "id")
    assert "tanggal 5 dan 6" in app.plant_handbook.lines("歐規集中在5、6號出", "zh", "id")
    assert "(inspeksi)" not in app.plant_handbook.whole("zh", "id")    # An explanation nobody wrote.


def test_what_real_group_messages_of_20261227_taught_is_in_the_handbook():
    zh_id, id_zh = app.plant_handbook.whole("zh", "id"), app.plant_handbook.whole("id", "zh")
    # 「優先生產最大限速跟尺寸」 is run as fast as allowed, large sizes first; the first fix read 限速 as a kind of steel.
    assert "dengan kecepatan maksimum yang diizinkan dan dahulukan ukuran besar" in zh_id and "batas kecepatan" not in zh_id
    # 「明天再請修護處理」 read like an order to the operator, and 再 was lost.
    assert "Besok saja bagian maintenance akan diminta menanganinya" in zh_id and "besok saja dikerjakan" in zh_id
    # "Nanti kalau sudah habis" became 「等一下做完了」.
    assert "nanti kalau A, B = 等 A 再 B" in id_zh and "ganti ID itu 換做那個 ID" in id_zh
    assert "修護 bagian maintenance" in zh_id and "maintenance, bagian perbaikan 修護" in id_zh
    assert "a picture, not words" in zh_id and "a picture, not words" in id_zh


def test_a_card_is_only_attached_to_a_message_it_is_about():
    def cards(text, src, tgt):
        return {card["id"] for card in app._FACTORY_KNOWLEDGE_STORE.retrieve(text, src, tgt)}

    # 急單 + 設備 + 優先 occur together in any production notice. On 2026-12-27 that brought four notes
    # about stopped machines and rising stock along, and marked the right answer as faulty.
    priority = "operational_priority_runtime_inventory_accountability"
    assert priority in cards("急單優先處理，該開的設備不要隨便停機，庫存不要暴增，這樣上面也沒話可說。", "zh", "id")
    assert priority not in cards("這兩天452各設備產量都有提升，除了急單外，注意一下優先生產最大限速跟尺寸", "zh", "id")
    # "barang" + "tidak" was enough: one Indonesian message in thirteen carried it.
    steel = "review_2026-11-05-grinding-time-roundness_barang-sebagian-hitam"
    assert steel in cards("Barang sebagian hitam tidak bulat", "id", "zh")
    for text in ("Tidak ada material yang bisa dikemas", "Kode batang tidak tercetak pada TAG pertama"):
        assert steel not in cards(text, "id", "zh")


def test_exam_references_follow_the_owner_rules():
    items = json.loads((ROOT / "translation_exam.json").read_text(encoding="utf-8"))["items"]
    for item in items:
        if item["src"] == "zh" and "crane" in item["reference"].lower():
            assert re.search(r"天車|吊車", item["source"]), item["id"]
        if item["src"] == "id":
            assert not re.search(r"班長|老闆|大哥|先生", item["reference"]), item["id"]
