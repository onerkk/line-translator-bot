# 進度

下一次接手先讀這一份，再讀 `README.md` 的「現在怎麼運作」。

## 2026-12-26：翻譯核心與卡片全面重做（v3.60.0）

### 根因

1. 送給模型的提示由十一段規則拼成，彼此重疊、矛盾，還混入其他訊息的句子。
2. 正確譯文回來後，本機規則又逐字替換，會把對的改成錯的（例：「包裹送到辦公室」被改成「如果有包裝」）。
3. 句子難不難是看「像不像以前錯過的句子」，不是看句子本身，所以短但容易翻反的句子用了最弱的模型。
4. 每則訊息本機要算約 0.09 秒：規則重複編譯、除錯檔一則寫七次、事件檔每次整份重寫。
5. 卡片六種風格，圖示混用 emoji，雙語按鈕在手機被截斷。

### 做法

- 一本固定手冊（`plant_handbook.py`）＋一張短備註（`translation_brief.py`）取代十一段提示。舊的提示編譯器、few-shot、ICL 已刪除。
- 難度判斷（`translation_routing.py`）選模型；同一句仍然只翻一次。
- OpenAI Responses API、12 小時明確快取、Luna 走快速通道。帳號不支援時自動退回 Chat Completions。
- 逐字修補改成「原文真的有那個詞才修」。
- 卡片共用一套設計（`line_card_design.py`），標題圖由 Blender 算圖，和定時提醒的金鐘同一系列。定時提醒卡的內容一個位元都沒變。
- 測試環境切斷正式設定：以前在有 `GITHUB_TOKEN` 的電腦直接跑 `pytest`，會讀到正式的群組設定，也可能把測試資料寫回去。

### 不變的規則（使用者決定）

- 譯文不加作者沒打的 emoji。
- 不為了品質重翻同一句；只有完全沒拿到結果才換一條路線一次。
- 中班＝shift tengah、套環＝Cincin Pelindung、特休＝cuti tahunan、OL／OKGO 保留。
- 查看回覆不重貼通知內容；了解只記錄，不另發訊息。

### 測試方式

```bash
python run_translation_offline_checks.py            # 全部
python run_translation_offline_checks.py test_x.py  # 單檔
python tests/run_factory_ui.py --check-assets
python validate_factory_translation_assets.py --json
```

看卡片：`tests/flex_preview.py`（尺寸照 LINE 官方 Flex 模擬器）。

### 還沒驗證

- 沒有 API 金鑰的環境量不到真實模型的正確率、速度、費用。上線後在群組打 `/比較`、`/速度` 取得。
- 卡片外觀是用模擬器尺寸畫的，實機字體放大時可能多一行。

### 已知但沒修

- 本機檢查對 192 句正確譯文會誤判 8 句。只影響「不記住這句」，不影響送出的內容。
- 後台還有一些更早以前就沒作用的翻譯開關（例如雙重檢查、印翻中強化），沒有動。

### 下一步

1. 看 `/比較` 的結果，決定難句用 Terra 是否值得，或長公告改用 Terra。
2. 清掉後台沒作用的舊開關。
3. `app.py` 三萬八千行，下次改到哪一塊就把那一塊搬成獨立模組。
