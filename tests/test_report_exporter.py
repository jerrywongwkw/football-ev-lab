"""Unit tests for src/common/report_exporter.py."""

from __future__ import annotations

import csv
from pathlib import Path

from src.common.report_exporter import (
    MODE1_CSV_HEADERS,
    MODE1_LIVE_CSV_HEADERS,
    MODE3_CSV_HEADERS,
    export_mode1_report,
    export_mode3_report,
)


def _read_csv_with_bom(path: Path) -> list[list[str]]:
    raw = path.read_bytes()
    assert raw.startswith(b"\xef\xbb\xbf"), f"{path} missing UTF-8 BOM"
    with path.open("r", encoding="utf-8-sig", newline="") as f:
        return list(csv.reader(f))


def test_export_mode1_report_outputs_md_and_utf8_bom_csvs(tmp_path: Path) -> None:
    backtest_sample = {
        "updated_at": "2026-12-17T15:20:07+00:00",
        "total_matches": 1000,
        "leagues": ["E0", "D1"],
        "seasons_used": {"E0": ["2425", "2526"], "D1": ["2425", "2526"]},
        "power_vs_multiplicative_ev_tiers": {
            "power_b365": {
                "ev_0": {"bets": 50, "avg_odds": 3.5, "win_rate_pct": 30.0, "roi_pct": 4.2},
                "ev_2": {"bets": 20, "avg_odds": 4.2, "win_rate_pct": 25.0, "roi_pct": 8.1},
                "ev_3": {"bets": 10, "avg_odds": 5.0, "win_rate_pct": 20.0, "roi_pct": 12.0},
                "ev_5": {"bets": 4, "avg_odds": 6.5, "win_rate_pct": 25.0, "roi_pct": 15.0},
            },
            "multiplicative_b365": {
                "ev_0": {"bets": 80, "avg_odds": 5.1, "win_rate_pct": 22.0, "roi_pct": 1.0},
                "ev_2": {"bets": 40, "avg_odds": 6.8, "win_rate_pct": 15.0, "roi_pct": -1.5},
                "ev_3": {"bets": 25, "avg_odds": 7.5, "win_rate_pct": 12.0, "roi_pct": -3.0},
                "ev_5": {"bets": 12, "avg_odds": 9.0, "win_rate_pct": 8.0, "roi_pct": -10.0},
            },
            "power_max_b365_avg": {
                "ev_0": {"bets": 52, "avg_odds": 3.4, "win_rate_pct": 31.0, "roi_pct": 4.5},
                "ev_2": {"bets": 21, "avg_odds": 4.1, "win_rate_pct": 26.0, "roi_pct": 8.5},
                "ev_3": {"bets": 11, "avg_odds": 4.9, "win_rate_pct": 21.0, "roi_pct": 12.5},
                "ev_5": {"bets": 4, "avg_odds": 6.5, "win_rate_pct": 25.0, "roi_pct": 15.0},
            },
        },
        "longshot_gt5_ev2": {
            "power": {"bets": 8, "avg_odds": 7.5, "win_rate_pct": 15.0, "roi_pct": 10.0},
            "multiplicative": {"bets": 30, "avg_odds": 8.8, "win_rate_pct": 10.0, "roi_pct": -4.0},
            "false_positive_reduction_bets": 22,
        },
        "by_league_ev2_power_b365": {
            "E0": {"bets": 12, "avg_odds": 4.0, "win_rate_pct": 25.0, "roi_pct": 11.0},
            "D1": {"bets": 8, "avg_odds": 4.5, "win_rate_pct": 25.0, "roi_pct": 3.5},
        },
        "by_odds_bucket_ev2_power_b365": {
            "<2.0": {"bets": 1, "avg_odds": 1.5, "win_rate_pct": 100.0, "roi_pct": 50.0},
            "2.0-3.5": {"bets": 7, "avg_odds": 2.9, "win_rate_pct": 42.8, "roi_pct": 15.0},
            "3.5-6.0": {"bets": 8, "avg_odds": 4.5, "win_rate_pct": 25.0, "roi_pct": 6.0},
            ">6.0": {"bets": 4, "avg_odds": 8.1, "win_rate_pct": 0.0, "roi_pct": -100.0},
        },
    }
    live_sample = {
        "updated_at": "2026-12-17T15:30:00+00:00",
        "matches": [
            {
                "league": "Unknown Cup",
                "home_team": "Team X",
                "away_team": "Team Y",
                "kickoff_utc": "2026-12-18T12:00:00+00:00",
                "hkjc_had": {"H": 1.8, "D": 3.4, "A": 3.8},
            },
            {
                "league": "EPL",
                "home_team": "Arsenal",
                "away_team": "Chelsea",
                "kickoff_utc": "2026-12-19T15:00:00+00:00",
                "hkjc_1x2": {"H": 2.1, "D": 3.4, "A": 3.3},
                "fair_1x2": {"H": 2.0, "D": 3.6, "A": 3.6},
                "ev_1x2": {"H": 5.0, "D": -5.56, "A": -8.33},
                "hkjc_margin_pct": 7.34,
                "best_side": "H",
                "best_ev_pct": 5.0,
                "ref_sources": ["odds_api", "espn"],
            },
        ],
    }

    paths = export_mode1_report(backtest_sample, live_dashboard=live_sample, report_dir=tmp_path)
    assert paths["readme"].exists()
    assert paths["md"].exists()
    assert paths["csv"].exists()
    assert paths["live_csv"].exists()

    md_text = paths["md"].read_text(encoding="utf-8")
    assert "Mode 1 跨聯賽軟硬盤代理回測報告" in md_text
    assert "Arsenal vs Chelsea" in md_text
    assert "減少冷門誤報：**22 注**" in md_text

    bt_rows = _read_csv_with_bom(paths["csv"])
    assert bt_rows[0] == MODE1_CSV_HEADERS
    assert len(bt_rows) > 10

    live_rows = _read_csv_with_bom(paths["live_csv"])
    assert live_rows[0] == MODE1_LIVE_CSV_HEADERS
    assert len(live_rows) == 3
    # Matched row with best_ev_pct=5.0 must appear before unmatched row
    assert live_rows[1][2] == "Arsenal"
    assert live_rows[1][15] == "5.00"
    assert live_rows[1][16] == "odds_api, espn"
    assert live_rows[2][2] == "Team X"


def test_export_mode3_report_outputs_md_and_utf8_bom_csv(tmp_path: Path) -> None:
    baseline_sample = {
        "updated_at": "2026-12-17T15:24:57+00:00",
        "league": "EPL",
        "champion_version": "v3-nested",
        "benchmark_status": "BELOW_MARKET_CALIBRATING",
        "tree_backend": "lightgbm",
        "history_matches": 1670,
        "seasons": ["2223", "2324", "2425", "2526", "2627"],
        "oos_matches": 1290,
        "oos_start_date": "2023-08-11",
        "oos_end_date": "2026-12-14",
        "nested_cv": {
            "inner_matches": 1370,
            "inner_max_date": "2026-01-26",
            "outer_start_date": "2026-01-31",
            "outer_matches": 300,
        },
        "outer_holdout_metrics": {
            "champion_outer": {"log_loss": 1.035, "brier_score": 0.6221, "sim_bets": 0, "sim_roi_pct": 0.0},
            "challenger_outer": {"log_loss": 1.0341, "brier_score": 0.6217, "sim_bets": 0, "sim_roi_pct": 0.0},
            "market_outer": {"log_loss": 1.0346, "brier_score": 0.6221, "sim_bets": 64, "sim_roi_pct": 20.58},
        },
        "subsets": {
            "pinnacle_subset": {
                "matches": 1140,
                "metrics": {
                    "model_c_market_anchored": {"log_loss": 0.9646, "brier_score": 0.5739, "sim_bets": 61, "sim_roi_pct": 17.61},
                    "market_baseline": {"log_loss": 0.9599, "brier_score": 0.5702, "sim_bets": 423, "sim_roi_pct": 1.9},
                },
                "stratified_ev": {
                    "ev_0": {
                        "threshold_pct": 0,
                        "unfiltered": {"bets": 251, "roi_pct": 11.31, "avg_clv_pct": -2.29},
                        "filtered": {"bets": 144, "roi_pct": 20.76, "avg_clv_pct": -1.74, "anomaly_skipped": 2},
                    },
                    "ev_3": {
                        "threshold_pct": 3,
                        "unfiltered": {"bets": 49, "roi_pct": 16.29, "avg_clv_pct": -3.61},
                        "filtered": {"bets": 44, "roi_pct": 29.5, "avg_clv_pct": -2.76, "anomaly_skipped": 2},
                    },
                },
            },
            "avg_fallback_subset": {
                "matches": 150,
                "metrics": {
                    "model_c_market_anchored": {"log_loss": 1.0415, "brier_score": 0.6264, "sim_bets": 0, "sim_roi_pct": 0.0},
                    "market_baseline": {"log_loss": 1.0442, "brier_score": 0.6281, "sim_bets": 29, "sim_roi_pct": 19.41},
                },
            },
        },
    }
    evo_sample = [
        {
            "timestamp": "2026-12-17T15:24:57+00:00",
            "decision": "PROMOTED",
            "champion_version": "v3-nested",
            "champion_log_loss": 1.035,
            "champion_brier": 0.6221,
            "challenger_log_loss": 1.0341,
            "challenger_brier": 0.6217,
            "benchmark_status": "BELOW_MARKET_CALIBRATING",
            "trials_completed": 25,
        }
    ]

    paths = export_mode3_report(baseline_sample, evolution_log=evo_sample, report_dir=tmp_path)
    assert paths["readme"].exists()
    assert paths["md"].exists()
    assert paths["csv"].exists()

    md_text = paths["md"].read_text(encoding="utf-8")
    assert "Mode 3 AI Walk-Forward 與 Nested CV 回測報告" in md_text
    assert "v3-nested" in md_text
    assert "PROMOTED" in md_text

    rows = _read_csv_with_bom(paths["csv"])
    assert rows[0] == MODE3_CSV_HEADERS
    names = {(r[0], r[1], r[2]) for r in rows[1:]}
    assert ("outer_holdout", "outer_300", "challenger_outer") in names
    assert ("model_metrics", "pinnacle_subset", "model_c_market_anchored") in names
    assert ("stratified_ev_filtered", "pinnacle_subset", "ev_3") in names
