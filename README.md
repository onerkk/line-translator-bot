# LINE Bot 繁體中文 ↔ 印尼文 自動翻譯機器人

群組裡有人打中文 → 自動翻譯成印尼文 🇮🇩
群組裡有人打印尼文 → 自動翻譯成繁體中文 🇹🇼

---

## 現在怎麼運作（2026-12-26 起）

1. **本機先整理**（約 0.04 秒，不花錢）：人名、客戶名、電話換成 `[Person1]`、`[Customer1]` 這種代號；找出這一句真的用到的詞、相近的已核准修正、前後對話。LINE 內建表情會變成括號裡的字（`(jempol)`、`(讚)`），那是圖不是字，先拿掉（`line_emoji.py`）；只有表情的訊息不回。
2. **選模型**（`app.pick_model`）：

   | 訊息 | 模型 |
   |---|---|
   | 一般訊息 | `gpt-6.1-terra` |
   | 公告（正式公告、三段以上，或約 180 字以上） | `gpt-6.2-sol` |

   以前會先判斷句子難不難，簡單的給 `gpt-6-luna`。60 題實測，Luna 在「簡單句」錯的比例和其他句子一樣，判斷沒有用，所以拿掉。兩輪共 120 題，Terra 錯 8 題，Luna 錯 15 題。

3. **只送一次請求**，內容有三份：
   - 手冊的**共通規則**（`plant_handbook.core()`）：每則都一樣，供應商端快取 12 小時。
   - **這句話用到的廠內說法和例句**（`plant_handbook.lines()`、`examples()`）：用「字」去查，不是用句型；查的是名字換成代號之後的文字，LINE 名字裡的「研磨」不算。句子裡有「放」就帶「放」的解釋，沒有就不帶。
   - 這一句自己的短備註（`translation_brief.py`）：詞庫、你審核過的相近修正、前後對話。
4. **回來後**還原人名並檢查，標點換成讀者語言的標點（印尼文用 `, .`，中文用 `，。`）。檢查只決定「要不要記住這句」，不會改寫譯文。
5. **一則訊息只翻一次**，不會為了品質重翻。只有兩種情況會多問一次，最多一次：
   - **完全沒拿到結果**：改走另一條路線（別家供應商，沒有就用隔壁模型）。
   - **已經確定不能用**（`translation_follow_up.py`）：譯文裡還留著沒翻的字，或出現你審核過的錯誤講法。在同一段對話裡請同一個模型補完，補的比較差就用原本的。人名、客戶名留中文：模型回答時會用大括號標出來（`{小明}`），程式拿掉大括號再送出，不必為了新名字多問一次。同事的 LINE 名稱同時有中文和英文時（`Budi 阿布`），群組裡只打「阿布」，印尼文會補成全名（`line_user_names.py`），看不懂中文的人才知道是誰。

### 翻錯了要改哪裡

| 情況 | 改這裡 |
|---|---|
| 一句話翻錯 | 群組打 `/標錯 正確譯文`，管理員核准後立即生效，相近句子也會參考 |
| 單句修正放進 `translation_reviews/` | 裡面的道理要一起寫進 `plant_handbook.py`。只存一句，換個講法就會再錯；`test_rules_read_every_word.py` 會檢查那句訊息真的收得到那條道理 |
| 一個詞在全廠都固定翻法 | `glossary_data.json` |
| 一類句子的道理翻錯（例如「放」什麼時候是放行資料） | `plant_handbook.py` 加一條「字 \| 解釋」，必要時加一個例句。前面的字決定哪些訊息會收到它，要想到中間會插字（被處長抓）；沒有固定用字的道理才放進共通規則 |
| 站別、機台 | `factory_station_data.json` |

不要在 `app.py` 加逐句替換或正規表示式改譯文。過去的錯誤多半來自這種規則互相打架：送給模型的十一段提示彼此矛盾，正確的譯文回來後又被改壞。

本機規則的界線（`test_rules_read_every_word.py` 會擋）：

- 不改作者寫的原文。要告訴模型的事寫成備註。
- 不用樣板重組句子。只能還原人名、編號、數字、換標點，或把錯的詞換成確認過的詞。
- 規則要直接回答，整則訊息的每個字都要解釋得到；多一個「不」、「嗎」或一件別的事，就交給模型。
- 整則不翻只有一種情況：每個字都是**認得的**機台代號、名字、編號或數字（`BF 2`、`7J576102A`、`OK`）。不能看長相猜，「全大寫」「有數字」都可能是一句話（`AWAS LANTAI LICIN`、`hati2`）。認不得的就問模型，原樣回來才不送卡片。
- 人名、客戶名一律比對整個字，全程式只有 `line_user_names.name_pattern()` 一條規則。逐字母找會把 `BOLEH` 裡的 `LE` 當成客戶。

### 怎麼知道翻得好不好

- `/比較`（預設 20 題，`/比較 60` 較準）：**會另外花錢，所以先顯示價格，按「開始比較」或打 `/比較 20 確認` 才會跑**，報告最後會寫實際花費。同一批句子用每種設定各翻一次，列出每一題錯的原文和譯文、秒數、每月費用。其中一種是「整本手冊都帶」，用來檢查省錢有沒有犧牲準確度。題目一半是歷史難句，一半來自 `translation_exam.json`（249 句沒教過的日常句子和公告）。題目不可以抄進手冊，否則考的是背誦；用來找過問題的題目要換新。
  - 評審看得到你確認過的規則、手冊裡相關的條目和正確譯文。同一句的所有譯文放在一起判，意思一樣的判定就一樣。
  - 現行錯的題目會附上正確譯文或你確認過的類似句，可以直接看出評審判得對不對。
  - **每個模型都錯同一題**＝程式或手冊的問題，先看那句送給模型前有沒有被改過，不要急著換貴的模型。
  - 差一兩題是誤差，報告會直接寫分不分得出高下。
- `/評測`：檢查教過的錯誤會不會在新句子再犯（一次約 NT$1）。
- `/速度`：這個群組最近的翻譯耗時和實際 AI 費用。

### 錢花在哪裡

2026-12 的帳單 US$1.47，其中約 US$1.1 是 12/26 晚上三次 `/比較`（共 140 題），不是平常翻譯。平常翻譯的估算（每天 15 則）：

| 做法 | 手冊快取 | 訊息本身 | 每月約 |
|---|---|---|---|
| 12/26～12/29：整本手冊每則都帶 | US$0.052／天 | US$0.010／天 | NT$59 |
| 12/30 起：只帶用到的字 | US$0.014／天 | US$0.008／天 | NT$21 |
| 最省：改用 Luna（錯誤約兩倍） | US$0.003／天 | US$0.002／天 | NT$5 |

手冊快取是固定費：每個方向 12 小時內第一次有人講話就要付一次，跟訊息多少無關。所以**共通規則不可以越加越長**，`test_handbook_lines.py` 有上限。改手冊的共通規則或重新部署改過的版本，也會重付一次。

### 開關（環境變數，都有預設值，不用設）

| 變數 | 預設 | 作用 |
|---|---|---|
| `TRANSLATION_RISK_TO_QUALITY` | `1` | `0`＝一般訊息改用 Luna，最省但比較會翻錯 |
| `TRANSLATION_HANDBOOK` | （空） | `full`＝整本手冊每則都帶（12/30 以前的做法），費用約三倍 |
| `TRANSLATION_FAST_TIER` | `luna` | OpenAI 快速通道，價格 2 倍；`all`＝Terra、Sol 也走快速通道，`off` 關閉 |
| `TRANSLATION_REASONING_EFFORT` | `low` | 每個模型固定一種，換來換去會讓快取失效 |
| `OPENAI_TRANSLATION_RESPONSES_API` | `1` | `0`＝改回 Chat Completions |
| `OPENAI_TRANSLATION_EXPLICIT_CACHE` | `1` | `0`＝不用 12 小時快取 |
| `TRANSLATION_PRIVACY_MODE` | `mask` | `off`＝原始敏感資料直接送出，不建議 |

### LINE 卡片

所有卡片共用 `line_card_design.py`：顏色、字級、標題圖、按鈕、每種語言的代表色。要改外觀改這一個檔案。圖片在 `static/card-*.jpg`，抓不到圖時標題仍是文字，卡片照常可讀。

不用開 LINE 就能看卡片：

```bash
python tests/flex_preview.py out.html cards.json --width 360
```

### 修正紀錄怎麼管

- 一般成員的 `/標錯` 先進待審，管理員核准才生效；群組專用的修正不會影響別的群組。
- 同一句的新修正會取代舊版，舊版保留，可以回復。
- 手冊、詞庫或規則改了，記住的譯文會自動作廢重翻。
- 遮罩只管文字。開啟遠端圖片翻譯時，原圖仍會送到所選的 AI 供應商。

---

## 你需要準備的東西

### 1. LINE Bot（免費）

1. 到 [LINE Developers Console](https://developers.line.biz/console/) 登入
2. 建立一個 **Provider**
3. 建立一個 **Messaging API Channel**
4. 在 Channel 設定頁面取得：
   - **Channel Secret**（在 Basic settings 頁面）
   - **Channel Access Token**（在 Messaging API 頁面，點「Issue」產生）
5. 關閉「Auto-reply messages」（在 LINE Official Account Manager → 回應設定）

### 2. OpenAI API Key

1. 到 [OpenAI Platform](https://platform.openai.com/api-keys) 申請
2. 建立一組 API Key
3. 儲值一點額度（一般訊息 gpt-6.1-terra、公告 gpt-6.2-sol；備援 Claude Haiku 5.5／Sonnet 5.6、Gemini）

### 3. 一台伺服器（以下任選一個）

推薦免費/便宜的方案：

| 平台 | 費用 | 難度 |
|------|------|------|
| [Railway](https://railway.app) | 每月 $5 美金有免費額度 | ⭐ 最簡單 |
| [Render](https://render.com) | 免費方案可用 | ⭐ 簡單 |
| [Fly.io](https://fly.io) | 免費額度 | ⭐⭐ 中等 |
| [Google Cloud Run](https://cloud.google.com) | 免費額度 | ⭐⭐⭐ 進階 |
| 自己的 VPS | 看方案 | ⭐⭐⭐ 進階 |

---

## 部署教學

### 方法一：Railway（最推薦，最簡單）

```bash
# 1. 安裝 Railway CLI
npm install -g @railway/cli

# 2. 登入
railway login

# 3. 在專案資料夾初始化
cd line-translator-bot
railway init

# 4. 設定環境變數
railway variables set LINE_CHANNEL_ACCESS_TOKEN=你的token
railway variables set LINE_CHANNEL_SECRET=你的secret
railway variables set OPENAI_API_KEY=你的key

# 5. 部署
railway up
```

部署完成後 Railway 會給你一個網址，例如 `https://xxx.up.railway.app`

### 方法二：Render

1. 把程式碼推到 GitHub
2. 到 Render Dashboard 建立 New Web Service
3. 連結你的 GitHub repo
4. 設定：
   - **Build Command**: `pip install -r requirements.txt`
   - **Start Command**: `gunicorn --bind 0.0.0.0:8080 --workers 1 --threads 8 --timeout 180 app:app`
5. 在 Environment 頁面加入三個環境變數
6. 部署完成後取得網址

#### 免費方案會睡著，要讓它醒著

Render 免費方案 15 分鐘沒有外面的連線就關機，再開要約 1 分鐘；LINE 只等 2 秒，所以**叫醒它的那一則訊息會整則漏翻**。三道防線，前兩道有一道在就不會睡：

1. **外部喚醒**：在 [cron-job.org](https://console.cron-job.org) 或 UptimeRobot 設定每 5 分鐘打開一次 `https://你的網址/health`。主機自己重開機後，也靠它叫醒。
2. **自己喚醒**（`keep_awake.py`）：在 Render 上每 10 分鐘連一次自己的網址，不用設定。環境變數 `KEEP_AWAKE=0` 可以關掉。
3. **LINE 補送**：LINE Developers Console → 頻道 → Messaging API → 打開「Webhook redelivery」。真的漏接時 LINE 會再送一次，程式會翻譯，也不會重複回。預設是關的。

`/速度` 最後一行會寫伺服器連續運作多久、外部喚醒幾分鐘前來過。

免費時數是**整個 workspace 共用每月 750 小時**，一個服務全天醒著就要 744 小時。同時讓兩個免費服務全天醒著，月中就會用完，全部停到下個月。

### 方法三：本地測試（用 ngrok）

```bash
# 1. 安裝套件
pip install -r requirements.txt

# 2. 設定環境變數
export LINE_CHANNEL_ACCESS_TOKEN=你的token
export LINE_CHANNEL_SECRET=你的secret
export OPENAI_API_KEY=你的key

# 3. 啟動伺服器
python app.py

# 4. 另開一個終端，用 ngrok 建立公開網址
ngrok http 8080
```

ngrok 會給你一個網址，例如 `https://xxxx.ngrok-free.app`

---

## 設定 LINE Webhook

1. 回到 [LINE Developers Console](https://developers.line.biz/console/)
2. 進入你的 Channel → Messaging API 頁面
3. 設定 **Webhook URL**：`https://你的網址/callback`
4. 打開 **Use webhook**
5. 點 **Verify** 測試連線

---

## 把 Bot 加入群組

1. 在 LINE 加 Bot 為好友（掃描 LINE Developers 上的 QR Code）
2. 把 Bot 邀請進你的群組
3. 開始聊天，Bot 會自動翻譯！

---

## 使用效果範例

```
阿明：今天加班到幾點？
🇮🇩 Bot：Hari ini lembur sampai jam berapa?

Sari：Mungkin sampai jam 8 malam
🇹🇼 Bot：大概到晚上8點

阿明：好，辛苦了
🇮🇩 Bot：Baik, terima kasih atas kerja kerasnya

Dewi：Terima kasih, bos
🇹🇼 Bot：謝謝，老闆
```

---

## 常見問題

### Bot 沒有回覆？
- 確認 Webhook URL 設定正確（結尾要有 `/callback`）
- 確認環境變數都有設定
- 確認 LINE Official Account 的自動回覆已關閉
- 檢查伺服器 log 看有沒有錯誤

### 翻譯品質不好？
- 確認 OPENAI_API_KEY 有設定且有餘額
- 至少要設定一個可用的 AI 翻譯供應商。中印工廠翻譯預設不會退回一般 Google Translate；若供應商失敗，系統會拒絕學習或回傳未驗證的通用譯文

### 有些訊息沒翻譯？
- 太短的訊息（少於 2 字）會自動跳過
- 純英文不會翻譯（因為無法判斷是中文還是印尼文的情境）
- 純表情符號或貼圖不會翻譯

### 費用大概多少？
- LINE Bot：回覆免費；主動推播依官方帳號方案計算。
- OpenAI（2026-12-26 官方價，每百萬 token 輸入／快取輸入／輸出，美元）：`gpt-6-luna` 0.10／0.01／0.50，`gpt-6.1-terra` 1／0.05／5，`gpt-6.2-sol` 2／0.10／10。快速通道 2 倍。12 小時快取寫入一次是輸入價的 2.5 倍。
- 每天約 30 則時，估計每月新台幣 50～90 元（手冊暫存最多約 45 元、訊息約 20 元，其餘是公告，每則約 0.4 元）。這是用官方單價和 60 題實測算的，實際以 OpenAI 帳單為準。
- 備援：Claude `claude-haiku-5-5`／`claude-sonnet-5-6`，Gemini `gemini-3.5-flash-lite`。舊模型名稱會自動換成現行版本。

---

## 檔案結構

```
line-translator-bot/
├── app.py                      # LINE 訊息流程、後台、翻譯管線
├── plant_handbook.py           # 工廠翻譯手冊：共通規則，和用到那個字才送的詞義、例句
├── translation_brief.py        # 組合一則訊息要送的內容：詞庫、相近修正、前後對話、代號
├── translation_follow_up.py    # 譯文沒翻完或又出現審核過的錯誤時，請模型補一次
├── keep_awake.py               # 免費主機不睡著：定時連自己、記錄外部喚醒有沒有來
├── ai_provider.py              # OpenAI／Claude／Gemini 呼叫、快取、備援
├── translation_exam.json       # 253 句驗收題（不可抄進手冊）
├── glossary_data.json          # 全廠固定詞
├── factory_knowledge.json      # 工廠情境知識卡
├── translation_reviews/        # 已審核的單句修正
├── active_learning.py          # 修正的審核、版本、回復
├── line_card_design.py         # 卡片設計：顏色、字級、標題圖、按鈕
├── line_chat_cards.py          # 翻譯、圖片詢問、語言、狀態、表單卡片
├── line_message_ui.py          # 定時提醒、作業確認、完成、停止卡片
├── line_command_catalog.py     # 指令與說明卡片
├── work_order_card.py          # 工單卡片
├── tests/flex_preview.py       # 把卡片畫成網頁來看
└── PROGRESS.md                 # 進度、測試方式、下一步
```

測試一律用離線方式跑，不會連到正式設定，也不會花 API 費用：

```bash
pip install -r requirements.txt -r requirements-test.txt
python run_translation_offline_checks.py
```
