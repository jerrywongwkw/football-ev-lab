"""Unit tests for Mode 3 Walk-Forward pipeline, Temperature Scaling, and settlement."""

import json

import numpy as np
import pytest

from src.mode3_ai.features_and_models import (
    PRIOR_GOALS,
    TemperatureScaler,
    build_pre_match_features,
    generate_walk_forward_splits,
    multiclass_log_loss,
    run_walk_forward_backtest,
)
from src.mode3_ai.history_loader import get_mock_history_df
from src.mode3_ai.settlement import merge_mode3_into_dashboard, settle_signals


def test_no_data_leakage_in_features_and_walk_forward_splits():
    df = get_mock_history_df(n_matches=220)
    X, y, meta = build_pre_match_features(df)

    # First match for both teams must strictly use prior goals (never future goals)
    assert X.iloc[0]["h_gf_5"] == PRIOR_GOALS
    assert X.iloc[0]["a_gf_5"] == PRIOR_GOALS

    splits = generate_walk_forward_splits(
        meta["date"], min_train_matches=100, step_size=50
    )
    assert len(splits) >= 2
    for train_idx, test_idx in splits:
        max_train_date = meta.loc[train_idx, "date"].max()
        min_test_date = meta.loc[test_idx, "date"].min()
        assert max_train_date < min_test_date


def test_temperature_scaler_bounds_and_calibration():
    rng = np.random.default_rng(7)
    y = rng.integers(0, 3, size=120)
    # Deliberately overconfident probabilities
    raw_probs = np.full((120, 3), 0.05)
    for i, yi in enumerate(y):
        raw_probs[i, yi if rng.random() < 0.55 else (yi + 1) % 3] = 0.90
    raw_probs /= raw_probs.sum(axis=1, keepdims=True)

    scaler = TemperatureScaler().fit(raw_probs, y)
    cal = scaler.transform(raw_probs)

    assert np.all(cal > 0.0) and np.all(cal < 1.0)
    assert np.allclose(cal.sum(axis=1), 1.0, atol=1e-9)
    assert multiclass_log_loss(cal, y) <= multiclass_log_loss(raw_probs, y) + 1e-6


def test_mock_walk_forward_backtest_end_to_end():
    df = get_mock_history_df(n_matches=240)
    res = run_walk_forward_backtest(df, min_train_matches=120, step_size=60)
    assert res["oos_matches"] > 0
    for key in (
        "model_a_dc",
        "model_b_tree",
        "ensemble_raw",
        "ensemble_calibrated",
        "market_baseline",
    ):
        assert 0.0 < res["metrics"][key]["log_loss"] < 2.0
        assert 0.0 < res["metrics"][key]["brier_score"] < 1.5


def test_settlement_and_preserves_mode1_and_mode2(tmp_path):
    log_path = tmp_path / "signals_log.json"
    summary_path = tmp_path / "settlement_summary.json"
    dash_path = tmp_path / "dashboard_live.json"

    signals = [
        {
            "match_id": "M1",
            "league": "EPL",
            "home_team": "Arsenal",
            "away_team": "Chelsea",
            "kickoff_utc": "2026-12-17T15:00:00+00:00",
            "market": "HAD",
            "selection": "H",
            "hkjc_odds": 2.10,
            "ev_pct": 5.0,
            "clv_pct": 3.2,
        },
        {
            "match_id": "M2",
            "league": "EPL",
            "home_team": "Liverpool",
            "away_team": "Man City",
            "kickoff_utc": "2026-12-17T17:30:00+00:00",
            "market": "HAD",
            "selection": "A",
            "hkjc_odds": 3.00,
            "ev_pct": 4.0,
            "clv_pct": -1.0,
        },
    ]
    log_path.write_text(json.dumps(signals), encoding="utf-8")

    results = [
        {
            "date": "2026-12-17",
            "home_team": "Arsenal",
            "away_team": "Chelsea",
            "fthg": 2,
            "ftag": 0,
            "ftr": "H",
        },
        {
            "date": "2026-12-17",
            "home_team": "Liverpool",
            "away_team": "Man City",
            "fthg": 1,
            "ftag": 1,
            "ftr": "D",
        },
    ]

    summary = settle_signals(results, log_path=log_path, summary_path=summary_path)
    assert summary["settled_bets"] == 2
    assert summary["wins"] == 1
    assert summary["win_rate_pct"] == 50.0
    # (+1.10 - 1.00) / 2 = +0.05 -> +5.0% ROI
    assert pytest.approx(summary["roi_pct"], abs=1e-2) == 5.0
    assert summary["brier_score"] is not None

    # Verify Mode 1 and Mode 2 are preserved when merging mode3
    dash_path.write_text(
        json.dumps(
            {
                "updated_at": "2026-12-17T14:00:00+00:00",
                "mode": "LIVE",
                "summary": {"total_matches": 10},
                "matches": [],
                "mode2": {"epl": {"enabled": True, "predictions": []}},
            }
        ),
        encoding="utf-8",
    )
    merge_mode3_into_dashboard(
        settlement_summary=summary,
        baseline_data={"tree_backend": "lightgbm", "oos_matches": 500, "metrics": {}},
        dashboard_path=dash_path,
        summary_path=summary_path,
    )
    saved = json.loads(dash_path.read_text(encoding="utf-8"))
    assert saved["summary"]["total_matches"] == 10
    assert saved["mode2"]["epl"]["enabled"] is True
    assert saved["mode3"]["settlement"]["settled_bets"] == 2
