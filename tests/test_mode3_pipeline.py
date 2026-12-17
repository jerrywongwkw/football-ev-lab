"""Unit tests for Mode 3 Walk-Forward pipeline, Temperature Scaling, and settlement."""

import json

import numpy as np
import pytest

from src.common.confluence import compute_confluence
from src.mode3_ai.features_and_models import (
    FEATURE_COLS,
    PRIOR_GOALS,
    MarketAnchoredModel,
    TemperatureScaler,
    build_pre_match_features,
    evaluate_same_timestamp_ev,
    generate_walk_forward_splits,
    multiclass_log_loss,
    run_walk_forward_backtest,
)
from src.mode3_ai.history_loader import get_mock_history_df
from src.mode3_ai.self_optimize import evaluate_champion_vs_challenger, split_nested_holdout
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
        "model_c_market_anchored",
        "market_baseline",
    ):
        assert 0.0 < res["metrics"][key]["log_loss"] < 2.0
        assert 0.0 < res["metrics"][key]["brier_score"] < 1.5
    assert "stratified_ev" in res
    assert set(res["stratified_ev"].keys()) == {"ev_0", "ev_3", "ev_5", "ev_8"}


def test_feature_cols_exclude_closing_odds_and_market_anchored_valid():
    forbidden = {"close_h", "close_d", "close_a", "PSCH", "PSCD", "PSCA", "close_pH"}
    assert forbidden.isdisjoint(set(FEATURE_COLS))

    rng = np.random.default_rng(11)
    p_ref = rng.dirichlet([3, 2, 2], size=60)
    p_a = rng.dirichlet([3, 2, 2], size=60)
    p_b = rng.dirichlet([3, 2, 2], size=60)
    y = rng.integers(0, 3, size=60)

    mc = MarketAnchoredModel().fit(p_ref, p_a, p_b, y)
    probs = mc.predict_proba(p_ref, p_a, p_b)
    assert np.all(probs > 0.0) and np.all(probs < 1.0)
    assert np.allclose(probs.sum(axis=1), 1.0, atol=1e-9)


def test_gatekeeper_rejects_worse_and_promotes_better():
    champ = {"log_loss": 0.9900, "brier_score": 0.5900}
    worse_ll = {"log_loss": 0.9950, "brier_score": 0.5850}
    worse_bs = {"log_loss": 0.9850, "brier_score": 0.5920}
    better = {"log_loss": 0.9820, "brier_score": 0.5840}

    assert evaluate_champion_vs_challenger(champ, worse_ll) == (False, "REJECTED")
    assert evaluate_champion_vs_challenger(champ, worse_bs) == (False, "REJECTED")
    assert evaluate_champion_vs_challenger(champ, better) == (True, "PROMOTED")


def test_nested_cv_strict_date_isolation():
    df = get_mock_history_df(n_matches=240)
    inner_df, outer_cutoff = split_nested_holdout(df, holdout_matches=60)
    outer_df = df[df["date"].astype(str) >= outer_cutoff]

    assert not inner_df.empty and not outer_df.empty
    assert str(inner_df["date"].max()) < str(outer_df["date"].min())
    assert set(inner_df["date"]).isdisjoint(set(outer_df["date"]))


def test_same_timestamp_ev_ignores_closing_odds_drift():
    probs = np.array([[0.55, 0.25, 0.20], [0.40, 0.30, 0.30]])
    y = np.array([0, 1])
    open_odds = np.array([[2.00, 3.80, 4.50], [2.40, 3.30, 3.10]])
    open_p = np.array([[0.48, 0.25, 0.27], [0.40, 0.29, 0.31]])

    close_p_a = np.array([[0.50, 0.25, 0.25], [0.40, 0.30, 0.30]])
    close_p_b = np.array([[0.30, 0.35, 0.35], [0.25, 0.35, 0.40]])

    res_a = evaluate_same_timestamp_ev(probs, y, open_odds, open_p, close_p_a)
    res_b = evaluate_same_timestamp_ev(probs, y, open_odds, open_p, close_p_b)

    # Bet selection and ROI depend strictly on open_odds, never close_p
    assert res_a["ev_0"]["unfiltered"]["bets"] == res_b["ev_0"]["unfiltered"]["bets"]
    assert res_a["ev_0"]["unfiltered"]["roi_pct"] == res_b["ev_0"]["unfiltered"]["roi_pct"]
    assert res_a["ev_0"]["unfiltered"]["avg_clv_pct"] != res_b["ev_0"]["unfiltered"]["avg_clv_pct"]


def test_longshot_shrinkage_and_noise_filter():
    # 4% longshot prior with noisy base models claiming 20%
    p_ref = np.array([[0.70, 0.26, 0.04]])
    p_a = np.array([[0.50, 0.30, 0.20]])
    p_b = np.array([[0.50, 0.30, 0.20]])

    mc = MarketAnchoredModel(alpha_a=0.10, alpha_b=0.10, max_logit_shift=0.25)
    p_out = mc.predict_proba(p_ref, p_a, p_b)
    # Bounded shift keeps 4% longshot strictly below 5.5% (cannot jump to 8-15%)
    assert p_out[0, 2] < 0.055

    # Verify noise filter rejects high-odds >5.0 and huge artificial EV >15%
    open_odds = np.array([[1.40, 4.20, 24.00]])
    res = evaluate_same_timestamp_ev(
        np.array([[0.65, 0.25, 0.10]]),
        np.array([0]),
        open_odds,
        p_ref,
        p_ref,
        thresholds=(0.0,),
    )
    assert res["ev_0"]["unfiltered"]["bets"] == 1
    assert res["ev_0"]["filtered"]["bets"] == 0
    assert res["ev_0"]["filtered"]["anomaly_skipped"] == 1


def test_confluence_levels_and_direction_isolation():
    dashboard = {
        "value_bets": [
            {
                "match_id": "M1",
                "home_team": "Arsenal",
                "away_team": "Chelsea",
                "kickoff_utc": "2026-12-19T15:00:00+00:00",
                "market": "HAD",
                "selection": "H",
                "hkjc_odds": 1.95,
                "ev_pct": 4.2,
                "kelly_stake_pct": 1.1,
            },
            {
                "match_id": "M2",
                "home_team": "Liverpool",
                "away_team": "Man City",
                "kickoff_utc": "2026-12-19T17:30:00+00:00",
                "market": "HAD",
                "selection": "H",
                "hkjc_odds": 2.30,
                "ev_pct": 3.5,
                "kelly_stake_pct": 0.8,
            },
        ],
        "mode2": {
            "epl": {
                "predictions": [
                    {
                        "match_id": "E1",
                        "home_team": "Arsenal",
                        "away_team": "Chelsea",
                        "kickoff_utc": "2026-12-19T15:00:00+00:00",
                        "value_bets": [
                            {
                                "market": "HAD",
                                "selection": "H",
                                "hkjc_odds": 1.95,
                                "ev_pct": 3.8,
                                "kelly_stake_pct": 0.9,
                            }
                        ],
                    },
                    {
                        "match_id": "E2",
                        "home_team": "Liverpool",
                        "away_team": "Manchester City",
                        "kickoff_utc": "2026-12-19T17:30:00+00:00",
                        "value_bets": [
                            {
                                "market": "HAD",
                                "selection": "A",  # Opposite direction! Must NOT merge with M2 H
                                "hkjc_odds": 3.10,
                                "ev_pct": 4.0,
                                "kelly_stake_pct": 0.7,
                            }
                        ],
                    },
                ]
            }
        },
        "mode3": {
            "benchmark_status": "BELOW_MARKET_CALIBRATING",
            "predictions": [
                {
                    "match_id": "M1",
                    "home_team": "Arsenal",
                    "away_team": "Chelsea",
                    "kickoff_utc": "2026-12-19T15:00:00+00:00",
                    "best_selection": "H",
                    "best_ev_pct": 3.1,
                    "kelly_stake_pct": 0.7,
                }
            ],
        },
    }
    conf = compute_confluence(dashboard)
    assert len(conf) == 1
    assert conf[0]["level"] == "3/3"
    assert conf[0]["supporting_modes"] == ["mode1", "mode2", "mode3"]
    assert conf[0]["mode3_calibrating"] is True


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
                "refresh_meta": {"hkjc_updated_at": "2026-12-17T14:00:00+00:00"},
                "clv_summary": {"total_signals": 2},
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
    assert saved["refresh_meta"]["hkjc_updated_at"] == "2026-12-17T14:00:00+00:00"
    assert saved["clv_summary"]["total_signals"] == 2
    assert saved["mode2"]["epl"]["enabled"] is True
    assert saved["mode3"]["settlement"]["settled_bets"] == 2
    assert isinstance(saved["confluence"], list)
    assert dash_path.stat().st_size < 150 * 1024
