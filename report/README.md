# Football EV Lab 回測與分析報表 (`report/`)

本資料夾由 `src/common/report_exporter.py` 自動維護，採 `*_latest` 覆寫更新（避免重複累積大量歷史檔案）。
所有 `.csv` 均採 **`utf-8-sig`（含 UTF-8 BOM）** 編碼，可用 Windows Excel 直接開啟而不亂碼。

## 報表檔案清單

| 檔案 | 來源模組 | 更新方式 | 內容說明 |
| :--- | :--- | :--- | :--- |
| `mode1_proxy_backtest_latest.md` | `src/mode1_odds/proxy_backtest.py` | 執行 Mode 1 代理回測後自動覆寫 | 多聯賽軟硬盤去水對比（Power vs Multiplicative）、冷門誤報分析、分聯賽與賠率區間 ROI、即時 Top 10 價值場次 |
| `mode1_proxy_backtest_latest.csv` | `src/mode1_odds/proxy_backtest.py` | 執行 Mode 1 代理回測後自動覆寫 | 結構化分層回測數據（`維度類型`、`分組名稱`、`去水方法`、`EV門檻`、`注數`、`平均賠率`、`勝率%`、`ROI%`） |
| `mode1_ah_ou_backtest_latest.md` | `src/mode1_odds/proxy_backtest.py` | 執行 Mode 1 代理回測後自動覆寫 | 跨聯賽（核心 3 聯賽 `E0/SP1/D1` 與全 6 聯賽）同口徑開盤 AH 與 O/U 2.5 回測摘要、四分球 vs 整／半球拆解與平均 CLV% |
| `mode1_ah_ou_backtest_latest.csv` | `src/mode1_odds/proxy_backtest.py` | 執行 Mode 1 代理回測後自動覆寫 | 結構化 Mode 1 AH & O/U 2.5 分層數據（`市場`、`範圍`、`分組`、`EV門檻`、`注數`、`平均賠率`、`勝/贏半率%`、`走盤數`、`ROI%`、`平均CLV%`） |
| `mode1_live_fair_odds_latest.csv` | `src/mode1_odds/proxy_backtest.py` / 手動匯出 | 有傳入 `dashboard_live.json` 時輸出 | 全場馬會 1X2 賠率 vs 應有公平賠率、各方向 EV%、馬會抽水%、最佳方向與參考來源 |
| `mode3_backtest_latest.md` | `src/mode3_ai/run_mode3.py` / `self_optimize.py` | 執行 Mode 3 回測或每週自我優化後自動覆寫 | Nested Walk-Forward CV 內外層切分、外層獨立驗收區 vs Pinnacle、完整 `pinnacle_subset` 模型與同口徑分層 EV、進化紀錄 |
| `mode3_backtest_latest.csv` | `src/mode3_ai/run_mode3.py` / `self_optimize.py` | 執行 Mode 3 回測或每週自我優化後自動覆寫 | 結構化模型與分層 EV 指標（`類別`、`子集`、`名稱`、`LogLoss`、`Brier`、`注數`、`ROI%`、`平均CLV%`、`異常跳過`） |
| `mode3_ah_ou_backtest_latest.md` | `src/mode3_ai/run_mode3.py` | 執行 Mode 3 `--mode backtest` 後自動覆寫 | 英超 Walk-Forward O/U 2.5（Model C-OU）與 AH（Model C-AH）模型對比、分層 EV（無濾網 vs 加濾網）與平均 CLV% |
| `mode3_ah_ou_backtest_latest.csv` | `src/mode3_ai/run_mode3.py` | 執行 Mode 3 `--mode backtest` 後自動覆寫 | 結構化 Mode 3 AH & O/U 2.5 模型與分層 EV 數據（`市場`、`類別`、`子集`、`名稱`、`LogLoss`、`Brier`、`注數`、`勝/贏半率%`、`ROI%`、`平均CLV%`、`異常跳過`） |
| `mode2_backtest_latest.md` | `src/mode2_players/backtest_mode2.py` | 執行 Mode 2 當季逐輪無洩漏回測後自動覆寫 | 當季逐輪（GW 1..k-1 無洩漏）1X2 LogLoss/Brier vs 市場基準、O/U 2.5 準確率與 ROI、上下盤 AH 勝率與 ROI、`EV >= 0%/3%/5%` 分層回測 |
| `mode2_backtest_latest.csv` | `src/mode2_players/backtest_mode2.py` | 執行 Mode 2 當季逐輪無洩漏回測後自動覆寫 | 結構化 Mode 2 回測指標（`類別`、`市場`、`分層`、`LogLoss`、`Brier`、`準確率/勝率%`、`注數`、`ROI%`） |
| `db_settlement_summary_latest.md` | `src/mode3_ai/settlement.py` | 每日賽果統一結算後自動覆寫 | `data/db/matches_results.csv` 場數與讓球覆蓋率，及 Mode 1 / Mode 2 / Mode 3 帳本實盤結算損益與 ROI |
| `db_settlement_summary_latest.csv` | `src/mode3_ai/settlement.py` | 每日賽果統一結算後自動覆寫 | 結構化帳本結算表（`模式`、`總筆數`、`已結算`、`新增結算`、`勝/贏半數`、`走盤數`、`總損益(unit)`、`ROI%`） |
| `mode1_above_fair_study_latest.md` | `src/mode1_odds/above_fair_study.py` | 執行 Mode 1 高於公價全買研究後自動覆寫 | `EV > 0%` 全樣本（1X2 / AH / O/U 2.5）口徑 A（首見）vs 口徑 B（臨場／Peak EV）實戰結算、盤口與 EV 區間拆解及逐筆明細 |
| `mode1_above_fair_study_latest.csv` | `src/mode1_odds/above_fair_study.py` | 執行 Mode 1 高於公價全買研究後自動覆寫 | Mode 1 高於公價逐筆明細（開賽日、聯賽、對賽、盤口、方向、盤口線、首見／臨場／最高賠率與 EV%、收盤參考、CLV%、賽果與損益） |
| `mode2_recent_review_latest.md` | `src/common/recent_review.py` | 執行近期三模式回顧後自動覆寫 | Mode 2 近期英超全預測方向（1X2 / O/U 2.5 / 衍生 AH）與正 EV 建議逐筆結算、實際比分與損益摘要 |
| `mode2_recent_review_latest.csv` | `src/common/recent_review.py` | 執行近期三模式回顧後自動覆寫 | Mode 2 近期英超預測與正 EV 對策逐筆結算明細 |
| `mode3_recent_review_latest.md` | `src/common/recent_review.py` | 執行近期三模式回顧後自動覆寫 | Mode 3 近期英超預測機率、對比市場參考 LogLoss/Brier、方向命中與損益結算摘要 |
| `mode3_recent_review_latest.csv` | `src/common/recent_review.py` | 執行近期三模式回顧後自動覆寫 | Mode 3 近期英超預測與結算逐筆明細 |
| `weekly_summary_latest.md` | `src/common/weekly_history.py` | 每日滾動更新與每週一 06:00 HKT 封存時自動覆寫 | Mode 1 / 2 / 3 按 `[Mon 06:00 HKT, next Mon 06:00 HKT)` 切分之每週 KPI、ROI 與 CLV 彙總 |
| `weekly_summary_latest.csv` | `src/common/weekly_history.py` | 每日滾動更新與每週一 06:00 HKT 封存時自動覆寫 | 三模式每週彙總結構化表（`模式`、`週期ID`、`週期區間(HKT)`、`週狀態`、`總筆數`、`已結算`、`待結算`、`勝/贏半/走/輸半/輸`、`勝率%`、`總損益`、`ROI%`、`平均CLV%`） |

## 手動從現有本地快照重建報表

```powershell
.\.venv\Scripts\python.exe -m src.common.report_exporter
```
