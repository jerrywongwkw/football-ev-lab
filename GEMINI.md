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

## 3. Firebase Zero-Cost Guardrails
- 禁止生成 Firebase Cloud Functions 程式碼；所有 Python 運算與爬蟲必須設計為本地或 GitHub Actions 執行。
- 輸出至前端的資料必須為單一精簡 JSON（`public/data/dashboard_live.json`），禁止高頻寫入或按單場賽事拆分成大量 Firestore Documents。
