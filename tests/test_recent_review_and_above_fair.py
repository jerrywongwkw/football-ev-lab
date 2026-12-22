"""Tests for Mode 1 above-fair study, Mode 2/3 recent review, and Mode 3 zero-lookahead baseline."""

from __future__ import annotations

import csv
from pathlib import Path

from src.common.match_db import LEDGER_FILES, upsert_match_results
from src.common.recent_review import (
    MODE2_REVIEW_CSV_HEADERS,
    MODE3_REVIEW_CSV_HEADERS,
    build_and_export_mode2_review,
    build_and_export_mode3_review,
)
from src.mode1_odds.above_fair_study import (
    STUDY_CSV_HEADERS,
    build_study_payload,
    deduplicate_above_fair_opportunities,
    evaluate_opportunities_against_results,
    export_above_fair_report,
)
from src.mode3_ai.features_and_models import run_walk_forward_backtest
from src.mode3_ai.history_loader import get_mock_history_df


def test_above_fair_dedup_first_last_peak_and_settlement(tmp_path: Path):
    obs = [
        # Quarter-ball AH -0.25 Home: first 2.05 (EV 1.0%), peak 2.15 (EV 6.0%), last 2.10 (EV 3.5%)
        {
            "timestamp": "2026-12-19T08:00:00+00:00",
            "kickoff_utc": "2026-12-19T15:00:00+00:00",
            "match_date": "2026-12-19",
            "league": "EPL",
            "home_team": "Arsenal",
            "away_team": "Chelsea",
            "market": "AH",
            "selection": "H",
            "line": "-0.25",
            "hkjc_odds": 2.05,
            "fair_odds": 2.03,
            "ev_pct": 0.99,
            "ref_sources": ["pinnacle"],
        },
        {
            "timestamp": "2026-12-19T11:00:00+00:00",
            "kickoff_utc": "2026-12-19T15:00:00+00:00",
            "match_date": "2026-12-19",
            "league": "EPL",
            "home_team": "Arsenal",
            "away_team": "Chelsea",
            "market": "AH",
            "selection": "H",
            "line": "-0.25",
            "hkjc_odds": 2.15,
            "fair_odds": 2.028,
            "ev_pct": 6.02,
            "ref_sources": ["pinnacle"],
        },
        {
            "timestamp": "2026-12-19T14:30:00+00:00",
            "kickoff_utc": "2026-12-19T15:00:00+00:00",
            "match_date": "2026-12-19",
            "league": "EPL",
            "home_team": "Arsenal",
            "away_team": "Chelsea",
            "market": "AH",
            "selection": "H",
            "line": "-0.25",
            "hkjc_odds": 2.10,
            "fair_odds": 2.029,
            "ev_pct": 3.50,
            "ref_sources": ["pinnacle"],
        },
        # OU25 Under: 1 observation, 2.20 vs 2.10
        {
            "timestamp": "2026-12-19T12:00:00+00:00",
            "kickoff_utc": "2026-12-19T15:00:00+00:00",
            "match_date": "2026-12-19",
            "league": "EPL",
            "home_team": "Arsenal",
            "away_team": "Chelsea",
            "market": "OU25",
            "selection": "U",
            "line": "2.5",
            "hkjc_odds": 2.20,
            "fair_odds": 2.10,
            "ev_pct": 4.76,
            "ref_sources": ["espn"],
        },
    ]

    opps = deduplicate_above_fair_opportunities(obs)
    assert len(opps) == 2

    # 1-1 draw -> AH -0.25 Home is HALF_LOSS (-0.5), OU25 Under is WIN (+1.2)
    results = [
        {
            "match_date": "2026-12-19",
            "home_team": "Arsenal",
            "away_team": "Chelsea",
            "home_goals": "1",
            "away_goals": "1",
        }
    ]
    enriched = evaluate_opportunities_against_results(opps, results)
    cov = {
        "start_date": "2026-12-17",
        "end_date": "2026-12-22",
        "expected_days": 6,
        "available_days": 6,
        "missing_dates": [],
        "entries_by_day": {},
    }
    study = build_study_payload(
        enriched, total_triggers=len(obs), scanned_commits=3, snapshot_coverage=cov
    )

    assert study["unique_opportunities"] == 2
    first_overall = study["methods"]["first_seen"]["overall"]
    last_overall = study["methods"]["last_seen"]["overall"]
    assert first_overall["counts"]["HALF_LOSS"] == 1
    assert first_overall["counts"]["WIN"] == 1
    assert first_overall["total_pnl_unit"] == 0.7  # -0.5 + 1.2
    assert last_overall["avg_ev_pct"] > first_overall["avg_ev_pct"]

    paths = export_above_fair_report(study, report_dir=tmp_path)
    assert paths["md"].exists()
    assert paths["csv"].read_bytes().startswith(b"\xef\xbb\xbf")
    with paths["csv"].open("r", encoding="utf-8-sig", newline="") as f:
        assert next(csv.reader(f)) == STUDY_CSV_HEADERS


def test_mode2_and_mode3_recent_review_export_and_ledgers(tmp_path: Path):
    db_dir = tmp_path / "db"
    rep_dir = tmp_path / "report"

    res_rows = [
        {
            "match_key": "2026-12-19|liverpool|tottenham",
            "season": "2627",
            "match_date": "2026-12-19",
            "league": "EPL",
            "home_team": "Liverpool",
            "away_team": "Tottenham",
            "home_goals": 2,
            "away_goals": 1,
            "total_goals": 3,
            "result_1x2": "H",
            "ou25_result": "OVER",
            "btts": "Y",
            "ah_line": -0.75,
            "ah_outcome": "HOME_HALF_WIN",
            "ref_h": 1.65,
            "ref_d": 4.10,
            "ref_a": 4.90,
            "ref_o25": 1.72,
            "ref_u25": 2.15,
            "ref_ahh": 1.92,
            "ref_aha": 1.96,
            "result_source": "test",
        }
    ]
    upsert_match_results(res_rows, db_dir=db_dir)
    str_results = [{k: str(v) for k, v in r.items()} for r in res_rows]

    m2_preds = [
        {
            "match_date": "2026-12-19",
            "recorded_at": "2026-12-19T10:00:00+00:00",
            "home_team": "Liverpool",
            "away_team": "Tottenham Hotspur",
            "expected_goals": {"home": 1.6, "away": 1.1},
            "probs_1x2": {"H": 0.48, "D": 0.27, "A": 0.25},
            "prob_over25": 0.55,
            "value_bets": [
                {
                    "market": "HAD",
                    "selection": "A",
                    "hkjc_odds": 4.5,
                    "model_prob_pct": 25.0,
                    "ev_pct": 12.5,
                    "kelly_stake_pct": 0.9,
                }
            ],
        }
    ]
    m2_out = build_and_export_mode2_review(
        m2_preds, str_results, db_dir=db_dir, report_dir=rep_dir
    )
    assert m2_out["summary"]["all_1x2"]["wins_or_half"] == 1
    assert m2_out["summary"]["pos_ev_hkjc"]["total"] == 1
    assert m2_out["csv"].read_bytes().startswith(b"\xef\xbb\xbf")
    with m2_out["csv"].open("r", encoding="utf-8-sig", newline="") as f:
        assert next(csv.reader(f)) == MODE2_REVIEW_CSV_HEADERS
    assert (db_dir / LEDGER_FILES[2]).exists()

    m3_preds = [
        {
            "match_date": "2026-12-19",
            "recorded_at": "2026-12-19T10:00:00+00:00",
            "home_team": "Liverpool",
            "away_team": "Tottenham Hotspur",
            "probs_1x2": {"H": 0.55, "D": 0.25, "A": 0.20},
            "best_selection": None,
            "best_ev_pct": 0.0,
            "kelly_stake_pct": 0.0,
        }
    ]
    m3_out = build_and_export_mode3_review(
        m3_preds, str_results, db_dir=db_dir, report_dir=rep_dir
    )
    assert m3_out["summary"]["top_dir_hits"] == 1
    assert m3_out["summary"]["model_log_loss"] is not None
    assert m3_out["csv"].read_bytes().startswith(b"\xef\xbb\xbf")
    with m3_out["csv"].open("r", encoding="utf-8-sig", newline="") as f:
        assert next(csv.reader(f)) == MODE3_REVIEW_CSV_HEADERS
    assert (db_dir / LEDGER_FILES[3]).exists()


def test_mode3_market_baseline_no_lookahead_and_reg_params():
    df = get_mock_history_df(240)
    res = run_walk_forward_backtest(
        df,
        min_train_matches=100,
        step_size=50,
        l2_reg=0.02,
        max_logit_shift=0.35,
    )
    mkt = res["subsets"]["overall"]["metrics"]["market_baseline"]
    # Market baseline must NEVER use closing probs to bet against opening odds
    assert mkt["sim_bets"] == 0
    assert mkt["sim_roi_pct"] == 0.0
    assert mkt["log_loss"] is not None and mkt["log_loss"] > 0
