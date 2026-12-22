"""Shared backtest and live-odds report exporter (.md and utf-8-sig .csv to report/)."""

from __future__ import annotations

import csv
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
from typing import Any

DEFAULT_REPORT_DIR = Path("report")
DEFAULT_MODE1_JSON = Path("data/history/mode1_proxy_backtest.json")
DEFAULT_LIVE_JSON = Path("public/data/dashboard_live.json")
DEFAULT_MODE3_JSON = Path("data/history/mode3_baseline.json")
DEFAULT_MODE3_AH_OU_JSON = Path("data/history/mode3_ah_ou_backtest.json")
DEFAULT_MODE1_AH_OU_JSON = Path("data/history/mode1_ah_ou_backtest.json")
DEFAULT_MODE2_JSON = Path("data/history/mode2_backtest_2627.json")
DEFAULT_EVO_JSON = Path("data/history/ai_evolution_log.json")

_HKT = timezone(timedelta(hours=8))

MODE1_CSV_HEADERS = [
    "維度類型",
    "分組名稱",
    "去水方法",
    "EV門檻",
    "注數",
    "平均賠率",
    "勝率%",
    "ROI%",
]

MODE1_LIVE_CSV_HEADERS = [
    "開賽時間(HKT)",
    "聯賽",
    "主隊",
    "客隊",
    "馬會主",
    "馬會和",
    "馬會客",
    "公平主",
    "公平和",
    "公平客",
    "主EV%",
    "和EV%",
    "客EV%",
    "馬會抽水%",
    "最佳方向",
    "最佳EV%",
    "參考來源",
    "讓球線",
    "馬會AH主",
    "馬會AH客",
    "公平AH主",
    "公平AH客",
    "AH主EV%",
    "AH客EV%",
    "AH抽水%",
    "AH來源",
    "馬會大2.5",
    "馬會細2.5",
    "公平大2.5",
    "公平細2.5",
    "大2.5EV%",
    "細2.5EV%",
    "OU抽水%",
    "OU來源",
]

MODE3_CSV_HEADERS = [
    "類別",
    "子集",
    "名稱",
    "LogLoss",
    "Brier",
    "注數",
    "ROI%",
    "平均CLV%",
    "異常跳過",
]

MODE2_CSV_HEADERS = [
    "類別",
    "市場",
    "分層",
    "LogLoss",
    "Brier",
    "準確率/勝率%",
    "注數",
    "ROI%",
]

DB_SETTLE_CSV_HEADERS = [
    "模式",
    "總筆數",
    "已結算",
    "新增結算",
    "勝/贏半數",
    "走盤數",
    "總損益(unit)",
    "ROI%",
]

MODE1_AH_OU_CSV_HEADERS = [
    "市場",
    "範圍",
    "分組",
    "EV門檻",
    "注數",
    "平均賠率",
    "勝/贏半率%",
    "走盤數",
    "ROI%",
    "平均CLV%",
]

MODE3_AH_OU_CSV_HEADERS = [
    "市場",
    "類別",
    "子集",
    "名稱",
    "LogLoss",
    "Brier",
    "注數",
    "勝/贏半率%",
    "ROI%",
    "平均CLV%",
    "異常跳過",
]


def _to_hkt_str(iso_str: str | None) -> str:
    """Format an ISO timestamp string into HKT (YYYY-MM-DD HH:MM)."""
    if not iso_str:
        return ""
    try:
        raw = str(iso_str).strip()
        if raw.endswith("Z"):
            raw = raw[:-1] + "+00:00"
        dt = datetime.fromisoformat(raw)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(_HKT).strftime("%Y-%m-%d %H:%M")
    except Exception:  # noqa: BLE001
        return str(iso_str)[:16]


def _fmt_num(val: Any, digits: int = 2, empty: str = "--") -> str:
    """Format numeric value with fixed decimals, or return placeholder when None."""
    if val is None or val == "":
        return empty
    try:
        return f"{float(val):.{digits}f}"
    except (TypeError, ValueError):
        return empty


def _write_csv(path: Path, headers: list[str], rows: list[list[Any]]) -> Path:
    """Write structured rows to CSV using UTF-8 with BOM (utf-8-sig) for Excel."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(headers)
        writer.writerows(rows)
    return path


def _load_json_safe(path: Path) -> Any:
    """Load JSON file if it exists and is valid, otherwise return None."""
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return None


def ensure_report_readme(report_dir: Path = DEFAULT_REPORT_DIR) -> Path:
    """Create or refresh report/README.md describing generated reports and columns."""
    report_dir.mkdir(parents=True, exist_ok=True)
    readme_path = report_dir / "README.md"
    content = """# Football EV Lab 回測與分析報表 (`report/`)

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
.\\.venv\\Scripts\\python.exe -m src.common.report_exporter
```
"""
    readme_path.write_text(content, encoding="utf-8")
    return readme_path


def _calc_hkjc_margin_pct(match: dict[str, Any], hkjc: dict[str, Any]) -> float | None:
    """Return explicit hkjc_margin_pct or compute 1X2 overround percentage."""
    if match.get("hkjc_margin_pct") is not None:
        return float(match["hkjc_margin_pct"])
    try:
        h, d, a = float(hkjc["H"]), float(hkjc["D"]), float(hkjc["A"])
        if h > 1.0 and d > 1.0 and a > 1.0:
            return round(((1.0 / h) + (1.0 / d) + (1.0 / a) - 1.0) * 100.0, 2)
    except (KeyError, TypeError, ValueError, ZeroDivisionError):
        pass
    return None


def _extract_live_match_rows(live_dashboard: dict[str, Any]) -> list[dict[str, Any]]:
    """Normalize dashboard_live.json matches for Markdown Top 10 and live CSV output."""
    rows: list[dict[str, Any]] = []
    for m in live_dashboard.get("matches", []) or []:
        hkjc = m.get("hkjc_1x2") or m.get("hkjc_had") or {}
        fair = m.get("fair_1x2") or {}
        ev = m.get("ev_1x2") or {}
        ref_sources = m.get("ref_sources") or []
        best_ev = m.get("best_ev_pct")
        best_side = m.get("best_side") or ""
        if best_ev is None and ev:
            valid_ev = [(k, v) for k, v in ev.items() if v is not None]
            if valid_ev:
                best_side, best_ev = max(valid_ev, key=lambda item: float(item[1]))
        hk_ah = m.get("hkjc_ah") or []
        f_ah = m.get("fair_ah") or []
        e_ah = m.get("ev_ah") or []
        ah_srcs = m.get("ah_ref_sources") or []
        hk_ou = m.get("hkjc_ou") or []
        f_ou = m.get("fair_ou") or []
        e_ou = m.get("ev_ou") or []
        ou_srcs = m.get("ou_ref_sources") or []
        has_fair = any(fair.get(k) is not None for k in ("H", "D", "A")) or len(f_ah) == 2 or len(f_ou) == 2
        rows.append(
            {
                "kickoff_hkt": _to_hkt_str(m.get("kickoff_utc")),
                "league": m.get("league", ""),
                "home_team": m.get("home_team", ""),
                "away_team": m.get("away_team", ""),
                "hkjc_h": hkjc.get("H"),
                "hkjc_d": hkjc.get("D"),
                "hkjc_a": hkjc.get("A"),
                "fair_h": fair.get("H"),
                "fair_d": fair.get("D"),
                "fair_a": fair.get("A"),
                "ev_h": ev.get("H"),
                "ev_d": ev.get("D"),
                "ev_a": ev.get("A"),
                "margin_pct": _calc_hkjc_margin_pct(m, hkjc),
                "best_side": best_side,
                "best_ev_pct": float(best_ev) if best_ev is not None else None,
                "ref_sources": ", ".join(str(s) for s in ref_sources) if ref_sources else "",
                "ah_line": m.get("ah_line"),
                "hkjc_ah_h": hk_ah[0] if len(hk_ah) == 2 else None,
                "hkjc_ah_a": hk_ah[1] if len(hk_ah) == 2 else None,
                "fair_ah_h": f_ah[0] if len(f_ah) == 2 else None,
                "fair_ah_a": f_ah[1] if len(f_ah) == 2 else None,
                "ev_ah_h": e_ah[0] if len(e_ah) == 2 else None,
                "ev_ah_a": e_ah[1] if len(e_ah) == 2 else None,
                "ah_margin": m.get("hkjc_ah_margin"),
                "ah_sources": ", ".join(str(s) for s in ah_srcs) if ah_srcs else "",
                "hkjc_ou_o": hk_ou[0] if len(hk_ou) == 2 else None,
                "hkjc_ou_u": hk_ou[1] if len(hk_ou) == 2 else None,
                "fair_ou_o": f_ou[0] if len(f_ou) == 2 else None,
                "fair_ou_u": f_ou[1] if len(f_ou) == 2 else None,
                "ev_ou_o": e_ou[0] if len(e_ou) == 2 else None,
                "ev_ou_u": e_ou[1] if len(e_ou) == 2 else None,
                "ou_margin": m.get("hkjc_ou_margin"),
                "ou_sources": ", ".join(str(s) for s in ou_srcs) if ou_srcs else "",
                "has_fair": has_fair,
            }
        )

    matched = [r for r in rows if r["has_fair"] or r["best_ev_pct"] is not None]
    unmatched = [r for r in rows if not (r["has_fair"] or r["best_ev_pct"] is not None)]
    matched.sort(key=lambda r: r["best_ev_pct"] if r["best_ev_pct"] is not None else -999.0, reverse=True)
    unmatched.sort(key=lambda r: r["kickoff_hkt"])
    return matched + unmatched


def export_mode1_report(
    backtest_data: dict[str, Any],
    live_dashboard: dict[str, Any] | None = None,
    report_dir: Path = DEFAULT_REPORT_DIR,
) -> dict[str, Path]:
    """Export Mode 1 proxy backtest and optional live fair-odds reports (.md + utf-8-sig .csv)."""
    report_dir.mkdir(parents=True, exist_ok=True)
    readme_path = ensure_report_readme(report_dir)

    updated_utc = str(backtest_data.get("updated_at") or "")
    updated_hkt = _to_hkt_str(updated_utc)
    leagues = backtest_data.get("leagues") or []
    seasons_used = backtest_data.get("seasons_used") or {}
    all_seasons = sorted({s for slist in seasons_used.values() for s in slist})
    season_span = f"{all_seasons[0]}..{all_seasons[-1]}" if all_seasons else "--"

    tiers_map = backtest_data.get("power_vs_multiplicative_ev_tiers") or {}
    longshot = backtest_data.get("longshot_gt5_ev2") or {}
    by_league = backtest_data.get("by_league_ev2_power_b365") or {}
    by_bucket = backtest_data.get("by_odds_bucket_ev2_power_b365") or {}

    md_lines: list[str] = [
        "# Mode 1 跨聯賽軟硬盤代理回測報告",
        "",
        f"- **更新時間**：`{updated_hkt} HKT`（`{updated_utc}`）",
        f"- **總對齊場數**：`{backtest_data.get('total_matches', 0):,}` 場",
        f"- **涵蓋聯賽**：`{', '.join(leagues)}`（賽季範圍 `{season_span}`）",
        "",
        "## 1. Power vs Multiplicative 去水（對比 B365 / 軟盤最高價）",
        "",
        "| 去水方法 | EV 門檻 | 注數 | 平均賠率 | 勝率% | ROI% |",
        "| :--- | :--- | ---: | ---: | ---: | ---: |",
    ]

    csv_rows: list[list[Any]] = []
    method_labels = [
        ("power_b365", "Power (vs B365)"),
        ("multiplicative_b365", "Multiplicative (vs B365)"),
        ("power_max_b365_avg", "Power (vs max(B365, Avg))"),
    ]
    for method_key, method_label in method_labels:
        tier_dict = tiers_map.get(method_key) or {}
        for ev_key in ("ev_0", "ev_2", "ev_3", "ev_5"):
            stats = tier_dict.get(ev_key) or {}
            ev_label = f"EV >= {ev_key.replace('ev_', '')}%"
            md_lines.append(
                f"| {method_label} | {ev_label} | {stats.get('bets', 0)} | "
                f"{_fmt_num(stats.get('avg_odds'), 3)} | {_fmt_num(stats.get('win_rate_pct'), 2)}% | "
                f"{_fmt_num(stats.get('roi_pct'), 2)}% |"
            )
            csv_rows.append(
                [
                    "ev_tier",
                    method_label,
                    method_key,
                    ev_label,
                    stats.get("bets", 0),
                    _fmt_num(stats.get("avg_odds"), 3, ""),
                    _fmt_num(stats.get("win_rate_pct"), 2, ""),
                    _fmt_num(stats.get("roi_pct"), 2, ""),
                ]
            )

    ls_pow = longshot.get("power") or {}
    ls_mul = longshot.get("multiplicative") or {}
    fp_red = longshot.get("false_positive_reduction_bets", 0)
    md_lines.extend(
        [
            "",
            "## 2. 冷門端（賠率 > 5.0 且 EV >= 2%）誤報對比",
            "",
            "| 去水方法 | 注數 | 平均賠率 | 勝率% | ROI% |",
            "| :--- | ---: | ---: | ---: | ---: |",
            f"| Power 去水 | {ls_pow.get('bets', 0)} | {_fmt_num(ls_pow.get('avg_odds'), 3)} | "
            f"{_fmt_num(ls_pow.get('win_rate_pct'), 2)}% | {_fmt_num(ls_pow.get('roi_pct'), 2)}% |",
            f"| Multiplicative 去水 | {ls_mul.get('bets', 0)} | {_fmt_num(ls_mul.get('avg_odds'), 3)} | "
            f"{_fmt_num(ls_mul.get('win_rate_pct'), 2)}% | {_fmt_num(ls_mul.get('roi_pct'), 2)}% |",
            "",
            f"- Power 去水相比傳統乘法去水減少冷門誤報：**{fp_red} 注**。",
            "",
            "## 3. 分聯賽表現（Power 去水 vs B365，EV >= 2%）",
            "",
            "| 聯賽 | 涵蓋賽季數 | 注數 | 平均賠率 | 勝率% | ROI% |",
            "| :--- | ---: | ---: | ---: | ---: | ---: |",
        ]
    )

    csv_rows.append(
        [
            "longshot_gt5",
            "odds>5.0",
            "power",
            "EV >= 2%",
            ls_pow.get("bets", 0),
            _fmt_num(ls_pow.get("avg_odds"), 3, ""),
            _fmt_num(ls_pow.get("win_rate_pct"), 2, ""),
            _fmt_num(ls_pow.get("roi_pct"), 2, ""),
        ]
    )
    csv_rows.append(
        [
            "longshot_gt5",
            "odds>5.0",
            "multiplicative",
            "EV >= 2%",
            ls_mul.get("bets", 0),
            _fmt_num(ls_mul.get("avg_odds"), 3, ""),
            _fmt_num(ls_mul.get("win_rate_pct"), 2, ""),
            _fmt_num(ls_mul.get("roi_pct"), 2, ""),
        ]
    )

    for lg, stats in by_league.items():
        n_seasons = len(seasons_used.get(lg, []))
        md_lines.append(
            f"| {lg} | {n_seasons} | {stats.get('bets', 0)} | "
            f"{_fmt_num(stats.get('avg_odds'), 3)} | {_fmt_num(stats.get('win_rate_pct'), 2)}% | "
            f"{_fmt_num(stats.get('roi_pct'), 2)}% |"
        )
        csv_rows.append(
            [
                "league",
                lg,
                "power_b365",
                "EV >= 2%",
                stats.get("bets", 0),
                _fmt_num(stats.get("avg_odds"), 3, ""),
                _fmt_num(stats.get("win_rate_pct"), 2, ""),
                _fmt_num(stats.get("roi_pct"), 2, ""),
            ]
        )

    md_lines.extend(
        [
            "",
            "## 4. 分賠率區間表現（Power 去水 vs B365，EV >= 2%）",
            "",
            "| 賠率區間 | 注數 | 平均賠率 | 勝率% | ROI% |",
            "| :--- | ---: | ---: | ---: | ---: |",
        ]
    )
    for bucket, stats in by_bucket.items():
        md_lines.append(
            f"| {bucket} | {stats.get('bets', 0)} | {_fmt_num(stats.get('avg_odds'), 3)} | "
            f"{_fmt_num(stats.get('win_rate_pct'), 2)}% | {_fmt_num(stats.get('roi_pct'), 2)}% |"
        )
        csv_rows.append(
            [
                "odds_bucket",
                bucket,
                "power_b365",
                "EV >= 2%",
                stats.get("bets", 0),
                _fmt_num(stats.get("avg_odds"), 3, ""),
                _fmt_num(stats.get("win_rate_pct"), 2, ""),
                _fmt_num(stats.get("roi_pct"), 2, ""),
            ]
        )

    live_csv_path: Path | None = None
    if live_dashboard is not None:
        live_rows = _extract_live_match_rows(live_dashboard)
        matched_rows = [r for r in live_rows if r["has_fair"] or r["best_ev_pct"] is not None]
        live_hkt = _to_hkt_str(live_dashboard.get("updated_at"))
        md_lines.extend(
            [
                "",
                "## 5. 當下馬會已配對場次 Top 10（依最佳 EV% 排序）",
                "",
                f"- **即時盤口快照時間**：`{live_hkt} HKT`（總馬會場數 `{len(live_rows)}` 場，已配對外圍 `{len(matched_rows)}` 場）",
                "",
            ]
        )
        if matched_rows:
            md_lines.extend(
                [
                    "| 開賽時間(HKT) | 聯賽 | 對賽 | 方向 | 馬會賠率 | 應有公平賠率 | 最佳 EV% | 馬會抽水% | 參考來源 |",
                    "| :--- | :--- | :--- | :---: | ---: | ---: | ---: | ---: | :--- |",
                ]
            )
            for r in matched_rows[:10]:
                side = r["best_side"] or "--"
                hkjc_val = r.get(f"hkjc_{side.lower()}") if side in ("H", "D", "A") else None
                fair_val = r.get(f"fair_{side.lower()}") if side in ("H", "D", "A") else None
                md_lines.append(
                    f"| {r['kickoff_hkt']} | {r['league']} | {r['home_team']} vs {r['away_team']} | "
                    f"{side} | {_fmt_num(hkjc_val, 2)} | {_fmt_num(fair_val, 2)} | "
                    f"{_fmt_num(r['best_ev_pct'], 2)}% | {_fmt_num(r['margin_pct'], 2)}% | "
                    f"{r['ref_sources'] or '--'} |"
                )
        else:
            md_lines.append(
                "> 註：目前本地 `dashboard_live.json` 尚無含外圍公平賠率之配對場次（請執行 `python -m src.mode1_odds.run_pipeline` 或至 GitHub Actions 觸發 Mode 1 更新）。"
            )

        live_csv_rows = [
            [
                r["kickoff_hkt"],
                r["league"],
                r["home_team"],
                r["away_team"],
                _fmt_num(r["hkjc_h"], 2, ""),
                _fmt_num(r["hkjc_d"], 2, ""),
                _fmt_num(r["hkjc_a"], 2, ""),
                _fmt_num(r["fair_h"], 2, ""),
                _fmt_num(r["fair_d"], 2, ""),
                _fmt_num(r["fair_a"], 2, ""),
                _fmt_num(r["ev_h"], 2, ""),
                _fmt_num(r["ev_d"], 2, ""),
                _fmt_num(r["ev_a"], 2, ""),
                _fmt_num(r["margin_pct"], 2, ""),
                r["best_side"],
                _fmt_num(r["best_ev_pct"], 2, ""),
                r["ref_sources"],
                _fmt_num(r["ah_line"], 2, ""),
                _fmt_num(r["hkjc_ah_h"], 2, ""),
                _fmt_num(r["hkjc_ah_a"], 2, ""),
                _fmt_num(r["fair_ah_h"], 2, ""),
                _fmt_num(r["fair_ah_a"], 2, ""),
                _fmt_num(r["ev_ah_h"], 2, ""),
                _fmt_num(r["ev_ah_a"], 2, ""),
                _fmt_num(r["ah_margin"], 2, ""),
                r["ah_sources"],
                _fmt_num(r["hkjc_ou_o"], 2, ""),
                _fmt_num(r["hkjc_ou_u"], 2, ""),
                _fmt_num(r["fair_ou_o"], 2, ""),
                _fmt_num(r["fair_ou_u"], 2, ""),
                _fmt_num(r["ev_ou_o"], 2, ""),
                _fmt_num(r["ev_ou_u"], 2, ""),
                _fmt_num(r["ou_margin"], 2, ""),
                r["ou_sources"],
            ]
            for r in live_rows
        ]
        live_csv_path = _write_csv(
            report_dir / "mode1_live_fair_odds_latest.csv",
            MODE1_LIVE_CSV_HEADERS,
            live_csv_rows,
        )

    md_path = report_dir / "mode1_proxy_backtest_latest.md"
    md_path.write_text("\n".join(md_lines) + "\n", encoding="utf-8")
    csv_path = _write_csv(
        report_dir / "mode1_proxy_backtest_latest.csv",
        MODE1_CSV_HEADERS,
        csv_rows,
    )

    out = {"readme": readme_path, "md": md_path, "csv": csv_path}
    if live_csv_path is not None:
        out["live_csv"] = live_csv_path
    return out


def export_mode3_report(
    baseline_data: dict[str, Any],
    evolution_log: list[dict[str, Any]] | None = None,
    report_dir: Path = DEFAULT_REPORT_DIR,
) -> dict[str, Path]:
    """Export Mode 3 Walk-Forward & Nested CV backtest report (.md + utf-8-sig .csv)."""
    report_dir.mkdir(parents=True, exist_ok=True)
    readme_path = ensure_report_readme(report_dir)

    updated_utc = str(baseline_data.get("updated_at") or "")
    updated_hkt = _to_hkt_str(updated_utc)
    seasons = ", ".join(str(s) for s in (baseline_data.get("seasons") or []))
    nested_cv = baseline_data.get("nested_cv") or {}
    outer_holdout = baseline_data.get("outer_holdout_metrics") or {}
    subsets = baseline_data.get("subsets") or {}
    pinnacle_sub = subsets.get("pinnacle_subset") or {}
    avg_sub = subsets.get("avg_fallback_subset") or {}

    pinnacle_metrics = pinnacle_sub.get("metrics") or baseline_data.get("metrics") or {}
    pinnacle_strat = pinnacle_sub.get("stratified_ev") or baseline_data.get("stratified_ev") or {}

    md_lines: list[str] = [
        "# Mode 3 AI Walk-Forward 與 Nested CV 回測報告",
        "",
        f"- **更新時間**：`{updated_hkt} HKT`（`{updated_utc}`）",
        f"- **聯賽 / 模型版本**：`{baseline_data.get('league', 'EPL')}` / `{baseline_data.get('champion_version', '--')}`（後端 `{baseline_data.get('tree_backend', '--')}`）",
        f"- **市場基準狀態**：`{baseline_data.get('benchmark_status', '--')}`",
        f"- **歷史總場數**：`{baseline_data.get('history_matches', 0):,}` 場（賽季 `{seasons}`）；樣本外 `{baseline_data.get('oos_matches', 0):,}` 場（`{baseline_data.get('oos_start_date', '--')}..{baseline_data.get('oos_end_date', '--')}`）",
        "",
        "## 1. Nested Walk-Forward CV 切分與外層獨立驗收區",
        "",
        f"- **內層尋優區**：`{nested_cv.get('inner_matches', '--')}` 場（`date <= {nested_cv.get('inner_max_date', '--')}`）",
        f"- **外層鎖定驗收區**：`{nested_cv.get('outer_matches', '--')}` 場（`date >= {nested_cv.get('outer_start_date', '--')}`，完全未參與 Optuna 調參）",
        "",
        "| 評估對象（外層驗收區） | LogLoss | Brier | 模擬注數 | 模擬 ROI% |",
        "| :--- | ---: | ---: | ---: | ---: |",
    ]

    csv_rows: list[list[Any]] = []
    for key, label in (
        ("champion_outer", "Champion (調整前)"),
        ("challenger_outer", "Challenger (本輪候選)"),
        ("market_outer", "Pinnacle 收盤基準"),
    ):
        m = outer_holdout.get(key) or {}
        if m:
            md_lines.append(
                f"| {label} | {_fmt_num(m.get('log_loss'), 4)} | {_fmt_num(m.get('brier_score'), 4)} | "
                f"{m.get('sim_bets', 0)} | {_fmt_num(m.get('sim_roi_pct'), 2)}% |"
            )
            csv_rows.append(
                [
                    "outer_holdout",
                    "outer_300",
                    key,
                    _fmt_num(m.get("log_loss"), 4, ""),
                    _fmt_num(m.get("brier_score"), 4, ""),
                    m.get("sim_bets", 0),
                    _fmt_num(m.get("sim_roi_pct"), 2, ""),
                    "",
                    "",
                ]
            )

    pin_count = pinnacle_sub.get("matches", baseline_data.get("oos_matches", 0))
    md_lines.extend(
        [
            "",
            f"## 2. 完整 `pinnacle_subset`（{pin_count} 場）各模型表現對比",
            "",
            "| 模型 | LogLoss | Brier | 模擬注數 | 模擬 ROI% |",
            "| :--- | ---: | ---: | ---: | ---: |",
        ]
    )

    model_labels = [
        ("model_a_dc", "Model A: Dixon-Coles 泊松"),
        ("model_b_tree", "Model B: 樹模型（精簡差值特徵）"),
        ("ensemble_raw", "Raw Ensemble (DC + Tree)"),
        ("ensemble_calibrated", "Ensemble + 溫度校準"),
        ("model_c_market_anchored", "Model C: 市場先驗 L2 收縮融合"),
        ("market_baseline", "Market Baseline (Pinnacle 收盤)"),
    ]
    for m_key, m_label in model_labels:
        m = pinnacle_metrics.get(m_key)
        if not m:
            continue
        md_lines.append(
            f"| {m_label} | {_fmt_num(m.get('log_loss'), 4)} | {_fmt_num(m.get('brier_score'), 4)} | "
            f"{m.get('sim_bets', 0)} | {_fmt_num(m.get('sim_roi_pct'), 2)}% |"
        )
        csv_rows.append(
            [
                "model_metrics",
                "pinnacle_subset",
                m_key,
                _fmt_num(m.get("log_loss"), 4, ""),
                _fmt_num(m.get("brier_score"), 4, ""),
                m.get("sim_bets", 0),
                _fmt_num(m.get("sim_roi_pct"), 2, ""),
                "",
                "",
            ]
        )

    if avg_sub:
        avg_metrics = avg_sub.get("metrics") or {}
        for m_key, m in avg_metrics.items():
            csv_rows.append(
                [
                    "model_metrics",
                    "avg_fallback_subset",
                    m_key,
                    _fmt_num(m.get("log_loss"), 4, ""),
                    _fmt_num(m.get("brier_score"), 4, ""),
                    m.get("sim_bets", 0),
                    _fmt_num(m.get("sim_roi_pct"), 2, ""),
                    "",
                    "",
                ]
            )
        mc_avg = avg_metrics.get("model_c_market_anchored") or {}
        mkt_avg = avg_metrics.get("market_baseline") or {}
        md_lines.extend(
            [
                "",
                f"- **已隔離 `avg_fallback_subset`（{avg_sub.get('matches', 0)} 場，缺 Pinnacle 賠率賽季）**："
                f"Model C `LogLoss={_fmt_num(mc_avg.get('log_loss'), 4)}` / `Brier={_fmt_num(mc_avg.get('brier_score'), 4)}`（vs Avg 基準 `{_fmt_num(mkt_avg.get('log_loss'), 4)}` / `{_fmt_num(mkt_avg.get('brier_score'), 4)}`）。",
            ]
        )

    md_lines.extend(
        [
            "",
            "## 3. `pinnacle_subset` 同口徑開盤（`open_*`）分層 EV 回測",
            "",
            "| EV 門檻 | 無濾網注數 | 無濾網 ROI% | 無濾網平均 CLV% | 加濾網注數 | 加濾網 ROI% | 加濾網平均 CLV% | 跳過異常(>15%) |",
            "| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
        ]
    )

    for ev_key in ("ev_0", "ev_3", "ev_5", "ev_8"):
        tier = pinnacle_strat.get(ev_key) or {}
        unfilt = tier.get("unfiltered") or {}
        filt = tier.get("filtered") or {}
        label = f"EV >= {tier.get('threshold_pct', ev_key.replace('ev_', ''))}%"
        md_lines.append(
            f"| {label} | {unfilt.get('bets', 0)} | {_fmt_num(unfilt.get('roi_pct'), 2)}% | "
            f"{_fmt_num(unfilt.get('avg_clv_pct'), 2)}% | {filt.get('bets', 0)} | "
            f"{_fmt_num(filt.get('roi_pct'), 2)}% | {_fmt_num(filt.get('avg_clv_pct'), 2)}% | "
            f"{filt.get('anomaly_skipped', 0)} |"
        )
        csv_rows.append(
            [
                "stratified_ev_unfiltered",
                "pinnacle_subset",
                ev_key,
                "",
                "",
                unfilt.get("bets", 0),
                _fmt_num(unfilt.get("roi_pct"), 2, ""),
                _fmt_num(unfilt.get("avg_clv_pct"), 2, ""),
                0,
            ]
        )
        csv_rows.append(
            [
                "stratified_ev_filtered",
                "pinnacle_subset",
                ev_key,
                "",
                "",
                filt.get("bets", 0),
                _fmt_num(filt.get("roi_pct"), 2, ""),
                _fmt_num(filt.get("avg_clv_pct"), 2, ""),
                filt.get("anomaly_skipped", 0),
            ]
        )

    md_lines.extend(["", "## 4. Champion vs. Challenger 守門員進化紀錄", ""])
    if evolution_log:
        md_lines.extend(
            [
                "| 時間(HKT) | 判定 | 現役版本 | Champion LL / Brier | Challenger LL / Brier | 市場狀態 | Trials |",
                "| :--- | :---: | :--- | :---: | :---: | :--- | ---: |",
            ]
        )
        for entry in evolution_log[-10:]:
            md_lines.append(
                f"| {_to_hkt_str(entry.get('timestamp'))} | {entry.get('decision', '--')} | "
                f"{entry.get('champion_version', '--')} | "
                f"{_fmt_num(entry.get('champion_log_loss'), 4)} / {_fmt_num(entry.get('champion_brier'), 4)} | "
                f"{_fmt_num(entry.get('challenger_log_loss'), 4)} / {_fmt_num(entry.get('challenger_brier'), 4)} | "
                f"{entry.get('benchmark_status', '--')} | {entry.get('trials_completed', '--')} |"
            )
    else:
        md_lines.append("> 尚無進化紀錄。")

    md_path = report_dir / "mode3_backtest_latest.md"
    md_path.write_text("\n".join(md_lines) + "\n", encoding="utf-8")
    csv_path = _write_csv(
        report_dir / "mode3_backtest_latest.csv",
        MODE3_CSV_HEADERS,
        csv_rows,
    )
    return {"readme": readme_path, "md": md_path, "csv": csv_path}


def export_mode2_report(
    backtest_data: dict[str, Any],
    report_dir: Path = DEFAULT_REPORT_DIR,
) -> dict[str, Path]:
    """Export Mode 2 current-season GW-by-GW zero-leakage backtest report."""
    report_dir.mkdir(parents=True, exist_ok=True)
    readme_path = ensure_report_readme(report_dir)

    updated_utc = str(backtest_data.get("updated_at") or "")
    updated_hkt = _to_hkt_str(updated_utc)
    gw_range = backtest_data.get("gw_range") or "--"
    m1x2 = backtest_data.get("metrics_1x2") or {}
    mou = backtest_data.get("metrics_ou25") or {}
    mah = backtest_data.get("metrics_ah") or {}
    strat = backtest_data.get("stratified_ev") or {}

    md_lines: list[str] = [
        "# Mode 2 當季（2627）逐輪無洩漏回測報告",
        "",
        f"- **更新時間**：`{updated_hkt} HKT`（`{updated_utc}`）",
        f"- **賽季 / 評估輪次**：`{backtest_data.get('season', '2627')}` / `{gw_range}`（暖機前 `{backtest_data.get('warmup_gws', 5)}` 輪）",
        f"- **評估對齊場數**：`{backtest_data.get('evaluated_matches', 0)}` 場（嚴格僅用 `1 .. k-1` 輪累計數據：`{backtest_data.get('zero_leakage_verified', True)}`）",
        "",
        "## 1. 核心市場表現（1X2 / 大小球 2.5 / 上下盤讓球）",
        "",
        "| 市場 / 模型 | LogLoss | Brier | 準確率/勝率% | 注數 | ROI% |",
        "| :--- | ---: | ---: | ---: | ---: | ---: |",
        f"| 1X2 Mode 2 (Dixon-Coles) | {_fmt_num(m1x2.get('model_log_loss'), 4)} | {_fmt_num(m1x2.get('model_brier'), 4)} | {_fmt_num(m1x2.get('accuracy_pct'), 2)}% | {m1x2.get('matches', 0)} | -- |",
        f"| 1X2 市場基準 (Power 去水) | {_fmt_num(m1x2.get('market_log_loss'), 4)} | {_fmt_num(m1x2.get('market_brier'), 4)} | -- | {m1x2.get('market_matches', 0)} | -- |",
        f"| O/U 2.5 方向預測 | -- | -- | {_fmt_num(mou.get('accuracy_pct'), 2)}% | {mou.get('matches', 0)} | {_fmt_num(mou.get('flat_best_ev_roi_pct'), 2)}% |",
        f"| 上下盤讓球 (AH) 方向 | -- | -- | {_fmt_num(mah.get('win_or_half_win_rate_pct'), 2)}% | {mah.get('matches', 0)} | {_fmt_num(mah.get('flat_best_ev_roi_pct'), 2)}% |",
        "",
        "## 2. 分層 EV 回測（`EV >= 0% / 3% / 5%`）",
        "",
        "| 市場 | EV 門檻 | 勝率/贏半% | 注數 | ROI% |",
        "| :--- | :--- | ---: | ---: | ---: |",
    ]

    csv_rows: list[list[Any]] = [
        ["core", "1X2", "mode2", _fmt_num(m1x2.get("model_log_loss"), 4, ""), _fmt_num(m1x2.get("model_brier"), 4, ""), _fmt_num(m1x2.get("accuracy_pct"), 2, ""), m1x2.get("matches", 0), ""],
        ["core", "1X2", "market_baseline", _fmt_num(m1x2.get("market_log_loss"), 4, ""), _fmt_num(m1x2.get("market_brier"), 4, ""), "", m1x2.get("market_matches", 0), ""],
        ["core", "OU25", "direction", "", "", _fmt_num(mou.get("accuracy_pct"), 2, ""), mou.get("matches", 0), _fmt_num(mou.get("flat_best_ev_roi_pct"), 2, "")],
        ["core", "AH", "direction", "", "", _fmt_num(mah.get("win_or_half_win_rate_pct"), 2, ""), mah.get("matches", 0), _fmt_num(mah.get("flat_best_ev_roi_pct"), 2, "")],
    ]

    for mkt_key, mkt_label in (("had_1x2", "1X2"), ("ou25", "O/U 2.5"), ("ah", "上下盤 AH"), ("combined", "全市場合計")):
        tier_map = strat.get(mkt_key) or {}
        for ev_key in ("ev_0", "ev_3", "ev_5"):
            t = tier_map.get(ev_key) or {}
            ev_label = f"EV >= {ev_key.replace('ev_', '')}%"
            md_lines.append(
                f"| {mkt_label} | {ev_label} | {_fmt_num(t.get('win_rate_pct'), 2)}% | {t.get('bets', 0)} | {_fmt_num(t.get('roi_pct'), 2)}% |"
            )
            csv_rows.append(
                [
                    "stratified_ev",
                    mkt_key,
                    ev_key,
                    "",
                    "",
                    _fmt_num(t.get("win_rate_pct"), 2, ""),
                    t.get("bets", 0),
                    _fmt_num(t.get("roi_pct"), 2, ""),
                ]
            )

    md_path = report_dir / "mode2_backtest_latest.md"
    md_path.write_text("\n".join(md_lines) + "\n", encoding="utf-8")
    csv_path = _write_csv(report_dir / "mode2_backtest_latest.csv", MODE2_CSV_HEADERS, csv_rows)
    return {"readme": readme_path, "md": md_path, "csv": csv_path}


def export_db_settlement_report(
    db_summary: dict[str, Any],
    report_dir: Path = DEFAULT_REPORT_DIR,
) -> dict[str, Path]:
    """Export unified 3-mode ledger settlement summary (.md + utf-8-sig .csv)."""
    report_dir.mkdir(parents=True, exist_ok=True)
    readme_path = ensure_report_readme(report_dir)

    updated_utc = str(db_summary.get("updated_at") or "")
    updated_hkt = _to_hkt_str(updated_utc)
    modes = db_summary.get("modes") or {}

    md_lines: list[str] = [
        "# 三模式統一賽果與帳本結算摘要",
        "",
        f"- **更新時間**：`{updated_hkt} HKT`（`{updated_utc}`）",
        f"- **已收錄賽果總場數**：`{db_summary.get('results_total', 0)}` 場（含讓球盤口 `{db_summary.get('ah_covered', 0)}` 場）",
        "",
        "| 模式 | 總筆數 | 已結算 | 新增結算 | 勝/贏半數 | 走盤數 | 總損益(unit) | ROI% |",
        "| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]

    csv_rows: list[list[Any]] = []
    for mode_key in ("mode1", "mode2", "mode3"):
        m = modes.get(mode_key) or {}
        md_lines.append(
            f"| {mode_key.upper()} | {m.get('total', 0)} | {m.get('settled', 0)} | "
            f"{m.get('newly_settled', 0)} | {m.get('wins_or_half_wins', 0)} | "
            f"{m.get('pushes', 0)} | {_fmt_num(m.get('total_pnl_unit'), 4)} | {_fmt_num(m.get('roi_pct'), 2)}% |"
        )
        csv_rows.append(
            [
                mode_key.upper(),
                m.get("total", 0),
                m.get("settled", 0),
                m.get("newly_settled", 0),
                m.get("wins_or_half_wins", 0),
                m.get("pushes", 0),
                _fmt_num(m.get("total_pnl_unit"), 4, ""),
                _fmt_num(m.get("roi_pct"), 2, ""),
            ]
        )

    md_path = report_dir / "db_settlement_summary_latest.md"
    md_path.write_text("\n".join(md_lines) + "\n", encoding="utf-8")
    csv_path = _write_csv(report_dir / "db_settlement_summary_latest.csv", DB_SETTLE_CSV_HEADERS, csv_rows)
    return {"readme": readme_path, "md": md_path, "csv": csv_path}


def export_mode1_ah_ou_report(
    data: dict[str, Any],
    report_dir: Path = DEFAULT_REPORT_DIR,
) -> dict[str, Path]:
    """Export Mode 1 AH & O/U 2.5 multi-league proxy backtest (.md + utf-8-sig .csv)."""
    report_dir.mkdir(parents=True, exist_ok=True)
    readme_path = ensure_report_readme(report_dir)

    updated_utc = str(data.get("updated_at") or "")
    updated_hkt = _to_hkt_str(updated_utc)
    core_leagues = ", ".join(data.get("core_3_leagues") or ["E0", "SP1", "D1"])
    all_leagues = ", ".join(data.get("leagues") or [])
    ah = data.get("ah") or {}
    ou = data.get("ou25") or {}

    md_lines: list[str] = [
        "# Mode 1 跨聯賽 AH（亞洲讓球）與 O/U 2.5（大小球）同口徑回測報告",
        "",
        f"- **更新時間**：`{updated_hkt} HKT`（`{updated_utc}`）",
        f"- **口徑鎖定**：開盤軟盤（`B365` / `max(B365, Avg)`）對比開盤 Pinnacle（`PAHH/PAHA`、`P>2.5/P<2.5`，2-Way Power 去水）；CLV% 對比同線收盤 Pinnacle（`PCAHH/PCAHA`、`PC>2.5/PC<2.5`）",
        f"- **核心 3 聯賽**：`{core_leagues}`（AH `{ah.get('core_3_matches', 0):,}` 場 / O/U `{ou.get('core_3_matches', 0):,}` 場）；**全 6 聯賽**：`{all_leagues}`（AH `{ah.get('total_matches', 0):,}` 場 / O/U `{ou.get('total_matches', 0):,}` 場）",
        "",
        "## 1. 亞洲讓球（AH）回測（vs B365 開盤）",
        "",
        "| 範圍 / 聯賽 | EV 門檻 | 注數 | 平均賠率 | 勝/贏半率% | 走盤數 | ROI% | 平均 CLV% |",
        "| :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    csv_rows: list[list[Any]] = []

    def _add_ah_row(scope: str, group: str, tier_label: str, st: dict[str, Any]) -> None:
        win_r = st.get("win_or_half_rate_pct", st.get("win_rate_pct"))
        md_lines.append(
            f"| {scope} · {group} | {tier_label} | {st.get('bets', 0)} | "
            f"{_fmt_num(st.get('avg_odds'), 3)} | {_fmt_num(win_r, 2)}% | "
            f"{st.get('pushes', 0)} | {_fmt_num(st.get('roi_pct'), 2)}% | "
            f"{_fmt_num(st.get('avg_clv_pct'), 2)}% |"
        )
        csv_rows.append(
            [
                "AH",
                scope,
                group,
                tier_label,
                st.get("bets", 0),
                _fmt_num(st.get("avg_odds"), 3, ""),
                _fmt_num(win_r, 2, ""),
                st.get("pushes", 0),
                _fmt_num(st.get("roi_pct"), 2, ""),
                _fmt_num(st.get("avg_clv_pct"), 2, ""),
            ]
        )

    for scope_key, scope_label in (
        ("core_3_tiers", "核心3聯賽"),
        ("core_3_max_soft_tiers", "核心3聯賽(max軟盤)"),
        ("all_6_tiers", "全6聯賽"),
    ):
        tmap = ah.get(scope_key) or {}
        for ev_k in ("ev_0", "ev_1", "ev_2", "ev_3", "ev_5"):
            if ev_k in tmap:
                _add_ah_row(scope_label, "合計", f"EV >= {ev_k.replace('ev_', '')}%", tmap[ev_k])

    for lg, lg_map in (ah.get("core_3_by_league") or {}).items():
        for ev_k in ("ev_0", "ev_2"):
            if ev_k in lg_map:
                _add_ah_row("核心分聯賽", lg, f"EV >= {ev_k.replace('ev_', '')}%", lg_map[ev_k])

    for lg, st in (ah.get("all_by_league_ev2") or {}).items():
        if lg not in (data.get("core_3_leagues") or []):
            _add_ah_row("其他聯賽", lg, "EV >= 2%", st)

    md_lines.extend(
        [
            "",
            "### 1.1 AH 盤口類型拆解（四分球 `±0.25/0.75/...` vs 半/整數盤 `0/±0.5/±1.0`）",
            "",
            "| 範圍 / 盤口類型 | EV 門檻 | 注數 | 平均賠率 | 勝/贏半率% | 走盤數 | ROI% | 平均 CLV% |",
            "| :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: |",
        ]
    )
    for lt_scope, lt_label in (("core_3_by_line_type", "核心3聯賽"), ("all_6_by_line_type", "全6聯賽")):
        lt_map = ah.get(lt_scope) or {}
        for lt_key, lt_name in (("quarter", "四分球盤"), ("half_or_whole", "半/整數盤")):
            sub_map = lt_map.get(lt_key) or {}
            for ev_k in ("ev_0", "ev_2"):
                if ev_k in sub_map:
                    _add_ah_row(lt_label, lt_name, f"EV >= {ev_k.replace('ev_', '')}%", sub_map[ev_k])

    md_lines.extend(
        [
            "",
            "## 2. 大小球（O/U 2.5）回測（vs B365 開盤）",
            "",
            "| 範圍 / 分組 | EV 門檻 | 注數 | 平均賠率 | 勝率% | ROI% | 平均 CLV% |",
            "| :--- | :--- | ---: | ---: | ---: | ---: | ---: |",
        ]
    )

    def _add_ou_row(scope: str, group: str, tier_label: str, st: dict[str, Any]) -> None:
        win_r = st.get("win_rate_pct")
        md_lines.append(
            f"| {scope} · {group} | {tier_label} | {st.get('bets', 0)} | "
            f"{_fmt_num(st.get('avg_odds'), 3)} | {_fmt_num(win_r, 2)}% | "
            f"{_fmt_num(st.get('roi_pct'), 2)}% | {_fmt_num(st.get('avg_clv_pct'), 2)}% |"
        )
        csv_rows.append(
            [
                "OU25",
                scope,
                group,
                tier_label,
                st.get("bets", 0),
                _fmt_num(st.get("avg_odds"), 3, ""),
                _fmt_num(win_r, 2, ""),
                0,
                _fmt_num(st.get("roi_pct"), 2, ""),
                _fmt_num(st.get("avg_clv_pct"), 2, ""),
            ]
        )

    for scope_key, scope_label in (
        ("core_3_tiers", "核心3聯賽"),
        ("core_3_max_soft_tiers", "核心3聯賽(max軟盤)"),
        ("all_6_tiers", "全6聯賽"),
    ):
        tmap = ou.get(scope_key) or {}
        for ev_k in ("ev_0", "ev_1", "ev_2", "ev_3", "ev_5"):
            if ev_k in tmap:
                _add_ou_row(scope_label, "合計", f"EV >= {ev_k.replace('ev_', '')}%", tmap[ev_k])

    for lg, lg_map in (ou.get("core_3_by_league") or {}).items():
        for ev_k in ("ev_0", "ev_2"):
            if ev_k in lg_map:
                _add_ou_row("核心分聯賽", lg, f"EV >= {ev_k.replace('ev_', '')}%", lg_map[ev_k])

    for lg, st in (ou.get("all_by_league_ev2") or {}).items():
        if lg not in (data.get("core_3_leagues") or []):
            _add_ou_row("其他聯賽", lg, "EV >= 2%", st)

    for side_scope, side_label in (("core_3_by_side", "核心3聯賽方向"), ("all_6_by_side", "全6聯賽方向")):
        smap = ou.get(side_scope) or {}
        for s_key in ("OVER", "UNDER"):
            sub_map = smap.get(s_key) or {}
            for ev_k in ("ev_0", "ev_2"):
                if ev_k in sub_map:
                    _add_ou_row(side_label, s_key, f"EV >= {ev_k.replace('ev_', '')}%", sub_map[ev_k])

    md_path = report_dir / "mode1_ah_ou_backtest_latest.md"
    md_path.write_text("\n".join(md_lines) + "\n", encoding="utf-8")
    csv_path = _write_csv(
        report_dir / "mode1_ah_ou_backtest_latest.csv",
        MODE1_AH_OU_CSV_HEADERS,
        csv_rows,
    )
    return {"readme": readme_path, "md": md_path, "csv": csv_path}


def export_mode3_ah_ou_report(
    data: dict[str, Any],
    report_dir: Path = DEFAULT_REPORT_DIR,
) -> dict[str, Path]:
    """Export Mode 3 EPL Walk-Forward AH & O/U 2.5 backtest (.md + utf-8-sig .csv)."""
    report_dir.mkdir(parents=True, exist_ok=True)
    readme_path = ensure_report_readme(report_dir)

    updated_utc = str(data.get("updated_at") or "")
    updated_hkt = _to_hkt_str(updated_utc)
    seasons = ", ".join(str(s) for s in (data.get("seasons") or []))

    md_lines: list[str] = [
        "# Mode 3 英超 Walk-Forward AH 與 O/U 2.5 回測報告",
        "",
        f"- **更新時間**：`{updated_hkt} HKT`（`{updated_utc}`）",
        f"- **聯賽 / 總樣本**：`{data.get('league', 'EPL')}` / `{data.get('history_matches', 0):,}` 場（賽季 `{seasons}`）；樣本外 `{data.get('oos_matches', 0):,}` 場（`{data.get('oos_start_date', '--')}..{data.get('oos_end_date', '--')}`）",
        "- **嚴格隔離**：`pinnacle_subset`（`2223–2526` 具完整開收盤 Pinnacle 欄位）與 `avg_fallback_subset`（`2627`）分開統計；Model C 僅以折內殘差融合開盤先驗，同口徑對比開盤賠率。",
        "",
    ]
    csv_rows: list[list[Any]] = []

    for mkt_key, mkt_title in (("ou25", "O/U 2.5（大小球 2.5）"), ("ah", "AH（亞洲讓球）")):
        mkt_block = data.get(mkt_key) or {}
        subsets = mkt_block.get("subsets") or {}
        pin_sub = subsets.get("pinnacle_subset") or {}
        avg_sub = subsets.get("avg_fallback_subset") or {}
        pin_metrics = pin_sub.get("metrics") or {}
        pin_strat = pin_sub.get("stratified_ev") or {}

        md_lines.extend(
            [
                f"## {mkt_title} — `pinnacle_subset`（{pin_sub.get('matches', 0)} 場）",
                "",
                "| 模型 | LogLoss | Brier | 備註 |",
                "| :--- | ---: | ---: | :--- |",
            ]
        )
        for m_name, m_vals in pin_metrics.items():
            md_lines.append(
                f"| {m_name} | {_fmt_num(m_vals.get('log_loss'), 4)} | {_fmt_num(m_vals.get('brier_score'), 4)} | 樣本外對齊 |"
            )
            csv_rows.append(
                [
                    mkt_key.upper(),
                    "model_metrics",
                    "pinnacle_subset",
                    m_name,
                    _fmt_num(m_vals.get("log_loss"), 4, ""),
                    _fmt_num(m_vals.get("brier_score"), 4, ""),
                    m_vals.get("matches", pin_sub.get("matches", 0)),
                    "",
                    "",
                    "",
                    "",
                ]
            )
        if avg_sub and avg_sub.get("matches", 0) > 0:
            for m_name, m_vals in (avg_sub.get("metrics") or {}).items():
                csv_rows.append(
                    [
                        mkt_key.upper(),
                        "model_metrics",
                        "avg_fallback_subset",
                        m_name,
                        _fmt_num(m_vals.get("log_loss"), 4, ""),
                        _fmt_num(m_vals.get("brier_score"), 4, ""),
                        m_vals.get("matches", avg_sub.get("matches", 0)),
                        "",
                        "",
                        "",
                        "",
                    ]
                )

        md_lines.extend(
            [
                "",
                "| EV 門檻 | 無濾網注數 | 無濾網勝/贏半% | 無濾網 ROI% | 無濾網 CLV% | 加濾網注數 | 加濾網勝/贏半% | 加濾網 ROI% | 加濾網 CLV% | 跳過異常 |",
                "| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
            ]
        )
        for ev_k in ("ev_0", "ev_2", "ev_3", "ev_5"):
            t = pin_strat.get(ev_k) or {}
            uf = t.get("unfiltered") or {}
            fl = t.get("filtered") or {}
            uf_win = uf.get("win_or_half_rate_pct", uf.get("win_rate_pct"))
            fl_win = fl.get("win_or_half_rate_pct", fl.get("win_rate_pct"))
            lbl = f"EV >= {t.get('threshold_pct', ev_k.replace('ev_', ''))}%"
            md_lines.append(
                f"| {lbl} | {uf.get('bets', 0)} | {_fmt_num(uf_win, 2)}% | {_fmt_num(uf.get('roi_pct'), 2)}% | {_fmt_num(uf.get('avg_clv_pct'), 2)}% | "
                f"{fl.get('bets', 0)} | {_fmt_num(fl_win, 2)}% | {_fmt_num(fl.get('roi_pct'), 2)}% | {_fmt_num(fl.get('avg_clv_pct'), 2)}% | {fl.get('anomaly_skipped', 0)} |"
            )
            csv_rows.append(
                [
                    mkt_key.upper(),
                    "stratified_ev_unfiltered",
                    "pinnacle_subset",
                    ev_k,
                    "",
                    "",
                    uf.get("bets", 0),
                    _fmt_num(uf_win, 2, ""),
                    _fmt_num(uf.get("roi_pct"), 2, ""),
                    _fmt_num(uf.get("avg_clv_pct"), 2, ""),
                    0,
                ]
            )
            csv_rows.append(
                [
                    mkt_key.upper(),
                    "stratified_ev_filtered",
                    "pinnacle_subset",
                    ev_k,
                    "",
                    "",
                    fl.get("bets", 0),
                    _fmt_num(fl_win, 2, ""),
                    _fmt_num(fl.get("roi_pct"), 2, ""),
                    _fmt_num(fl.get("avg_clv_pct"), 2, ""),
                    fl.get("anomaly_skipped", 0),
                ]
            )
        md_lines.append("")

    md_path = report_dir / "mode3_ah_ou_backtest_latest.md"
    md_path.write_text("\n".join(md_lines) + "\n", encoding="utf-8")
    csv_path = _write_csv(
        report_dir / "mode3_ah_ou_backtest_latest.csv",
        MODE3_AH_OU_CSV_HEADERS,
        csv_rows,
    )
    return {"readme": readme_path, "md": md_path, "csv": csv_path}


def export_all_from_disk(report_dir: Path = DEFAULT_REPORT_DIR) -> dict[str, Path]:
    """Generate Mode 1, Mode 2, and Mode 3 reports from existing local history JSONs."""
    exported: dict[str, Path] = {"readme": ensure_report_readme(report_dir)}
    m1 = _load_json_safe(DEFAULT_MODE1_JSON)
    live = _load_json_safe(DEFAULT_LIVE_JSON)
    if isinstance(m1, dict):
        res1 = export_mode1_report(m1, live_dashboard=live if isinstance(live, dict) else None, report_dir=report_dir)
        for k, v in res1.items():
            if k != "readme":
                exported[f"mode1_{k}"] = v

    m1_ah_ou = _load_json_safe(DEFAULT_MODE1_AH_OU_JSON)
    if isinstance(m1_ah_ou, dict):
        res1_ao = export_mode1_ah_ou_report(m1_ah_ou, report_dir=report_dir)
        for k, v in res1_ao.items():
            if k != "readme":
                exported[f"mode1_ah_ou_{k}"] = v

    m2 = _load_json_safe(DEFAULT_MODE2_JSON)
    if isinstance(m2, dict):
        res2 = export_mode2_report(m2, report_dir=report_dir)
        for k, v in res2.items():
            if k != "readme":
                exported[f"mode2_{k}"] = v

    m3 = _load_json_safe(DEFAULT_MODE3_JSON)
    evo = _load_json_safe(DEFAULT_EVO_JSON)
    if isinstance(m3, dict):
        res3 = export_mode3_report(m3, evolution_log=evo if isinstance(evo, list) else None, report_dir=report_dir)
        for k, v in res3.items():
            if k != "readme":
                exported[f"mode3_{k}"] = v

    m3_ah_ou = _load_json_safe(DEFAULT_MODE3_AH_OU_JSON)
    if isinstance(m3_ah_ou, dict):
        res3_ao = export_mode3_ah_ou_report(m3_ah_ou, report_dir=report_dir)
        for k, v in res3_ao.items():
            if k != "readme":
                exported[f"mode3_ah_ou_{k}"] = v

    return exported


if __name__ == "__main__":
    paths = export_all_from_disk()
    for name, path in paths.items():
        size_kb = path.stat().st_size / 1024.0
        print(f"Exported {name}: {path} ({size_kb:.2f} KB)")
