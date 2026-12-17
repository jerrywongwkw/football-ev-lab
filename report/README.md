# Football EV Lab 回測與分析報表 (`report/`)

本資料夾由 `src/common/report_exporter.py` 自動維護，採 `*_latest` 覆寫更新（避免重複累積大量歷史檔案）。
所有 `.csv` 均採 **`utf-8-sig`（含 UTF-8 BOM）** 編碼，可用 Windows Excel 直接開啟而不亂碼。

## 報表檔案清單

| 檔案 | 來源模組 | 更新方式 | 內容說明 |
| :--- | :--- | :--- | :--- |
| `mode1_proxy_backtest_latest.md` | `src/mode1_odds/proxy_backtest.py` | 執行 Mode 1 代理回測後自動覆寫 | 多聯賽軟硬盤去水對比（Power vs Multiplicative）、冷門誤報分析、分聯賽與賠率區間 ROI、即時 Top 10 價值場次 |
| `mode1_proxy_backtest_latest.csv` | `src/mode1_odds/proxy_backtest.py` | 執行 Mode 1 代理回測後自動覆寫 | 結構化分層回測數據（`維度類型`、`分組名稱`、`去水方法`、`EV門檻`、`注數`、`平均賠率`、`勝率%`、`ROI%`） |
| `mode1_live_fair_odds_latest.csv` | `src/mode1_odds/proxy_backtest.py` / 手動匯出 | 有傳入 `dashboard_live.json` 時輸出 | 全場馬會 1X2 賠率 vs 應有公平賠率、各方向 EV%、馬會抽水%、最佳方向與參考來源 |
| `mode3_backtest_latest.md` | `src/mode3_ai/run_mode3.py` / `self_optimize.py` | 執行 Mode 3 回測或每週自我優化後自動覆寫 | Nested Walk-Forward CV 內外層切分、外層獨立驗收區 vs Pinnacle、完整 `pinnacle_subset` 模型與同口徑分層 EV、進化紀錄 |
| `mode3_backtest_latest.csv` | `src/mode3_ai/run_mode3.py` / `self_optimize.py` | 執行 Mode 3 回測或每週自我優化後自動覆寫 | 結構化模型與分層 EV 指標（`類別`、`子集`、`名稱`、`LogLoss`、`Brier`、`注數`、`ROI%`、`平均CLV%`、`異常跳過`） |

## 手動從現有本地快照重建報表

```powershell
.\.venv\Scripts\python.exe -m src.common.report_exporter
```
