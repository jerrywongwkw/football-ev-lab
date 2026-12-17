# Football EV Lab — Phase 2–4 實作藍圖（英超起步，預留德／西甲）

> **架構紅線（100% 免費方案）**：GitHub Actions 公開 Repo 運算 + Git 儲存輕量 JSON/CSV + Firebase Spark 純靜態 Hosting。禁用 Firebase Cloud Functions、高頻 Firestore 寫入及任何付費 API。

---

## 1. 現況基準與聯賽範圍鎖定

### 1.1 已完成基準（Phase 0 & Mode 1）
- [x] **量化數學核心**：[src/common/devig.py](src/common/devig.py)（Multiplicative & Power `brentq` 去水、EV、1/4 Kelly 上限 5%、CLV）與 [tests/test_devig_ev.py](tests/test_devig_ev.py)。
- [x] **馬會真實盤口管線**：[src/mode1_odds/hkjc_fetcher.py](src/mode1_odds/hkjc_fetcher.py)（`curl_cffi` + 白名單 GraphQL）、[src/mode1_odds/sharp_fetcher.py](src/mode1_odds/sharp_fetcher.py)（Pinnacle 基準與 2h/30m 額度視窗）、[src/mode1_odds/team_matcher.py](src/mode1_odds/team_matcher.py)（別名 + `difflib` + 開賽時間 ±30m 核對）。
- [x] **異動與 CLV 閉環**：[src/mode1_odds/analyzer.py](src/mode1_odds/analyzer.py)（開盤/最新變動與 `steam_alert`）、[src/mode1_odds/clv_tracker.py](src/mode1_odds/clv_tracker.py)（`data/history/signals_log.json` 與賽前 35m 自動結算 CLV）、[src/mode1_odds/run_pipeline.py](src/mode1_odds/run_pipeline.py)。
- [x] **靜態輸出與儀表板**：單一輸出檔 [public/data/dashboard_live.json](public/data/dashboard_live.json) 與 [public/index.html](public/index.html) / [public/app.js](public/app.js)（Tailwind CDN + Vanilla JS）。

### 1.2 集中聯賽設定與額度邊界
- [x] **建立 `src/common/leagues_config.py`**：集中管理各數據源對應鍵值，預設僅啟用 `enabled: True` 的聯賽：
  - `EPL`（`enabled: True`）：Understat `EPL` / ESPN `eng.1` / football-data `E0` / Odds API `soccer_epl`
  - `BUNDESLIGA`（`enabled: False`，預留）：Understat `Bundesliga` / ESPN `ger.1` / football-data `D1` / Odds API `soccer_germany_bundesliga`
  - `LA_LIGA`（`enabled: False`，預留）：Understat `La_liga` / ESPN `esp.1` / football-data `SP1` / Odds API `soccer_spain_la_liga`
- [x] **明確排除其他聯賽**：排除義甲、法甲、歐聯等聯賽，嚴格控制 Actions 抓取時長、`dashboard_live.json` 體積與 The Odds API 免費額度（約 500 credits/月）。

---

## 2. Phase 2：模式 2（球員評分與對戰引擎）

### 2.1 免費數據源
- [x] **FPL 官方公開 API + xG Stat 雙源融合（英超）**：FPL（`bootstrap-static/` 取得出場分鐘、位置、傷停狀態、`creativity`/`threat` 與 `xG`/`xA`/`xGConceded`）融合 xG Stat（`curl_cffi` 解析 Next.js RSC 取得 `npxG`/`xG`/`xA`）；Understat 自 2026-11-02 起長期離線，改為預設停用（保留 `--source understat` 供手動測試）；德／西甲預留 `["xgstat"]`。
- [x] **ESPN 公開介面**：抓取目標聯賽賽程與賽前首發陣容／傷停名單。

### 2.2 核心模組（由 `leagues_config.py` 驅動，預設只跑 `enabled=True`）
- [x] `src/mode2_players/fpl_fetcher.py` & `src/mode2_players/xgstat_fetcher.py`：雙源抓取與 `--mock` / 失敗安全降級（xG Stat 失敗時平滑退回純 FPL；全失敗時保留 `player_ratings_epl.json` 快取）。
- [x] `src/mode2_players/espn_fetcher.py`：抓取賽程與賽前首發／傷停名單。
- [x] `src/mode2_players/rating_engine.py`：`FW / MF / DF / GK` 分位置權重 + 貝氏收縮（Bayesian Shrinkage）回歸聯賽均值，計算 `0–99.5` 分、`attack_score`/`defense_score` 與預計首發 11 人攻防評分。
- [x] `src/mode2_players/match_predictor.py`：Dixon-Coles 修正泊松分佈轉 `1X2` 與 `2.5 大小球` 機率，復用 `devig.py` 與 `team_matcher.py` 對比馬會賠率計算 `EV%` 與 `1/4 Kelly`。
- [x] `src/mode2_players/run_mode2.py` 與 `tests/test_mode2_ratings.py`：驗證貝氏收縮、Dixon-Coles 機率總和為 1 與 EV 計算。

### 2.3 擴展設計與排程
- [x] **擴展機制**：未來開通德甲／西甲只需於 `leagues_config.py` 將 `enabled` 設為 `True`，並在 `team_matcher.py` 補齊該聯賽常見隊名別名表。
- [x] `.github/workflows/mode2_player_ratings.yml`：每日更新評分；英超比賽日賽前約 50 分鐘抓取實際首發重算（與 Mode 1 共用 `dashboard-deploy` concurrency 防覆蓋）。

---

## 3. Phase 3：模式 3（AI 自主預測與自我優化系統）

### 3.1 免費數據源與無洩漏原則
- [x] **歷史訓練集**：下載 `football-data.co.uk` 免費歷史 CSV（先用 `E0`，預留 `D1` / `SP1`）。
- [x] **跨模式特徵**：整合 Mode 1 變盤／去水隱含機率特徵 + Mode 2 首發攻防評分差。
- [x] **Walk-Forward 時間序列切分**：嚴格依時間滾動切分訓練與驗證，禁止數據洩漏或隨機 K-Fold。

### 3.2 核心模組與自動閉環
- [x] `src/mode3_ai/history_loader.py`：清洗 `football-data.co.uk` CSV（`E0` 起步，近 5 季）並快取至 `data/history/matches_epl.csv`。
- [x] `src/mode3_ai/features_and_models.py`：賽前滾動無洩漏特徵、異質基模型（Dixon-Coles + LightGBM/sklearn）與 Temperature Scaling 校準及 Walk-Forward 回測。
- [x] `src/mode3_ai/settlement.py` & `src/mode3_ai/run_mode3.py`：每日賽果結算（`Log Loss / Brier Score / CLV / ROI`）與輸出 `mode3_baseline.json` / `settlement_summary.json`。
- [x] `src/mode3_ai/self_optimize.py`：指數衰減動態權重 + Optuna **Champion vs. Challenger 守門員**（Challenger 須於樣本外同時擊敗現役模型的 Log Loss 與 Brier Score 才自動升級，並記錄至 `data/history/ai_evolution_log.json`）。
- [x] `tests/test_mode3_pipeline.py`：無時間洩漏、溫度校準與結算／防覆蓋單元測試。
- [x] `.github/workflows/daily_settlement.yml`：每日自動結算前日賽果並更新 `Log Loss / Brier Score / CLV / ROI`。
- [x] `.github/workflows/mode3_self_optimize.yml`：每週自動執行動態權重調整與 Optuna Champion/Challenger 升級守門。

---

## 4. Phase 4：統一 JSON Schema 與前端三模式共振介面

### 4.1 統一 JSON Schema（`public/data/dashboard_live.json`，總體積 < 150 KB）
保持現有頂層欄位完全向下相容，新增：
- [x] `mode2`：按聯賽分組（`epl` 啟用中，預留 `bundesliga` / `la_liga` 鍵位），含首發確認狀態、主客攻防評分、`probs_1x2`、`prob_over25` 與 `best_ev_pct`。
- [x] `mode3`：含 `champion_version`、`benchmark_status`、`metrics`（`log_loss` / `brier_score` / `sim_roi_pct`）、`all_models`、`stratified_ev`、`predictions` 與最近 10 筆 `evolution_log`。
- [x] `confluence`：當 `>= 2` 個獨立模式同時給出 `EV >= 2.5%` 時標記為高信心共振推薦（列出 `supporting_modes`、平均／加權 `EV%`、1/4 Kelly 注碼與 `mode3_calibrating` 風險提示）。

### 4.2 前端解鎖
- [x] `public/index.html` & `public/app.js`：解鎖「模式 2：球員評分」、「模式 3：AI 自我優化」與「共振高信心區」分頁；聯賽篩選器預設顯示英超並灰顯預留德／西甲槽位。

---

## 5. 執行順序與驗收標準

- [x] **Phase 2A（`leagues_config.py` + Mode 2 後端與測試）**
  - 驗收：`pytest`（含 `test_mode2_ratings.py`）全數通過；FPL + xG Stat 雙源對齊與 ESPN 抓取無崩潰並產出 `data/history/player_ratings_epl.json`。
- [x] **Phase 2B（Mode 2 前端分頁與排程）**
  - 驗收：`.github/workflows/mode2_player_ratings.yml` 就緒；`dashboard_live.json` 含 `mode2.epl` 且總大小 `< 150 KB`，前端正確渲染英超球員評分與預留聯賽槽位。
- [x] **Phase 3A（Mode 3 英超歷史回測與自動結算）**
  - 驗收：`pytest`（`test_mode3_pipeline.py`）驗證無時間洩漏與溫度校準有效；`E0` 歷史 Walk-Forward 回測輸出完整 `Log Loss / Brier Score / CLV / ROI`，`daily_settlement.yml` 就緒。
- [x] **Phase 3B（自我優化閉環與三模式共振前端）**
  - 驗收：Champion/Challenger 守門員測試通過並寫入 `ai_evolution_log.json`；`mode3_self_optimize.yml` 與三模式共振前端解鎖完成，單檔 `dashboard_live.json < 150 KB`。
