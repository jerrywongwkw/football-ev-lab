# Mode 2 近期英超對策與賽果回顧報告（2026-12-17..22）

- **涵蓋英超賽事**：`9` 場（由 `dashboard_live.json` 歷史快照還原賽前最後預測，已全數對齊 `data/db/matches_results.csv`）
- **補寫帳本**：`data/db/mode2_ledger.csv` 已去重寫入 `16` 筆 HKJC 正 EV 建議並完成結算。

## 1. 績效摘要（平注 1 unit）

| 分類 | 總筆數 | 已結算 | 勝/贏半 | 走盤 | 勝率% | 總損益 (unit) | ROI% |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 全部預測方向 · 1X2 主推 | 9 | 9 | 6 | 0 | 66.67% | +0.6800 | +7.56% |
| 全部預測方向 · O/U 2.5 傾向 | 9 | 9 | 6 | 0 | 66.67% | +0.8600 | +9.56% |
| 全部預測方向 · 衍生 AH 傾向 | 9 | 9 | 4 | 0 | 44.44% | -0.9900 | -11.00% |
| 正 EV 建議 · HKJC Value Bets | 16 | 16 | 3 | 0 | 18.75% | -7.3500 | -45.94% |

## 2. 正 EV 建議逐筆明細（HKJC Value Bets）

| 開賽日 | 對賽 | 盤口 | 方向 | 模型機率% | HKJC賠率 | EV% | 實際比分 | 結果 | 損益 |
| :--- | :--- | :--- | :---: | ---: | ---: | ---: | :---: | :---: | ---: |
| 2026-12-19 | AFC Bournemouth vs Coventry City | 1X2 | A | 23.13% | 7.25 | +67.69% | 1-1 | LOSS | -1.0000 |
| 2026-12-19 | AFC Bournemouth vs Coventry City | 1X2 | D | 25.06% | 4.75 | +19.04% | 1-1 | WIN | +3.7500 |
| 2026-12-19 | Brentford vs Newcastle United | 1X2 | D | 28.66% | 3.6 | +3.18% | 1-4 | LOSS | -1.0000 |
| 2026-12-19 | Leeds United vs Fulham | 1X2 | A | 29.07% | 4.25 | +23.55% | 3-0 | LOSS | -1.0000 |
| 2026-12-19 | Liverpool vs Tottenham Hotspur | 1X2 | D | 28.01% | 3.9 | +9.24% | 2-1 | LOSS | -1.0000 |
| 2026-12-19 | Liverpool vs Tottenham Hotspur | 1X2 | A | 31.22% | 3.45 | +7.71% | 2-1 | LOSS | -1.0000 |
| 2026-12-19 | Manchester City vs Hull City | 1X2 | A | 25.92% | 11.0 | +185.12% | 2-1 | LOSS | -1.0000 |
| 2026-12-19 | Manchester City vs Hull City | 1X2 | D | 26.90% | 6.5 | +74.85% | 2-1 | LOSS | -1.0000 |
| 2026-12-20 | Arsenal vs Manchester United | 1X2 | A | 23.40% | 5.7 | +33.38% | 3-2 | LOSS | -1.0000 |
| 2026-12-20 | Arsenal vs Manchester United | 1X2 | D | 24.20% | 5.2 | +25.84% | 3-2 | LOSS | -1.0000 |
| 2026-12-20 | Brighton & Hove Albion vs Ipswich Town | 1X2 | A | 20.05% | 9.5 | +90.48% | 4-0 | LOSS | -1.0000 |
| 2026-12-20 | Brighton & Hove Albion vs Ipswich Town | 1X2 | D | 25.20% | 5.5 | +38.60% | 4-0 | LOSS | -1.0000 |
| 2026-12-20 | Nottingham Forest vs Everton | 1X2 | A | 35.17% | 3.1 | +9.03% | 2-1 | LOSS | -1.0000 |
| 2026-12-20 | Nottingham Forest vs Everton | HILO | O | 54.23% | 1.95 | +5.75% | 2-1 | WIN | +0.9500 |
| 2026-12-20 | Sunderland vs Crystal Palace | HILO | O | 58.68% | 1.95 | +14.43% | 2-2 | WIN | +0.9500 |
| 2026-12-20 | Sunderland vs Crystal Palace | 1X2 | H | 47.78% | 2.33 | +11.33% | 2-2 | LOSS | -1.0000 |

## 3. 全部預測方向逐筆明細（1X2 / O/U 2.5 / 衍生 AH）

| 開賽日 | 對賽 | λ(H/A) | 盤口 | 方向/線 | 模型機率% | 參考賠率 | EV% | 實際比分(球) | 結果 | 損益 |
| :--- | :--- | :---: | :--- | :--- | ---: | ---: | ---: | :---: | :---: | ---: |
| 2026-12-19 | AFC Bournemouth vs Coventry City | 1.84/1.17 | 1X2 | H | 51.82% | 1.38 | -28.49% | 1-1 (2) | LOSS | -1.0000 |
| 2026-12-19 | AFC Bournemouth vs Coventry City | 1.84/1.17 | OU25 | O (2.5) | 57.62% | 1.52 | -12.42% | 1-1 (2) | LOSS | -1.0000 |
| 2026-12-19 | AFC Bournemouth vs Coventry City | 1.84/1.17 | AH | A (-1.25) | 66.55% | 1.98 | +31.77% | 1-1 (2) | WIN | +0.9800 |
| 2026-12-19 | Brentford vs Newcastle United | 1.44/1.15 | 1X2 | H | 42.26% | 1.95 | -17.59% | 1-4 (5) | LOSS | -1.0000 |
| 2026-12-19 | Brentford vs Newcastle United | 1.44/1.15 | OU25 | U (2.5) | 52.20% | 2.29 | +19.54% | 1-4 (5) | LOSS | -1.0000 |
| 2026-12-19 | Brentford vs Newcastle United | 1.44/1.15 | AH | A (-0.5) | 57.75% | 1.84 | +6.27% | 1-4 (5) | WIN | +0.8400 |
| 2026-12-19 | Leeds United vs Fulham | 1.42/1.14 | 1X2 | H | 42.11% | 1.8 | -24.20% | 3-0 (3) | WIN | +0.8000 |
| 2026-12-19 | Leeds United vs Fulham | 1.42/1.14 | OU25 | U (2.5) | 52.77% | 1.79 | -5.54% | 3-0 (3) | LOSS | -1.0000 |
| 2026-12-19 | Leeds United vs Fulham | 1.42/1.14 | AH | A (-0.5) | 57.87% | 1.99 | +15.17% | 3-0 (3) | LOSS | -1.0000 |
| 2026-12-19 | Liverpool vs Tottenham Hotspur | 1.46/1.25 | 1X2 | H | 40.77% | 1.84 | -24.98% | 2-1 (3) | WIN | +0.8400 |
| 2026-12-19 | Liverpool vs Tottenham Hotspur | 1.46/1.25 | OU25 | O (2.5) | 51.01% | 1.61 | -17.87% | 2-1 (3) | WIN | +0.6100 |
| 2026-12-19 | Liverpool vs Tottenham Hotspur | 1.46/1.25 | AH | A (-0.5) | 59.23% | 1.94 | +14.91% | 2-1 (3) | LOSS | -1.0000 |
| 2026-12-19 | Manchester City vs Hull City | 1.63/1.16 | 1X2 | H | 47.18% | 1.24 | -41.50% | 2-1 (3) | WIN | +0.2400 |
| 2026-12-19 | Manchester City vs Hull City | 1.63/1.16 | OU25 | O (2.5) | 52.74% | 1.39 | -26.69% | 2-1 (3) | WIN | +0.3900 |
| 2026-12-19 | Manchester City vs Hull City | 1.63/1.16 | AH | A (-1.75) | 80.64% | 1.89 | +52.42% | 2-1 (3) | WIN | +0.8900 |
| 2026-12-20 | Arsenal vs Manchester United | 1.94/1.24 | 1X2 | H | 52.41% | 1.36 | -28.72% | 3-2 (5) | WIN | +0.3600 |
| 2026-12-20 | Arsenal vs Manchester United | 1.94/1.24 | OU25 | O (2.5) | 61.34% | 1.42 | -12.90% | 3-2 (5) | WIN | +0.4200 |
| 2026-12-20 | Arsenal vs Manchester United | 1.94/1.24 | AH | A (-1.5) | 69.23% | 1.8 | +24.61% | 3-2 (5) | WIN | +0.8000 |
| 2026-12-20 | Brighton & Hove Albion vs Ipswich Town | 1.81/1.02 | 1X2 | H | 54.75% | 1.3 | -28.82% | 4-0 (4) | WIN | +0.3000 |
| 2026-12-20 | Brighton & Hove Albion vs Ipswich Town | 1.81/1.02 | OU25 | O (2.5) | 53.73% | 1.51 | -18.87% | 4-0 (4) | WIN | +0.5100 |
| 2026-12-20 | Brighton & Hove Albion vs Ipswich Town | 1.81/1.02 | AH | A (-1.5) | 68.32% | 1.9 | +29.80% | 4-0 (4) | LOSS | -1.0000 |
| 2026-12-20 | Nottingham Forest vs Everton | 1.45/1.40 | 1X2 | H | 37.44% | 2.14 | -19.88% | 2-1 (3) | WIN | +1.1400 |
| 2026-12-20 | Nottingham Forest vs Everton | 1.45/1.40 | OU25 | O (2.5) | 54.23% | 2.0 | +8.46% | 2-1 (3) | WIN | +1.0000 |
| 2026-12-20 | Nottingham Forest vs Everton | 1.45/1.40 | AH | A (-0.25) | 56.61% | 1.94 | +9.82% | 2-1 (3) | LOSS | -1.0000 |
| 2026-12-20 | Sunderland vs Crystal Palace | 1.77/1.28 | 1X2 | H | 47.78% | 2.29 | +9.42% | 2-2 (4) | LOSS | -1.0000 |
| 2026-12-20 | Sunderland vs Crystal Palace | 1.77/1.28 | OU25 | O (2.5) | 58.68% | 1.93 | +13.25% | 2-2 (4) | WIN | +0.9300 |
| 2026-12-20 | Sunderland vs Crystal Palace | 1.77/1.28 | AH | H (-0.25) | 54.75% | 1.93 | +5.67% | 2-2 (4) | HALF_LOSS | -0.5000 |
