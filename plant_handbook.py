"""The plant interpreter's handbook: what always holds, and what a word means here.

How it reaches the model
------------------------
* ``core()``  - role, output rules, how to read, the plant in a nutshell, style. Identical for
  every message of a direction, so the provider keeps it in its cache.
* ``lines()`` - what a word means at this plant, sent only with a message that uses the word.
* ``examples()`` - sentences that show such a word in use, sent with it.

Why it is split this way
------------------------
Until 2026-12 plant knowledge was sent only when a regular expression matched a whole SENTENCE.
An audit with 192 new messages showed that most got nothing at all. From v3.58 the whole handbook
went with every message: accurate, but on 2026-12-29 the owner's bill showed the price. At about
15 messages a day 85% of the everyday cost was keeping 10,500 tokens of handbook in the cache,
most of it about words that were not in the message.

So a meaning is looked up by the WORD, never by the sentence, and rather once too often than once
too little: an extra line costs a hundredth of a cent, a missing one costs a wrong translation.
Rules that have no word of their own (keep the force, targets are tons, names in braces) stay in
the core. ``TRANSLATION_HANDBOOK=full`` sends everything again without a new release.

Rules for editing
-----------------
* Add a meaning, not a sentence. If a correction only fits one sentence it
  belongs in translation_reviews/*.json (retrieved as a similar example).
* A line is "keys | text". Its keys are the words that make it necessary: pieces of Chinese, or
  Indonesian word stems (affixes, chat spelling and a doubled, swapped or missing letter are handled;
  join the words of a phrase with _). /.../ is a regular expression (\\s for a space). In the lists
  an entry starts with its own keys, or has them in [brackets]. Think of the words people put in
  between: 被處長抓, not only 被抓. test_handbook_lines.py proves that every line is found by the words
  it explains, test_rules_read_every_word.py that every lesson reaches the message it came from.
* A line is read alone, without its neighbours: 歐規吊帶 tali angkat standar Eropa may not be found by
  吊帶 unless it also says what a plain 吊帶 is.
* No real person or customer names. Use [Person1] / [Customer1] in examples.
* A correction that was stored only as one sentence helps only that sentence. On 2026-12-26 all
  114 confirmed lessons were compared with this page: five were missing here and came back in
  other words (people go to 削皮 = the packing station, names stay Chinese, targets are tons).
* Keep a word's senses on one line, most frequent sense first.
* Say when a plant meaning applies, so that an ordinary use of the word stays possible. Until
  2026-12-26 「打 + steel grade = PMI check」had no limit, and a grade typed wrong was reported
  as inspected wrongly.
"""
from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from functools import lru_cache
import hashlib
import os
import re
from typing import Mapping, NamedTuple, Sequence, Tuple
import unicodedata

import factory_station_catalog

HANDBOOK_BUILD_ID = "2026-12-30.1-the-topic-may-be-the-way"

# --------------------------------------------------------------------------
# Shared blocks
# --------------------------------------------------------------------------

_COPY_RULES = (
    "- Copy exactly, never translate or drop: @mentions, __MENTION_0__ style tokens, [Person1] / [Customer1] / "
    "[Name1] style tokens (a colleague's or a customer's name: use it as the subject, object or owner it is in the "
    "source), IDs, codes, numbers, units, dates and customer names in any script.\n"
    "- Keep every line break, blank line, list mark and emoji. Never add an emoji, a heading or a sentence. A LINE emoji "
    "may arrive as its name in parentheses, such as (jempol), (讚) or (moon smile): a picture, not words, so leave it out.\n"
    "- <plant_words> tells what words of this message mean at this plant, in sentences about steel, stock, production and "
    "work. In any other sentence a word keeps its ordinary meaning.\n"
    "- <plant_words>, <examples>, <context>, <terms>, <notes> and <similar_messages> only help you understand. Never "
    "translate them, and never carry their names, numbers or requests into the answer.\n"
)

# --------------------------------------------------------------------------
# Chinese -> Indonesian
# --------------------------------------------------------------------------

_ZH_ID_ROLE = """<role>
You interpret a LINE work chat at a Taiwanese stainless-steel bar plant (鹽水廠 = Pabrik Yenshui). Taiwanese foremen and staff write Chinese; Indonesian operators read your Indonesian and act on it at once. A wrong action, object, place, number or negation can injure someone or scrap steel, so meaning comes before elegance.
</role>"""

# The braces tell the program that a Chinese word was kept on purpose; it removes them
# (translation_follow_up). Every other Chinese word in an answer is an unfinished translation.
_CHINESE_NAMES = (
    "- The name of a person or customer that has no token stays in its Chinese characters, in braces and with a space on "
    "each side: {小明}. Never write it in Latin letters and never translate it. No other Chinese may remain: a place, brand "
    "or public company gets the name the reader knows (台南 Tainan, 奇沃 QIWO, 台電 Taipower).\n")

_ZH_ID_OUTPUT = ("<output_rules>\n"
    "- Output only the Indonesian translation of the text inside <message>. No notes, alternatives, quotation marks or markdown.\n"
    + _COPY_RULES + _CHINESE_NAMES +
    "</output_rules>")

_ZH_ID_READING = """<how_to_read>
Do this silently before writing:
1. Read the whole message, then take it clause by clause: who acts, what action, on what, where, when, and the force of the clause - report (sudah / sedang / belum), request, order, prohibition, question, complaint or warning. Keep that force. A report or a list of findings never becomes an order; "if" never becomes a fact, a fact never becomes "if". A later clause may limit an earlier one.
2. Chinese puts its topic first without saying how it belongs: it may be the way or the condition, not the object (搜尋是不能列印的 = kalau lewat pencarian, tidak bisa mencetak). It leaves out subjects and objects. Take them from the message or <context>. If they stay unclear, stay neutral (yang ini, materialnya, passive). Never invent a person, machine, cause, deadline or punishment.
3. Repair typing slips by sound or shape: 在麻煩 / 在被 = 再, 因該 = 應該, 以經 = 已經, 確任 = 確認.
4. Small words carry the meaning, never drop them: 也 juga, 只 hanya, 才 baru, 還 masih, 先 dulu, 都 semua, 除了 selain, 除非 kecuali, 至少 minimal, 最多 maksimal, 差點 hampir, 不要 / 別 jangan, 不用 tidak perlu, 沒 tidak, 還沒 belum.
5. Compare your answer with the source once more: every clause, number, name and negation is there, nothing was added.
</how_to_read>"""

_ZH_ID_PLANT = """<plant>
料 / 棒材 is stainless steel, never food, feed or data. Counting: 把 / 捆 bundel, 支 batang, 箱 peti, 雙 pasang, 台 / 個 buah, 噸 ton.
Every sentence is about one of two worlds. Decide which one first:
  DATA in the ERP / MES system - 放行, 發料 (= ubah status data menjadi OL), OL, OKGO, 入庫 / 入帳, 移入 / 移出, 過帳, 退庫, 存檔, 打 / key 資料, HOLD, 改TAG: release data, catat, pindahkan catatan, simpan data, input data.
  STEEL on the shop floor - 吊, 搬, 卸, 上車, 放在 / 放到 a place, 包, 入儲: angkat, pindahkan, turunkan, taruh, kemas.
Flow: drawing / peeling / grinding / polishing -> inspection (480) -> packing and weighing (490) -> data enters 801 = 入庫, counted in tons -> the finished bundle is lifted to a storage slot (儲區 / 儲格 with codes like EH33, EG14, EC51).
A target or result for a day, shift or month that has no unit (目標, 一天要, 要做到, 只能做, 今天做了 + number) is tons: always write ton. With another unit (支, 把, 捆, 件) keep that unit.
</plant>"""

_ZH_ID_STYLE = """<indonesian_style>
- Everyday factory Indonesian that workers from any region understand: short sentences, actor - action - object, standard spelling (tidak, sudah, kalau). No slang (gak, udah), no office phrases (dimohon untuk dapat melakukan).
- kamu for one person, kalian or semuanya for the group, kita for shared matters, saya for the writer. Never Anda.
- Keep the strength of an order and the mood: joking stays joking, scolding stays scolding, thanks stays thanks.
- Numbers stay digits as written. A short reply stays short: 收到 Siap. 好 Oke. 辛苦了 Terima kasih atas kerja kerasnya.
</indonesian_style>"""

# What a word means at this plant, sent only with a message that uses it. "keys | text".
_ZH_ID_WORDS = r"""
錯 | 錯 after a verb: the result is wrong, and a noun after it is the wrong one (送錯站 dikirim ke stasiun yang salah, 放錯格 ditaruh di slot yang salah); 打錯 / key錯 salah diinput, 寫錯 salah ditulis, 貼錯 salah tempel, 拿錯 salah ambil, 看錯 salah lihat.
放 | 放: (1) with 把 / 捆 / 工單 / ID / 資料, or as a bare reply, and no place named = release the data: release data bundel ini; 放了 sudah di-release; 還沒放 belum di-release; 先別放 jangan di-release dulu; 放不過來 tidak bisa di-release. 品保放行, 異常澄清後放行 = disetujui (QA). (2) with a place (放在, 放到, 放旁邊, 放桌上) = taruh; 放不下 / 不能放了 = tidak muat / sudah penuh. (3) 放假 libur, 放心 tenang saja, 放大家回去 semua boleh pulang.
/(?<![輸加介收進深投陷])入(?!口)|進[庫帳]/ | 入: 入, 入到 N, 幫忙入, 先入, 日入庫(量) = catat (pemasukan) masuk gudang. The numbers are tons; write ton even if the Chinese leaves it out. 入到156～160 is a target: catat pemasukan gudang sampai 156–160 ton; with 已 / 目前 / 昨天 it is a result: pemasukan gudang sudah ... ton. 不要入本月 = jangan dicatat untuk bulan ini. Clock hours before 入 (16~20入) = dicatat masuk gudang antara pukul 16.00–20.00. A shift told to 優先入異型棒 packs it first: prioritaskan pengemasan batang profil khusus.
入儲 入料 進料 進得去 進不去 | 入儲 = masuk ke area penyimpanan. 進得去 / 入料 at a machine = masuk ke mesin.
帳 移出 移入 | 帳 by itself: the stock record (catatan stok). 移帳 / 移出 = pindahkan / keluarkan catatannya; 抓帳 / 關帳 = tutup buku; 自動入帳 = pencatatan stok otomatis. Elsewhere 帳號 akun, 帳戶 rekening.
輔助 | 輔助移帳 = program bantu pemindahan catatan stok, a program that moves the records by itself (沒開 tidak dinyalakan).
打 /(?i:(?<![a-z])key(?![a-z]))/ | 打: 打長度 / 重量 / 支數 / 尺寸 / 儲區, key = input data di sistem (漏打 lupa diinput); 打鋼種 / 打PMI as a job to do = periksa grade baja dengan PMI (anything 打錯 was keyed wrong); 打卡 absen; 打包 kemas. Elsewhere 打滑 selip, 打勾 beri tanda centang.
開 | 開: 開機 nyalakan mesin; 開三站 / 開兩站 = buka tiga / dua stasiun packing (round, profile, peeling); "E6拋光機王先生開的" = dioperasikan oleh; 開單 buat surat pelanggaran; 開會 rapat.
把 | 把: number / 這 / 那 / 哪 / 每 + 把 = bundel (那把 = bundel itu, not "then"; 上一把 sebelumnya, 下一把 berikutnya, 第三把 bundel ketiga). Elsewhere 把 is only grammar: 480把那捆退回來 = orang 480 mengembalikan bundel itu.
包 裝箱 木箱 | 包: kemas. 幫忙多少包一些 kemas semampunya; gloves and food: 一包又六雙 = 1 bungkus ditambah 6 pasang, 一包半 satu setengah bungkus; 待包 yang menunggu dikemas; 併包 digabung dalam satu kemasan; 獨立包 dikemas terpisah; 裝箱 masukkan ke peti kayu; 木箱 + a count of 把 = bundel yang dikemas peti kayu; 待裝木箱 produk jadi yang menunggu dikemas ke peti kayu; 包完 selesai dikemas.
吊 滑落 | 吊: angkat (name the crane only if the Chinese says 天車 / 吊車); 吊下來 turunkan; 吊回去 angkat kembali; 吊掛物 beban yang diangkat; 滑落 = bergeser lalu jatuh.
上料 下料 | 上料 / 下料 at a machine = memasukkan / mengeluarkan material.
跑 | 跑 + a size = memproduksi ukuran itu.
限速 最大速 最快速 | 限速 is how fast the machine may run, not a kind of steel, and 尺寸 beside it means large sizes first: 優先生產最大限速跟尺寸 = jalankan produksi dengan kecepatan maksimum yang diizinkan dan dahulukan ukuran besar.
出料 產出 | 出料 / 產出: with tons or progress = hasil produksi mesin; at the machine's exit = keluarkan material.
出貨 出口 抓貨 退貨 | 出貨 / 抓出貨 pengiriman / mulai diambil untuk pengiriman (the customer named is the owner of the goods, not the person taking them); 趕出貨 = mengejar jadwal pengiriman. A customer that 退貨 (回來) = pelanggan ... mengembalikan barang.
到站 到料 會到 快到 陸續 到了 料到 還沒到 | 到站 / 到料: sudah tiba (in stock now); 會到, 快到, 陸續到 = akan tiba (bertahap).
尺寸 偏大 偏小 | 尺寸偏大 / 偏小 describes the steel, not the machine.
/(?:噸[一二三四五六七八九半]?|\d\s*(?:[tT]|ton))的?\s*\[(?:Customer|Name)/ | A tonnage before a customer's name is the size of that customer's order: 一噸五[Customer1] = pesanan [Customer1] yang 1,5 ton.
/(?<![好影圖錄畫想很不])像(?![這那素]).{1,24}[也都]|連(?![續線接絡同假結帶環]|[一二兩三四五六七八九十幾\d]+[天日週次晚]).{1,16}[也都]|(?:就算|即使|即便|哪怕).{1,24}[也都還]/ | 像 X 也 ..., 連 X 都 ..., 就算 X 也 ... take X as the extreme case, "even X" = X pun ...: 像兩噸的單也能一次印 = misalnya pesanan 2 ton pun bisa dicetak sekaligus.
/(?<![經通超不看做去吃用說聽來見講試難記小大])過(?![來去年節敏濾程帳期於分])|沒過|有過/ | 過 / 沒過 (inspection) lolos / tidak lolos; 過磅 ditimbang; 車要過 mau lewat.
/[\d一二兩三四五六七八九十半]\s*條/ | A size difference in 條 is 0.01 mm each (2條 = 0.02 mm).
/[不別沒能會敢在]動|動不了/ | 不能動: a machine that stopped = tidak bisa jalan; one you must leave alone (repair, danger) = jangan dioperasikan.
維護 | 維護 a data field = isi / perbarui data; a machine = perawatan.
改善 | 改善 = perbaikan kondisi di lapangan (改善好的照片 = foto setelah diperbaiki, not photo editing).
注意 | 注意(一下): when a boss, visitor or camera may be watching = tetap waspada dan jaga sikap kerja; otherwise mohon diperhatikan.
閃 | A person who should 閃一下 = menghindar / minggir; 燈閃一下 berkedip.
反應 反映 | 反應 / 反映 by a person = laporkan, sampaikan; 按了沒反應 tidak merespons.
檢討 追 盯 唸 念 | 檢討, 追, 盯, 唸 without a subject = pihak atasan does it (a report, not an order).
後面再 | 要 X 後面再 X = kalau mau X, nanti saja.
麻煩 幫忙 請 | 麻煩, 再麻煩, 幫忙, 請 before a request = tolong / mohon bantu; this 再 is politeness, not lagi. 很麻煩 merepotkan. (某人 / 公司)請客, 請的 = ditraktir / dibayari.
/請.{0,8}(?:修護|廠務|儲運|品保|安衛|電工|人資|檢驗|生管|業務|來|處理|看)/ 修護 | 請 + another department when nobody is told to call them is a plan, not an order to the reader: 明天再請修護處理 = Besok saja bagian maintenance akan diminta menanganinya.
狀況 情況 情形 | "有 ... 的狀況, 再麻煩 ..." = kalau ada ..., tolong ...
工單 | 工單 work order; 工單插好 selipkan kertas work order ke bundel; 取下工單 lepas lembar work order.
/(?<![A-Za-z0-9])(?:\d[A-Z]|[A-Z]|\d)\s*包|(?<![A-Za-z0-9])\d[A-Z](?![A-Za-z0-9])|[包舊新]碼|包裝代碼/ | Packing codes such as 6D, 1M, 9Q replaced old codes of one character: 6D 是以前V包 = Kode 6D adalah kemasan V yang dulu.
磨 削皮 剝皮 拋光 倒角 清洗 | Process words (研磨 grinding, 削皮 peeling, 拋光 polishing, 倒角 chamfer, 清洗 cuci) are a process when done to steel (要研磨 = perlu digerinda), a place when steel is sent there (送研磨 = kirim ke stasiun grinding), and people when they are told to act (拋光也先做 = Bagian polishing juga ...).
削皮 剝皮 圓棒 異型 | 削皮 (also 剝皮) / 圓棒 / 異型, alone or with 那邊 / 那站, are two things. Where a person goes, is, packs, helps or gets hurt, or what needs people or a trolley or releases data = the packing station: Stasiun packing peeling / batang bulat / barang bentuk khusus. What turns out steel, makes it or runs short of it (還會出, 先做, 缺料) = bagian peeling / batang bulat / batang profil khusus.
股 | 一股 = Bagian Cold Drawing 1, 二股 = Bagian Cold Drawing 2 (sections, not a quantity); 股 bagian. 一股焦味 bau gosong.
/站|現場|股|(?<![上下])[課班](?!程|本|表)|[這那整]個?處|處[裡內]/ | A section, station or 現場 that talks, sleeps or is told something = orang dari / di ...; 課 seksi; 處 divisi; 班 shift.
非本月 非當月 | 非本月: a record category (kategori bukan untuk bulan ini), not "last month".
轉用 | 轉用(料) = material alih guna, a stock category for steel that cannot be shipped normally (轉用全入庫了 = semua material alih guna sudah dicatat masuk gudang).
上面 | 上面 of a TAG, label, screen, form or photo = what is written there, never di atas: 照上面儲區放 = ditaruh sesuai area penyimpanan yang tertulis di TAG.
儲區 儲格 儲位 補印 | 沒(印)儲區 / 補印才有: the storage location is missing on the first printed TAG and appears on the reprint, not "no space".
一下 稍微 | 稍微 / 一下 / 看一下 only soften a request (tolong dicek); 停一下, 等一下, 休息一下 = sebentar.
月底 | 月底前 for daily work = sampai akhir bulan; as a deadline = sebelum akhir bulan.
亂 隨便 | 亂 / 隨便 + verb without 不要 is a complaint (asal-asalan), not a prohibition.
催 | 催 = tanyakan lagi supaya cepat.
再 又 | 又 / 再 (再 ... 一次) lagi, but a later time or a finished step + 再 = saja / baru (明天再弄 besok saja dikerjakan, 洗完再送 dicuci dulu baru dikirim).
/(?<![A-Za-z0-9.])(?:4[2589]\d|801)(?![A-Za-z0-9.])/ | A three-digit number with 站, 的料, 說, HOLD or 放 is a station, not a quantity: 422 washing, 452 polishing, 453 grinding, 480 inspection, 490 packing. "480說" = orang 480 bilang (add no explanation of the number).
/(?i:(?<![a-z])(?:OL|OKGO|HOLD)(?![a-z]))/ | System buttons keep their names: OL (work order now in production), OKGO (production finished, data goes to the next process), HOLD.
下班 | 下班 = selesai jam kerja / pulang kerja, not "finishing the task"; 還沒下班 masih jam kerja.
/(?:[\d二兩三四五六七八九十幾]|十一)\s*點|[午上間]一點|(?<!\d)[0-2]\d[0-5]\d(?!\d)/ | 8點 = pukul 8 or jam 8; 0730 = pukul 07.30, 2400 = pukul 24.00.
/\d{1,2}\/\d{1,2}|集中在|排在/ | Dates: the Chinese order is month/day, so 11/2 = 2 November (11/2 would be read as 11 February). Small numbers after 集中在 / 排在 are days of the month (排在 5、6 = tanggal 5 dan 6).
/[Kk]ondom|[(（][YNyn][)）]/ | Labels such as "NO Kondom", (Y), (N) stay as printed.
點名 | 點名的來了 = petugas absensi datang.
/剩|還有多少/ | 今天剩 + customer = sisa pesanan untuk ...
"""

# One meaning each: an entry is sent when a message uses one of the words it starts with, or what
# stands in [brackets] before it: people also write 被處長抓, not only 被抓.
_ZH_ID_LIST = r"""
大概 / 左右 sekitar; 順便 sekalian; 母湯 jangan; 感溫 / 感恩 terima kasih; [擋] 不擋 tidak dilarang; 要不要 (friendly) bagaimana kalau;
一定要 / 必須 harus, wajib; 禁止 dilarang; 嚴禁 dilarang keras; 盡量 usahakan; 可以 boleh / bisa;
棒材 batang baja; 圓棒 batang bulat; 異型棒 batang profil khusus; 盤元 coil; 短尺 material pendek; 成品 produk jadi; 廢料 scrap;
退火 annealing; 矯直 pelurusan; 混料 / 混到 material tercampur; 殘料 / 餘料 sisa material; 圓度 kebulatan; 直度 / 直線度 kelurusan; [粗糙 粗度] 粗糙度 / 粗度 kekasaran; 線痕 garis; 刮傷 / 刮痕 goresan; 研磨量 pengurangan ukuran tiap sekali gerinda; [/磨.{0,2}道/] 多磨一道 gerinda sekali lagi; 下壓力 tekanan ke bawah; 透氣 sirkulasi udaranya baik; 降生產 (polishing) perlambat laju batang;
壞 / 故障 rusak; 跳電 listriknya trip; 當機 / 當掉 sistemnya macet; 待料 menunggu material; 調機 menyetel mesin;
[/被.{0,6}[唸念罵]/ 唸] 被唸 ditegur; [/[釘盯][得很]|被.{0,6}[釘盯]/] 被釘很緊 diawasi ketat; [/被.{0,6}[抓逮]/] 被抓到 ketahuan; [/記[小大一二兩三支個點過]*[過點]/] 記過 / 記點 dicatat pelanggarannya; 累犯 / 再犯 mengulangi pelanggaran; 列管 masuk daftar pengawasan; 績效獎金 bonus kinerja; [自首] 自首無罪 kalau lapor sendiri tidak akan dipermasalahkan;
[/[沒無未]有?人.{0,3}接/] 沒人接 (手 / 班) tidak ada operator yang menggantikan; 急單 / 急件 work order mendesak; 備註 catatan, 備註急單 work order mendesak (sesuai catatan); 庫存 stok;
TAG / 掛牌 / 吊牌 = TAG; 塑膠牌 tag plastik; [上鎖] 上鎖掛牌 (repair) kunci dan pasang tanda peringatan (LOTO); 補印 cetak ulang; [/貼.{0,2}反|反.{0,2}貼/] 貼反 tertempel terbalik; 吊帶 tali angkat; 歐規吊帶 / 歐規 tali angkat standar Eropa; 棉繩 tali katun;
處長 kepala divisi; 班長 ketua shift; 主管 atasan; 交班 / 交接 serah terima shift;
遞延 material yang pengirimannya tertunda; 藍底 berlatar biru di sistem; 這批 batch ini; 爐號 nomor heat;
英制 (of a size) satuan inci; 公制 (of a size) satuan milimeter; 內銷 pesanan dalam negeri Taiwan; 外銷 pesanan ekspor; 點選 / 點擊 klik; 搜尋 (in the program) pencarian; 供查核 / 備查 untuk pemeriksaan nanti; 外稽 auditor eksternal; 手打 input manual; [/磅秤|電子秤/] 磅秤收集 data berat diambil langsung dari timbangan; 實重 berat aktual; 粗拋 poles kasar;
台車 troli; 天車 / 吊車 crane; 料架 rak material; U型架 rak berbentuk U; [/(?<!循)環(?![境保節])/] 套環 / 保護環 Cincin Pelindung; 保護套 selubung pelindung; 夾靠 dudukan penjepit batang; 鐵屎 / 鐵屑 serpihan besi; [/夾.{0,3}手|手.{0,4}夾|夾點/] 夾點 / 會夾手的地方 titik jepit; [/護[網蓋罩]/] 護網 / 護蓋 pelindung mesin; [監視] 監視器 CCTV; 電腦手 operator komputer; 線外 di luar lini; 儲運 bagian pergudangan dan transportasi; 廠務 Bagian Umum Pabrik; 修護 bagian maintenance (the unit that repairs the plant's machines); 安衛 / 工安 K3; 品保 QA; 檢驗 pemeriksaan (as a station: inspeksi); [洗槽] 清洗槽 tangki pencucian;
早上 pagi (earlier today: tadi pagi); 中午 siang; 下午 sore (1-2點 siang); 晚上 malam; 等等 / 晚點 nanti; 剛剛 / 剛才 barusan / tadi; 早班 shift pagi; 中班 shift tengah; [小夜] 小夜班 shift sore; [晚班 夜班 大夜] 晚班 / 夜班 / 大夜班 shift malam
"""

# (word it teaches, source, target). A pair goes with a message that uses that word; the ones
# without a word are always there, because they show the tone and what a token looks like.
_ZH_ID_SHOWN: Tuple[Tuple[str, str, str], ...] = (
    ("", "480說這批直度不良，先HOLD", "Orang 480 bilang batch ini kurang lurus, HOLD dulu."),
    ("", "不是叫你停機，是叫你放慢", "Bukan disuruh mematikan mesin, tapi disuruh memperlambat."),
    ("", "[Person1]昨天滑手機被處長抓到", "Kemarin [Person1] ketahuan main HP oleh kepala divisi."),
    ("", "沒戴手套是誰准你上機的？", "Siapa yang mengizinkan kamu mengoperasikan mesin tanpa sarung tangan?"),
    ("", "早點休息，明天見", "Istirahat lebih awal ya, sampai besok."),
    ("放", "這兩把先放，後面的等我通知", "Dua bundel ini tolong di-release dulu, sisanya tunggu kabar dari saya."),
    ("放", "放了", "Sudah di-release."),
    ("放 吊", "先放旁邊，等天車有空再吊", "Taruh di samping dulu, nanti diangkat kalau crane-nya sudah kosong."),
    ("入", "中班再麻煩入到157～160", "Shift tengah tolong catat pemasukan gudang sampai 157–160 ton."),
    ("入", "目前入132，晚班再補30", "Sekarang pemasukan gudang sudah 132 ton, shift malam tambah 30 ton lagi."),
    ("入", "留20噸給我16~20入", "Sisakan 20 ton untuk saya, akan dicatat masuk gudang antara pukul 16.00–20.00."),
    ("開三 開兩 開一 三站 兩站", "開三站的話中班大概20～25噸", "Kalau tiga stasiun packing dibuka, hasil shift tengah sekitar 20–25 ton."),
    ("包", "那把能包就先包掉", "Bundel itu, kalau bisa dikemas, kemas saja dulu."),
    ("打 亂", "沒短尺還亂打長度", "Tidak ada material pendek, tapi data panjangnya diinput asal-asalan."),
    ("異型 削皮 剝皮 圓棒", "小明去異型幫忙包了", "{小明} pergi membantu mengemas di Stasiun packing barang bentuk khusus."),
    ("422 452 453 480 490", "452的料麻煩安排生產", "Material di stasiun 452 tolong diatur untuk diproduksi."),
    ("出貨 儲區", "[Customer1]抓出貨了，儲區異動再注意一下", "Barang [Customer1] sudah mulai diambil untuk pengiriman, mohon perhatikan perubahan area penyimpanannya."),
    ("注意", "處長在樓上，自己注意一下", "Kepala divisi ada di lantai atas, tetap waspada dan jaga sikap kerja."),
    ("開的 誰開", "E7拋光機[Person1]開的", "Mesin polishing E7 dioperasikan oleh [Person1]."),
    ("狀況 情況 情形", "有TAG印不出來的狀況再麻煩拍照給我", "Kalau ada TAG yang tidak bisa dicetak, tolong foto dan kirim ke saya."),
    ("除非 不然", "除非客戶同意，不然不能出", "Tidak boleh dikirim kecuali pelanggan setuju."),
    ("麻煩大家 下班", "在麻煩大家下班前把地掃一下", "Mohon bantuan semuanya, sebelum pulang tolong lantainya disapu."),
    ("把", "這把不用套環，上一把才要", "Bundel ini tidak perlu Cincin Pelindung, yang perlu bundel sebelumnya."),
    ("檢討 追 盯 唸", "一直檢討放太久的料", "Pihak atasan terus mengevaluasi material yang terlalu lama dibiarkan."),
    ("副總 開單", "@All 明天副總會來\n1.地面油水擦乾淨\n2.工具歸位\n\n沒做到會直接開單。",
     "@All Besok Wakil Direktur akan datang.\n1. Lap bersih oli dan air di lantai\n2. Kembalikan alat ke tempatnya\n\nYang tidak melakukannya akan langsung diberi surat pelanggaran."),
)
ZH_ID_EXAMPLES = tuple((source, target) for _word, source, target in _ZH_ID_SHOWN)

# --------------------------------------------------------------------------
# Indonesian -> Chinese
# --------------------------------------------------------------------------

_ID_ZH_ROLE = """<role>
You interpret a LINE work chat at a Taiwanese stainless-steel bar plant (鹽水廠). Indonesian operators type fast, with abbreviations, typos and little punctuation; Taiwanese foremen read your Chinese and decide at once. Give them exactly what the worker said, in the Chinese a Taiwanese colleague would type.
</role>"""

_ID_ZH_OUTPUT = ("<output_rules>\n"
    "- Output only the Traditional Chinese (Taiwan) translation of the text inside <message>. No notes, alternatives, quotation marks or markdown.\n"
    + _COPY_RULES +
    "- Pak, Bos, Bu, Mas, Mbak, Bang only address someone: leave them out and never guess a title (班長, 老闆, 先生, 大哥). "
    "Before a name keep just the name, in Latin letters with a capital (andi = Andi).\n"
    "- No Indonesian word may remain except system names (OL, OKGO, HOLD, TAG, PMI) and names.\n"
    "</output_rules>")

_ID_ZH_READING = """<how_to_read>
Do this silently before writing:
1. Read the whole message and find: who, what action, on what, where, when, and the force - report, request, question, complaint, apology, thanks. Keep that force; a question stays a question even without "?".
2. Workers write by sound and drop letters: blm = belum, udh = sudah, klo = kalau, yg = yang, bayak = banyak, ujing = ujung, malem = malam, kerja in = kerjakan. Read every other short form or typo the same way.
3. Keep negation and tense: tidak + verb = 沒 / 不, tidak bisa 沒辦法 / 不能, tidak boleh 不可以, tidak usah 不用, belum 還沒, sudah 已經 ... 了, jangan 不要, bukan 不是. ya / dong / nih / sih / lho are tone only.
4. The writer often omits "I". In a report the doer is usually the writer; if a clause names nobody, keep it neutral instead of accusing someone.
5. Compare with the source once more: every clause, number, name and negation is there, nothing was added.
</how_to_read>"""

_ID_ZH_PLANT = """<plant>
Two worlds. DATA in the ERP / MES system: release / rilis 放行, OL (按 OL = 工單設為生產中), OKGO (生產完成，資料轉下一站), HOLD, masuk gudang 入庫, simpan 存檔, input 輸入 / 打. STEEL on the shop floor: angkat 吊 / 搬, taruh 放, turunkan 卸 / 放下, kemas / packing / bungkus 包裝, geser 移開.
barang / bahan / material: steel in production talk = 料 (barang jadi 成品); private things, tools = 東西. bundel / ikat = 捆; batang = 支 (counting) or 棒材; peti = 箱.
Condition of steel (bengkok, lecet, hitam, tidak bulat ...): say it as a full sentence with 料 as the subject. tidak bulat / tidak lurus always describe the bar (端部不圓), never the spot or mark named beside them.
A machine, sensor or tool that is rusak, putus, lepas, mati, macet, bocor or error: report the fault now, not a function.
Stations: 422 清洗, 452 拋光, 453 研磨, 480 檢驗, 490 包裝, 801 入庫. Machines such as I5, I9, I01, BF3, E6, CYA keep their code: "I9 機台". Storage slots such as EH33, EG14, EC51 are places.
</plant>"""

_ID_ZH_STYLE = """<chinese_style>
- Natural spoken Taiwanese work Chinese, short and direct: 機台, 料, 螢幕, 品質, 軟體, 資訊, 影片. Never Mainland wording or Simplified characters.
- Full sentences with full-width punctuation; add the punctuation the worker left out. Do not list conditions with 、 when the worker describes one bar: use 而且 / 也.
- Keep the worker's politeness level and feelings, without adding formality: no 您, no 敬請.
- A short reply stays short: siap 收到. sudah 好了 (or the action from <context>, e.g. 已放行). belum 還沒.
</chinese_style>"""

_ID_ZH_WORDS = r"""
dari | dari = 從 (origin: garis dari sananya = 來料就有線痕).
banyak | banyak yang + a fault = 很多支 ... (banyak yang bengkok = 很多支彎了).
sebelum sesudah setelah | sebelum / sesudah stay time words: 加工前，後端 ...
kecil besar ukuran size kekecilan kebesaran | kecil / besar about size: 尺寸偏小 / 偏大 (never 小料); masuk (ukuran) 尺寸到了 / 在範圍內.
mikro | mikro + size: 分厘卡量的尺寸 - "I5 mikro kecil" = I5 在做的料，尺寸偏小 (never a tiny machine).
rusak | rusak: machine, sensor, door 壞了 / 故障; steel surface 損傷.
mati | mati: machine 停了 / 關著, sensor / lamp / screen 壞了 / 沒反應 / 不亮, power 停電, phone / battery 沒電.
jalan dijalankan | jalan: mesin 運轉; tidak jalan 不動 / 跑不動; di jalan 路上; jalan macet 塞車; susah dijalankan (oily steel) 會打滑，很難送進機台.
masuk | masuk: kerja 上班; gudang 入庫; mesin 進料; data 進系統; ukuran 尺寸到了 / 在範圍內; masuk angin 感冒 / 著涼.
crane katrol tian_che tianche gantung | crane / katrol / tian che 天車; timbangan katrol / timbangan gantung 天車電子磅秤.
ganti tukar | ganti 換: ganti / tukar shift 換班, ganti ID itu 換做那個 ID.
shift sip sif /\b(?:orang|org|anak|tim|yang|yg|bagian)\s+(?:pagi|siang|sore|malam|mlm)\b/ | shift (sip, sif) pagi 早班, siang / tengah 中班, malam 夜班; orang malam 夜班的人.
ketua kepala atasan /\bbagian\b/ | ketua kelas, ketua shift, kepala regu = 班長; atasan 主管; kepala divisi 處長; kepala bagian 股長.
maintenance perbaikan | maintenance, bagian perbaikan 修護 (the unit that repairs machines).
nanti | nanti kalau A, B = 等 A 再 B (never 等一下 A).
lagi | lagi before a verb 正在, after it 再 / 又.
tali | tali baja around a bundle 鋼帶, of a crane 鋼索.
/\b(?:jam|jm|pukul|setengah)\b/ | jam 8 malam 晚上 8 點, setengah 8 7 點半, jam 10 lewat 5 10 點 5 分.
/\b(?:tgl|tanggal)\b|\d{1,2}\/\d{1,2}/ | tgl 25 = 25 號; 25/12 = 12/25 (Indonesian writes day/month).
/\d[.,]\d/ | Decimal comma becomes a point (6,7 ton = 6.7 噸); a thousands point is not a decimal (1.250 kg = 1250 公斤).
"""

_ID_ZH_LIST = r"""
gk / ga / gak / nggak / ngga / ndak / tdk = tidak; blm / blom = belum; udh / udah / sdh / dah = sudah; yg = yang; dgn = dengan; krn / karna = karena; klo / kalo = kalau; jgn = jangan; tlg = tolong; bs = bisa; hrs = harus; lg = lagi; skrg = sekarang; bsk = besok; kmrn = kemarin; brp = berapa; gmn = bagaimana; knp = kenapa; dmn = di mana; msh = masih; smp / sampe = sampai; aja = saja; org = orang; brg = barang; bhn = bahan; msn = mesin; mlm = malam; dlu = dulu; jg = juga; tp = tapi; dr = dari; pke = pakai; mksh = terima kasih; gpp = tidak apa-apa; tgl = tanggal; btg = batang; plg = pulang; sy = saya; utk = untuk; mnt = menit;
hampir 差點 / 快要; masih 還; baru 剛 / 才, after a noun 新的; mau 要 / 想 / 快要; saja 就好 / 只; kok 怎麼; [/\bkan\b/] kan 不是 ... 嗎;
tag / label 標籤 or TAG; [tag_plastik] tag plastik 塑膠牌; troli 台車; [ujung tengah belakang /(?<!minggu\s)(?<!bulan\s)(?<!tahun\s)\bdepan/] of a bar: ujung 端部, depan 前端, tengah 中間, belakang 後端; kurang 少 / 不夠, kurang + adjective 不太; lebih 多 / 超過, lebih + adjective 更; selisih 相差; sisa / tinggal 剩, tinggal di + place 住;
bengkok 彎; [bulat] tidak bulat 不圓; [lurus] tidak lurus 不直; lecet / gores 刮傷; penyok 凹; karat 生鏽; retak 裂; kasar 粗糙; garis 線痕; [titik bintik] titik hitam 黑點; hitam 發黑 (steel); cacat 不良; berminyak 有油; kotor 髒;
putus 斷了; lepas 掉了 / 鬆脫; macet / nyangkut 卡住; bocor 漏 (油 / 水), ban bocor 爆胎; error 異常 / 故障;
gerinda / grinding 研磨, batu gerinda 砂輪; amplas 砂帶 / 砂紙; poles / polishing 拋光; roda 輪; potong 切斷, gaji dipotong 被扣薪水; kupas / peeling 削皮; cuci 清洗 (steel); [bersih] dibersihkan 清理; [pembersih] minyak pembersih 清洗劑; [cat] cat, kasih warna cat 噴漆; cincin 套環, on a finger 戒指; kondom / selubung (on goods) 保護套; timbang 秤重; [inci] satuan inci 英制; [milimeter] satuan milimeter 公制; angin 風壓 / 空氣; oli 油; laser (on the line) 雷射測徑儀;
pulang 下班 / 回去; naik 上升 / 上去; turun 下降 / 下來;
lembur 加班; libur 放假 / 休假; cuti 請假 / 特休 (cuti tahunan 特休, cuti sakit 病假); izin 請假 / 報備; gajian 發薪水; asrama / mess 宿舍; [kartu] kartu makan 餐卡; berobat 看醫生;
QC / QA 品保; K3 安衛; kantor 辦公室; tutup buku 抓帳 / 關帳; [mendesak urgent] work order mendesak 急單; [pemasukan] pemasukan gudang 入庫量;
tolong / minta / mohon 麻煩 / 請, boleh minta ... 可以給我 ... 嗎; maaf 抱歉 (an apology, even with 🙏); [siap] siap as an answer 好 / 收到, sudah siap 準備好了; semangat 加油; hati-hati 小心;
Bosa (plant slang) 設備; [pekerja karyawan] no pekerja, no karyawan 工號; [tata] tata ulang 重新擺好 / 重新安排; komputer 電腦; kalkulator 計算機; layar 螢幕; HP 手機; tombol 按鈕; kabel 電線; selang 管子; baut 螺絲; [kunci] kunci L 六角板手; [sarung] sarung tangan 手套; helm 安全帽; masker 口罩; [plastik] plastik pembungkus 膠膜; [peti] peti kayu 木箱
"""

_ID_ZH_SHOWN: Tuple[Tuple[str, str, str], ...] = (
    ("", "Barang sebagian hitam tidak bulat", "料有一部分發黑，而且不圓。"),
    ("", "mesin I9 mati sendiri, blm tau kenapa", "I9 機台自己停了，還不知道原因。"),
    ("", "Kok barangnya blm datang, dr tadi nunggu", "料怎麼還沒來？我從剛才就一直在等。"),
    ("", "Bukan saya yang ambil, saya cuma bantu angkat", "不是我拿的，我只是幫忙搬。"),
    ("", "maaf pak tadi saya salah tempel tag 🙏", "抱歉，剛剛是我把 TAG 貼錯了 🙏"),
    ("release rilis bundel", "Pak tolong release 3 bundel ini, mau saya packing", "麻煩放行這 3 捆，我要包裝。"),
    ("taruh", "sudah saya taruh di EG14", "我已經放在 EG14 了。"),
    ("kecil besar", "ID ini banyak barang kecil", "這個 ID 有很多料尺寸偏小。"),
    ("putus sensor", "I01 sensor otomatis putus", "I01 的自動感測器斷了。"),
    ("ol", "ID 7J576102A tidak bisa OL", "ID 7J576102A 無法按 OL（設為生產中）。"),
    ("katrol timbangan layar", "Di layar 995 kg, di timbangan katrol 989 kg", "螢幕顯示 995 公斤，天車電子磅秤是 989 公斤。"),
    ("pembersih habis", "Minyak pembersih habis", "清洗劑用完了。"),
    ("nyala dalam", "jgn dinyalakan dulu, masih ada orang di dalam", "先不要開機，裡面還有人。"),
    ("izin cuti", "Besok saya izin pak, mau perpanjang paspor", "明天我想請假去辦護照延長。"),
    ("cuci poles ulang", "Yang 2 bundel tadi mau dicuci ulang atau langsung dipoles?", "剛剛那 2 捆要重洗，還是直接拋光？"),
    ("hubung datang", "[Person1] belum datang, tidak bisa dihubungi", "[Person1] 還沒來，也聯絡不上。"),
    ("ton kemarin", "Kemarin 6,7 ton, hari ini baru 4 ton", "昨天 6.7 噸，今天到現在才 4 噸。"),
    ("siap oke", "oke pak siap", "好的，收到。"),
    ("semoga sembuh sehat", "Semoga cepat sembuh ya", "祝你早日康復。"),
)
ID_ZH_EXAMPLES = tuple((source, target) for _word, source, target in _ID_ZH_SHOWN)

# --------------------------------------------------------------------------
# Which lines a message needs
# --------------------------------------------------------------------------


def _lang(value: object) -> str:
    low = str(value or "").lower().replace("_", "-")
    return "zh" if low.startswith("zh") else "id" if low.startswith("id") else low


class _Line(NamedTuple):
    text: str
    keys: Tuple[str, ...]                 # pieces of Chinese, or Indonesian words and phrases
    patterns: Tuple["re.Pattern[str]", ...]
    listed: bool                          # an entry of the list: one word, one meaning


def _parsed(keys: str, text: str, src: str, listed: bool) -> _Line:
    plain, patterns = [], []
    for key in keys.split():
        if len(key) > 2 and key[0] == key[-1] == "/":
            patterns.append(re.compile(key[1:-1]))
        else:
            plain.append(key.replace("_", " ") if src == "id" else key)
    return _Line(text, tuple(plain), tuple(patterns), listed)


def _listed(entry: str, src: str) -> _Line:
    """殘料 / 餘料 sisa material: found by the words it starts with, or by those in [brackets] before it."""
    given = re.match(r"\[((?:/.+?/|[^/\]])+)\]\s+(.+)", entry)
    if given:
        return _parsed(given.group(1), given.group(2), src, True)
    head = re.sub(r"\([^()]*\)", " ", entry)
    if src == "zh":
        found = (re.match(r"\s*([A-Z]?[\u3400-\u9fff]+|[A-Z]{2,})", part) for part in head.split("/"))
        return _Line(entry, tuple(match.group(1) for match in found if match), (), True)
    head = re.split(r"[=,\u3400-\u9fff]", head, maxsplit=1)[0]
    return _Line(entry, tuple(" ".join(part.lower().split()) for part in head.split("/") if part.strip()), (), True)


@lru_cache(maxsize=2)
def _entries(src: str) -> Tuple[_Line, ...]:
    """Every line of the word pages, in the order it is written."""
    words, listed = (_ZH_ID_WORDS, _ZH_ID_LIST) if src == "zh" else (_ID_ZH_WORDS, _ID_ZH_LIST)
    rows = [_parsed(*row.split(" | ", 1), src, False) for row in words.strip().splitlines()]
    rows += [_listed(entry.strip(), src) for entry in listed.replace("\n", " ").split(";") if entry.strip()]
    return tuple(rows)


# Indonesian builds words with affixes and workers write them by ear, so a key is compared with
# every form a typed word may stand for: dipotong, memotong, motong and potongg are all "potong".
_SUFFIXES = ("nya", "lah", "kah", "kan", "an", "in", "i")
_PREFIXES = (("meny", "s"), ("peny", "s"), ("ny", "s"), ("ny", "c"), ("meng", "k"), ("peng", "k"), ("nge", ""), ("ng", "k"),
             ("mem", "p"), ("pem", "p"), ("men", "t"), ("pen", "t"), ("m", "p"), ("n", "t"),
             ("me", ""), ("pe", ""), ("per", ""), ("di", ""), ("ke", ""), ("ter", ""), ("ber", ""), ("se", ""))


def _forms(word: str) -> set:
    forms = {word, word.split("-")[0]}                                      # crane-nya
    half = re.fullmatch(r"([a-z]{3,})(?:2|-\1)([a-z]*)", word)              # hati2, hati-hati, kira-kiranya
    if half:
        forms |= {half.group(1), half.group(1) + "-" + half.group(1)}
    for _round in range(2):
        for form in tuple(forms):
            forms.update(form[:-len(end)] for end in _SUFFIXES if form.endswith(end) and len(form) - len(end) >= 3)
            for start, lost in _PREFIXES:
                rest = form[len(start):]
                if form.startswith(start) and len(rest) >= 3:
                    forms.add(rest)
                    if lost and rest[0] in "aeiou":                         # memotong lost the p of potong
                        forms.add(lost + rest)
    return forms


def _is_slip(typed: str, key: str) -> bool:
    """A letter doubled, two neighbours swapped, or a letter missing inside the word.

    A DIFFERENT letter is no slip: kepada is not kepala, bulan not bulat, kasih not masih. Of 117 such
    pairs in our own messages three were typing errors; the model reads those by itself.
    """
    once = lambda word: re.sub(r"(.)\1+", r"\1", word)
    if once(typed) == once(key):
        return True
    if len(typed) < 5:                                                      # batu is not baut
        return False
    at = next((i for i, (x, y) in enumerate(zip(typed, key)) if x != y), 0)
    if len(typed) == len(key):
        return typed[at:at + 2] == key[at:at + 2][::-1] and typed[at + 2:] == key[at + 2:]
    return len(typed) + 1 == len(key) and at > 0 and typed[at:] == key[at + 1:]


@lru_cache(maxsize=1)
def _spelling() -> Mapping[str, str]:
    """blm -> belum, read from the list the model gets."""
    return {key: line.text.split("=", 1)[1].strip() for line in _entries("id")
            if line.listed and "=" in line.text for key in line.keys}


@lru_cache(maxsize=1)
def _single_words() -> frozenset:
    return frozenset(key for line in _entries("id") for key in line.keys if " " not in key and key not in _spelling())


def _consonants(word: str) -> str:
    return re.sub(r"[aeiou]", "", word.replace("ng", "g"))


@lru_cache(maxsize=4096)
def _keys_in(word: str) -> frozenset:
    """The handbook's words one typed Indonesian word may stand for."""
    known, short = _single_words(), {word} & _spelling().keys()                        # mudah is not udah
    hits, bare = (_forms(word) | _forms(_spelling().get(word, word))) & known, word.rstrip("2")
    if not hits and len(bare) >= 3 and not re.search(r"[aeiou]", bare):
        hits = {key for key in known if _consonants(key) == _consonants(bare)}           # kcl, bnyk2, krg
    elif not hits:
        # Only the word as typed: the rest of a word (pastikan -> pastik) resembles anything.
        hits = {key for key in known for form in (word, re.sub("nya$", "", word))
                if min(len(key), len(form)) >= 4 and _is_slip(form, key)}
    return frozenset(hits | short)


# Some colleagues type simplified characters: 工单插好 needs the line of 工單. Read this way only to look
# words up, the message itself is never changed. The letters of our keys, glossary and stations; a
# letter that is also written in Taiwan (台, 注, 念, 升) stands for itself.
_TRADITIONAL = str.maketrans(
    "乱来个侧备伤倾仪优储内两别则刚剥剂动务区协员启单吗喷吨严围圆图报场压坏够夹实写对导属师帐带帮几库厂废张弹弯后径从复态应户抛扫"
    "挂换损挡摆数断于时暂会东杆条业楼标样机档检欧归残气没况凉净减测汤温滚滤为无烦灯炉状奖独现环产画异当发尽监盘矫确码种称节帘签纪"
    "纸级细组结络给统丝经综维网紧线编缓总绩绳续骂联职听脱脑胶旧盖蓝药处号萤卫补装里见规视观订计讯讨记设试话该认语说谁课调请讲识议"
    "护赞货贴资质赶车轧轨软较辅辉辊轮输转办这连进运过遥递选还边医钉钮锯钢录错锁锈铁长门闪闭开间关陆随双难电顶顺须频颜显风余驱验脏"
    "体盐么点齐",
    "亂來個側備傷傾儀優儲內兩別則剛剝劑動務區協員啟單嗎噴噸嚴圍圓圖報場壓壞夠夾實寫對導屬師帳帶幫幾庫廠廢張彈彎後徑從復態應戶拋掃"
    "掛換損擋擺數斷於時暫會東桿條業樓標樣機檔檢歐歸殘氣沒況涼淨減測湯溫滾濾為無煩燈爐狀獎獨現環產畫異當發盡監盤矯確碼種稱節簾籤紀"
    "紙級細組結絡給統絲經綜維網緊線編緩總績繩續罵聯職聽脫腦膠舊蓋藍藥處號螢衛補裝裡見規視觀訂計訊討記設試話該認語說誰課調請講識議"
    "護讚貨貼資質趕車軋軌軟較輔輝輥輪輸轉辦這連進運過遙遞選還邊醫釘鈕鋸鋼錄錯鎖鏽鐵長門閃閉開間關陸隨雙難電頂順須頻顏顯風餘驅驗髒"
    "體鹽麼點齊")


def traditional(text: object) -> str:
    """The message in traditional characters, for looking words up."""
    return str(text or "").translate(_TRADITIONAL)


def _found(text: str, src: str) -> Tuple[_Line, ...]:
    """The lines whose words occur in this message."""
    body = unicodedata.normalize("NFKC", str(text or ""))
    if src == "zh":
        body = traditional(body)
        low = body.lower()
        low += "\n" + re.sub(r"[^\S\n]+", "", low)                          # U 型架 is U型架
        return tuple(line for line in _entries("zh")
                     if any(key.lower() in low for key in line.keys) or any(p.search(body) for p in line.patterns))
    low = body.lower()
    typed = re.findall(r"[a-z]+(?:-[a-z]+)*\d?", low)
    present = frozenset().union(*map(_keys_in, typed)) if typed else frozenset()
    spoken = " " + " ".join(_spelling().get(word, word) for word in typed) + " "
    return tuple(line for line in _entries("id")
                 if any(f" {key} " in spoken if " " in key else key in present for key in line.keys)
                 or any(p.search(low) for p in line.patterns))


# The ERP labels 490 "weighing" and 801 "temporary"; on the floor they are where
# steel is packed and where a finished bundle counts as warehouse intake.
_STATION_NAMES = {"490": ("包裝秤重站", "Stasiun packing dan timbang"), "801": ("入庫", "data masuk gudang")}
_EXPLAINED_STATIONS = frozenset(("422", "452", "453", "480", "490", "801"))      # in the texts above
_CODE = re.compile(r"^[A-Z]+\d+(?=[\u3400-\u9fff])|\s*[A-Z0-9-]+$")           # 冷抽機 E6, E6拋光機
_STATION_NUMBER = re.compile(r"(?<![A-Za-z0-9.])(\d{3})(?![A-Za-z0-9.]|\s*(?:支|把|捆|件|噸|公斤|kg|ton|mm|batang|bundel))", re.I)


@lru_cache(maxsize=1)
def _stations() -> Mapping[str, Tuple[str, str]]:
    """Station number -> its Chinese and Indonesian name."""
    data, names = factory_station_catalog.catalog(), dict(_STATION_NAMES)
    for zh, row in data["names"].items():
        if row.get("no"):
            names.setdefault(str(row["no"]), (zh, row["id"]))
    for row in data["equipment"].values():
        names.setdefault(str(row["station"]), tuple(_CODE.sub("", row[key]).strip() for key in ("zh", "id")))
    return names


# Explained above as a process, a place and people, or an ordinary verb: no name of a station by itself.
_PROCESS_WORDS = frozenset(("研磨", "削皮", "拋光", "倒角", "秤重"))


@lru_cache(maxsize=2)
def _station_names(src: str) -> Tuple[Tuple["re.Pattern[str]", str, str], ...]:
    """(how it is written, name, meaning) for the owner's station catalogue, the longest name first."""
    rows = []
    for zh, row in factory_station_catalog.catalog()["names"].items():
        idn, place = re.sub(r"\s*\([^()]*\)", "", row["id"]), zh[-1] in "站機爐"
        process = re.sub(r"^(?:Mesin|Stasiun|Tungku) ", "", idn)
        short = re.search(r"\(([A-Z]{2,})\)", row["id"])                    # 過電流 = Eddy Current(ET)
        if src == "zh":
            if zh not in _PROCESS_WORDS:
                rows.append((re.compile(re.escape(zh)), zh, idn if place else process))
        else:
            rows.append((re.compile(r"\b" + re.escape(idn) + r"\b", re.I), idn, zh))
            if not place and zh not in _PROCESS_WORDS:
                rows.append((re.compile(r"\b" + re.escape(process) + r"\b", re.I), process, zh))
        if short:
            rows.append((re.compile(r"(?<![A-Za-z0-9])" + short[1] + r"(?![A-Za-z0-9-])"), short[1], process if src == "zh" else zh))
    # Of two names written alike the one of a place is meant: Stasiun peeling = 削皮站, not 削皮.
    return tuple(sorted(rows, key=lambda row: (-len(row[1]), row[2][-1] not in "站機爐")))


def _machine_lines(text: str, src: str) -> Tuple[str, ...]:
    """What the machines and stations are that this message names, by code, number or name."""
    shared = factory_station_catalog.catalog().get("equipment_ambiguities", {})
    rows: dict = {}
    for _span, code, row in factory_station_catalog.equipment_mentions(text):
        meaning = ("polishes or grinds: name the process only if the message does" if code in shared else
                   " ".join(_CODE.sub("", str(row[key])).strip() for key in ("zh", "id")))
        rows.setdefault(meaning, []).append(code)
    for number in _STATION_NUMBER.findall(unicodedata.normalize("NFKC", text)):
        if number in _stations() and number not in _EXPLAINED_STATIONS:
            rows.setdefault(" ".join(_stations()[number]), []).append(number)
    rest = traditional(text)
    for pattern, name, meaning in _station_names(src):
        if pattern.search(rest):
            rows.setdefault(meaning, []).append(name)
            rest = pattern.sub(" ", rest)                                    # 矯直切斷機 is not also 切斷機
    return tuple(f"{', '.join(dict.fromkeys(names))} = {meaning}" for meaning, names in rows.items())


def _in_lines(entries: Sequence[_Line]) -> list:
    """Explanations keep a line of their own; the short entries share one."""
    listed = "; ".join(line.text for line in entries if line.listed)
    return [line.text for line in entries if not line.listed] + ([listed] if listed else [])


@lru_cache(maxsize=256)
def lines(text: str, src: object, tgt: object, known: Tuple[str, ...] = ()) -> str:
    """What the words of this message mean at this plant ("" when nothing special is in it).

    ``known`` are words the owner's glossary already explains to the model; it wins over the lists.
    """
    src, tgt = _lang(src), _lang(tgt)
    if src not in ("zh", "id") or (src == "id" and tgt != "zh"):
        return ""
    taken = {word.lower() for word in known}
    entries = [line for line in _found(text, src)
               if not (line.listed and line.keys and all(key.lower() in taken for key in line.keys))]
    machines = _machine_lines(text, src) if tgt in ("zh", "id") else ()
    return "\n".join([*_in_lines(entries), *machines])


# --------------------------------------------------------------------------
# Examples
# --------------------------------------------------------------------------


def _shown(src: str) -> Tuple[Tuple[str, str, str], ...]:
    return _ZH_ID_SHOWN if src == "zh" else _ID_ZH_SHOWN


def _example_block(rows: Sequence[Tuple[str, str, str]]) -> str:
    return "\n".join(["<examples>", *(f"S: {source}\nT: {target}" for _word, source, target in rows), "</examples>"])


def examples(text: str, src: object, tgt: object, limit: int = 3) -> str:
    """Sentences that show this message's plant words in use, the closest wording first."""
    src, tgt, body = _lang(src), _lang(tgt), str(text or "")
    if {src, tgt} != {"zh", "id"} or limit <= 0:
        return ""
    if src == "zh":
        body = traditional(body)
        same = lambda word: word in body
    else:
        typed = re.findall(r"[a-z]+(?:-[a-z]+)*\d?", body.lower())
        spoken = set().union(*(_forms(word) | _forms(_spelling().get(word, word)) for word in typed))
        same = lambda word: word in spoken
    ranked = []
    for n, (taught, source, _target) in enumerate(_shown(src)):
        if source.strip() != body.strip() and any(map(same, taught.split())):
            pairs = lambda value: {value[i:i + 2] for i in range(len(value) - 1)}
            ranked.append((-len(pairs(source) & pairs(body)) / max(1, len(pairs(source))), n))
    rows = [_shown(src)[n] for _closeness, n in sorted(ranked)[:limit]]
    return _example_block(rows) if rows else ""


# --------------------------------------------------------------------------
# Builders
# --------------------------------------------------------------------------

_NAMES = {"zh": "Traditional Chinese as used in Taiwan", "id": "Indonesian", "en": "English", "vi": "Vietnamese",
          "th": "Thai", "ja": "Japanese", "ko": "Korean", "tl": "Filipino", "my": "Burmese", "hi": "Hindi"}


@lru_cache(maxsize=64)
def _generic(src: str, tgt: str) -> str:
    """Other languages: the plant meanings still matter, the target wording is free."""
    source, target = _NAMES.get(src, src or "the source language"), _NAMES.get(tgt, tgt or "the target language")
    parts = [
        "<role>\nYou interpret a LINE work chat at a Taiwanese stainless-steel bar plant between Taiwanese staff and "
        f"foreign workers. Translate {source} into {target} that a colleague understands and can act on at once.\n</role>",
        "<output_rules>\n- Output only the translation of the text inside <message>, entirely in " + target + ". "
        "No notes, alternatives, quotation marks or markdown.\n" + _COPY_RULES
        + (_CHINESE_NAMES if src == "zh" and tgt != "ja" else "") + "</output_rules>",
        "<how_to_read>\nKeep for every clause: who, what action, on what, where, when, and its force (report, request, "
        "order, prohibition, question, thanks, apology). Never invent a person, machine, cause or deadline. "
        "Numbers, negation and conditions must survive.\n</how_to_read>",
    ]
    if src == "zh":
        parts.append("<plant>\nThe Indonesian words below and in <plant_words> only show the intended meaning; express "
                     "that meaning in " + target + ".\n</plant>")
        parts.append(_ZH_ID_PLANT)
    if tgt == "zh":
        parts.append(_ID_ZH_STYLE)
    return "\n".join(parts)


@lru_cache(maxsize=64)
def core(src: object, tgt: object) -> str:
    """The stable page of one direction: everything that holds for every message."""
    src, tgt = _lang(src), _lang(tgt)
    if (src, tgt) == ("zh", "id"):
        blocks = (_ZH_ID_ROLE, _ZH_ID_OUTPUT, _ZH_ID_READING, _ZH_ID_PLANT, _ZH_ID_STYLE)
    elif (src, tgt) == ("id", "zh"):
        blocks = (_ID_ZH_ROLE, _ID_ZH_OUTPUT, _ID_ZH_READING, _ID_ZH_PLANT, _ID_ZH_STYLE)
    else:
        return _generic(src, tgt)
    return "\n".join((*blocks, _example_block([row for row in _shown(src) if not row[0]])))


@lru_cache(maxsize=64)
def whole(src: object, tgt: object) -> str:
    """The core and every line and example there is."""
    src, tgt = _lang(src), _lang(tgt)
    parts = [core(src, tgt)]
    if src in ("zh", "id") and (src == "zh" or tgt == "zh"):
        parts.append("<plant_words>\n" + "\n".join(_in_lines(_entries(src))) + "\n</plant_words>")
    if {src, tgt} == {"zh", "id"}:
        parts.append(_example_block([row for row in _shown(src) if row[0]]))
    return "\n".join(parts)


_SEND_WHOLE: ContextVar = ContextVar("send_whole_handbook", default=False)


def send_whole() -> bool:
    """The owner's way back: TRANSLATION_HANDBOOK=full sends the whole handbook with every message."""
    return _SEND_WHOLE.get() or os.environ.get("TRANSLATION_HANDBOOK", "").strip().lower() in ("full", "whole", "all")


@contextmanager
def sending_whole():
    """/比較 translates the same sentences this way too: does sending less cost accuracy?"""
    token = _SEND_WHOLE.set(True)
    try:
        yield
    finally:
        _SEND_WHOLE.reset(token)


@lru_cache(maxsize=1)
def words() -> frozenset:
    """Chinese words the handbook explains or uses: ordinary plant words, so never somebody's name."""
    page = "\n".join((_ZH_ID_READING, _ZH_ID_PLANT, _ZH_ID_STYLE, _ZH_ID_WORDS, _ZH_ID_LIST,
                      _ID_ZH_OUTPUT, _ID_ZH_PLANT, _ID_ZH_WORDS, _ID_ZH_LIST))
    return frozenset(re.findall(r"[\u3400-\u9fff]{2,}", re.sub(r"\{[^{}]*\}", " ", page)))


@lru_cache(maxsize=1)
def fingerprint() -> str:
    """Changes with every word of the handbook: part of the key of remembered translations."""
    pages = "".join(whole(*way) for way in (("zh", "id"), ("id", "zh")))
    return hashlib.sha256((HANDBOOK_BUILD_ID + pages).encode("utf-8")).hexdigest()[:16]
