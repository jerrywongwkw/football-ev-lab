# Project Rules: Football Odds & EV Research WebApp

## 1. Token & Quota Discipline (Strict)
- **Direct Execution**: 收到明確任務後直接修改檔案並執行測試，完成後僅輸出精簡變更清單與結果；除非涉及刪除關鍵資料或觸發付費功能，否則一律不要詢問確認。
- **Targeted Context**: 只讀取與當前任務直接相關的檔案與特定函式，禁止全專案掃描。
- **Minimal Diff**: 修改現有檔案時僅更動必要區段，不要重寫未受影響的程式碼或重複貼出完整檔案。
- **Concise Output**: 回覆以精簡技術重點為主，省略寒暄、重複題意與冗長教學說明。
- **No Unnecessary Refactors**: 未經要求，不得順手重構或美化無關模組。

## 2. Quantitative & Engineering Accuracy (Non-Negotiable)
- **No Data Leakage**: 所有特徵工程與回測必須嚴格遵守時間序列切分（Walk-forward / Time-series split），禁止使用未來比賽數據或隨機 K-Fold。
- **Rigorous EV & De-vigging**: 計算 EV 前必須先對莊家賠率去水（如 Multiplicative 或 Shin 方法）以得出市場真實隱含機率；公式為 `EV = (P_model * Decimal_Odds) - 1`。
- **Unit Tests for Math**: 凡涉及機率校準（Brier Score / Log Loss）、Poisson/Elo 計算、去水與 EV 邏輯，必須附帶最小化的 `pytest` 驗證案例。
- **Backtest Report Output**: 凡執行或新增回測分析腳本時，預設必須透過 `src/common/report_exporter.py`（或同規格介面）將回測摘要與明細以 `.md` 與 `utf-8-sig` `.csv` 輸出至專案根目錄 `report/` 資料夾（採 `*_latest` 覆寫更新，避免累積大量歷史檔）。

## 3. Firebase Zero-Cost Guardrails
- 禁止生成 Firebase Cloud Functions 程式碼；所有 Python 運算與爬蟲必須設計為本地或 GitHub Actions 執行。
- 輸出至前端的資料必須為單一精簡 JSON（`public/data/dashboard_live.json`），禁止高頻寫入或按單場賽事拆分成大量 Firestore Documents。

## 4. Default Wrap-Up: Verification & Git Sync (PowerShell)
完成任何「修改程式碼／設定／文件」的實作任務後（**純規劃、僅建立 Artifact／診斷查詢或用戶明確要求暫停推送的任務除外**），自動執行以下收尾步驟（若終端機跳出 `python` 或 `git` 授權提示，等待用戶按允許後繼續）：

1. **驗證門檻**
   - 執行 `pytest -v`（若未啟用 venv，改用 `.\.venv\Scripts\python.exe -m pytest -v`）；如修改前端 JS 且環境有 `node`，另執行 `node --check public/app.js`。
   - 若涉及 `public/data/dashboard_live.json`，確認檔案存在且 `< 150 KB`、既有頂層鍵值未遭清除（如 `mode`、`clv_summary`、`refresh_meta`、`mode2`、`mode3`、`confluence`）。
   - 推送前執行 `git status -s`，確認未包含 `.env`、金鑰、Token 或無關暫存檔；有疑慮時立即中止並回報。
   - **僅當以上測試與檢查全部通過時**，才進入下一步 Git 推送。

2. **PowerShell 同步與推送順序（嚴禁 `git push --force`）**
   - 依序執行（避免未提交狀態下執行 `pull --rebase`）：
     1. `git add .`（僅暫存本次任務相關檔案）
     2. `git commit -m "<type>(<scope>): <concise message>"`
     3. `git pull --rebase origin main`
     4. `git push origin main`

3. **Rebase 衝突與異常防護**
   - 若 `git pull --rebase origin main` **僅**在 `public/data/dashboard_live.json` 發生衝突：預設保留雲端快照（`rebase` 中 `--ours` 為 `origin/main`），依序執行：
     * `git checkout --ours public/data/dashboard_live.json`
     * `git add public/data/dashboard_live.json`
     * `git commit --no-edit`（或 `git -c core.editor=true rebase --continue`）
     * `git rebase --continue`（若前一步未自動完成 rebase）
     * `git push origin main`
     * 並在結尾回覆中註明「已保留雲端快照，建議到 GitHub Actions 手動觸發一次對應 workflow（Mode 1 / Daily Settlement）以合併最新欄位」。
   - 若發生任何程式碼／設定／其他檔案衝突，或測試失敗：立即中止（處於 rebase 中時執行 `git rebase --abort`），**不要推送**，並如實回報原因。

4. **完成核對與精簡回報**
   - 推送後執行 `git log -1 --stat` 與 `git status -s` 確認本機與 `origin/main` 同步。
   - 回覆末尾固定簡列：最新 commit hash、有無遇到衝突、是否已同步至 `origin/main`。
