"""Unit tests for leagues_config, FPL/xGStat fusion, and Mode 2 Dixon-Coles predictor."""

import json

import pytest

from src.common.leagues_config import LEAGUES, get_enabled_leagues
from src.mode2_players.fpl_fetcher import get_mock_fpl_players, parse_fpl_bootstrap
from src.mode2_players.match_predictor import (
    dixon_coles_matrix,
    matrix_to_markets,
    ratings_to_lambdas,
)
from src.mode2_players.rating_engine import (
    POSITION_WEIGHTS,
    _weighted_sum,
    compute_team_ratings,
    fuse_fpl_and_xgstat,
    is_player_available,
    score_players,
)
from src.mode2_players.run_mode2 import run_mode2
from src.mode2_players.xgstat_fetcher import get_mock_xgstat_players


def test_leagues_config_only_epl_enabled_and_sources():
    assert get_enabled_leagues() == ["EPL"]
    assert LEAGUES["EPL"]["player_sources"] == ["fpl", "xgstat"]
    assert LEAGUES["BUNDESLIGA"]["enabled"] is False
    assert LEAGUES["LA_LIGA"]["enabled"] is False


def test_position_weights_sum_and_missing_renormalization():
    for pos, weights in POSITION_WEIGHTS.items():
        assert pytest.approx(sum(weights.values()), abs=1e-9) == 1.0, pos

    # Missing save_rate & pen_saved90 should renormalize remaining weights to 1.0
    z_metrics = {k: 1.0 for k in POSITION_WEIGHTS["GK"]}
    z_metrics["save_rate"] = None
    z_metrics["pen_saved90"] = None
    assert pytest.approx(_weighted_sum(z_metrics, POSITION_WEIGHTS["GK"]), abs=1e-9) == 1.0


def test_fpl_parser_and_availability_filter():
    payload = {
        "teams": [{"id": 1, "name": "Arsenal"}, {"id": 15, "name": "Man City"}],
        "elements": [
            {
                "id": 101,
                "first_name": "Martin",
                "second_name": "Ødegaard",
                "web_name": "Ødegaard",
                "team": 1,
                "element_type": 3,
                "minutes": 900,
                "goals_scored": 2,
                "assists": 4,
                "expected_goals": "2.1",
                "expected_assists": "3.5",
                "expected_goals_conceded": "8.0",
                "goals_conceded": 7,
                "clean_sheets": 4,
                "saves": 0,
                "penalties_saved": 0,
                "penalties_missed": 0,
                "bps": 210,
                "yellow_cards": 1,
                "red_cards": 0,
                "own_goals": 0,
                "defensive_contribution": 40,
                "defensive_contribution_per_90": 4.0,
                "clearances_blocks_interceptions": 18,
                "tackles": 12,
                "recoveries": 25,
                "creativity": "400.0",
                "threat": "200.0",
                "ict_index": "85.0",
                "status": "a",
                "chance_of_playing_next_round": 100,
            },
            {
                "id": 102,
                "first_name": "Injured",
                "second_name": "Star",
                "web_name": "Star",
                "team": 1,
                "element_type": 4,
                "minutes": 800,
                "status": "i",
                "chance_of_playing_next_round": 0,
            },
        ],
    }
    parsed = parse_fpl_bootstrap(payload)
    assert len(parsed) == 2
    assert parsed[0]["position"] == "M"
    assert parsed[0]["defensive_contribution_per_90"] == 4.0
    assert is_player_available(parsed[0]) is True
    assert is_player_available(parsed[1]) is False


def test_cross_source_name_alignment_and_no_double_counting():
    fpl = get_mock_fpl_players()
    xgs = get_mock_xgstat_players("EPL")

    fused, stats = fuse_fpl_and_xgstat(fpl, xgs, xg_weight=0.5)
    assert stats["matched_count"] == 4

    haaland = next(p for p in fused if p["web_name"] == "Haaland")
    assert haaland["fused_sources"] == ["fpl", "xgstat"]
    # FPL xG/90 = 11.5 * 90 / 1380 = 0.75, xG Stat npxG_per90 = 0.63 -> avg = 0.69
    assert pytest.approx(haaland["fused_xg90"], abs=1e-3) == 0.69
    assert haaland["xg_fpl"] == 11.5
    assert haaland["xg_xgstat"] == 9.6

    rated = score_players(fused)
    assert all(0.0 <= p["rating"] < 100.0 for p in rated)
    assert all(0.0 <= p["attack_score"] < 100.0 for p in rated)
    assert all(0.0 <= p["defense_score"] < 100.0 for p in rated)


def test_gk_goals_prevented_and_save_rate_beat_equal_cs():
    gk_strong = {
        "player_name": "GK Strong",
        "team_title": "Team A",
        "position": "GK",
        "minutes": 1350,
        "xGConceded": 20.0,
        "goals_conceded": 12,
        "clean_sheets": 5,
        "saves": 55,
        "bps": 300,
    }
    gk_weak = {
        "player_name": "GK Weak",
        "team_title": "Team B",
        "position": "GK",
        "minutes": 1350,
        "xGConceded": 14.0,
        "goals_conceded": 18,
        "clean_sheets": 5,
        "saves": 22,
        "bps": 210,
    }
    rated = score_players([gk_strong, gk_weak])
    strong = next(p for p in rated if p["player_name"] == "GK Strong")
    weak = next(p for p in rated if p["player_name"] == "GK Weak")
    assert strong["rating"] > weak["rating"]
    assert strong["defense_score"] > weak["defense_score"]


def test_weak_gk_substitution_lowers_defense_and_raises_opponent_lambda():
    base_players = score_players(get_mock_fpl_players())
    arsenal_full = compute_team_ratings(
        base_players,
        "Arsenal",
        starters_names=["David Raya", "William Saliba", "Martin Odegaard", "Bukayo Saka", "Kai Havertz"],
    )
    # Replace David Raya with a weak backup GK
    backup_gk = {
        "player_name": "Backup GK",
        "web_name": "Backup",
        "team_title": "Arsenal",
        "pos_group": "GK",
        "position": "GK",
        "minutes": 180,
        "rating": 35.0,
        "attack_score": 50.0,
        "defense_score": 35.0,
    }
    with_backup = base_players + [backup_gk]
    arsenal_backup = compute_team_ratings(
        with_backup,
        "Arsenal",
        starters_names=["Backup GK", "William Saliba", "Martin Odegaard", "Bukayo Saka", "Kai Havertz"],
    )
    assert arsenal_backup["defense"] < arsenal_full["defense"]

    _, lam_opp_full = ratings_to_lambdas(
        arsenal_full["attack"], arsenal_full["defense"], 70.0, 65.0
    )
    _, lam_opp_backup = ratings_to_lambdas(
        arsenal_backup["attack"], arsenal_backup["defense"], 70.0, 65.0
    )
    assert lam_opp_backup > lam_opp_full


def test_attacking_fullback_boosts_attack_without_inflating_defense():
    df_stay_home = {
        "player_name": "Stay Home DF",
        "team_title": "Club X",
        "position": "D",
        "minutes": 1350,
        "xG": 0.3,
        "xA": 0.2,
        "creativity": 40.0,
        "xGConceded": 14.0,
        "goals_conceded": 14,
        "clean_sheets": 5,
        "defensive_contribution_per_90": 9.0,
        "bps": 260,
    }
    df_attacking = {
        **df_stay_home,
        "player_name": "Attacking FB",
        "team_title": "Club Y",
        "xG": 1.8,
        "xA": 5.5,
        "creativity": 420.0,
    }
    rated = score_players([df_stay_home, df_attacking])
    stay_team = compute_team_ratings(rated, "Club X")
    att_team = compute_team_ratings(rated, "Club Y")

    assert att_team["attack"] > stay_team["attack"]
    assert pytest.approx(att_team["defense"], abs=1e-6) == stay_team["defense"]


def test_dixon_coles_matrix_sums_to_one_and_monotonic_attack():
    lam_h_strong, lam_a_weak = ratings_to_lambdas(80.0, 75.0, 40.0, 35.0)
    lam_h_weak, lam_a_strong = ratings_to_lambdas(40.0, 35.0, 80.0, 75.0)
    assert lam_h_strong > lam_h_weak
    assert lam_a_strong > lam_a_weak

    mat = dixon_coles_matrix(lam_h_strong, lam_a_weak)
    assert pytest.approx(float(mat.sum()), abs=1e-9) == 1.0

    mkts = matrix_to_markets(mat)
    p1x2 = mkts["probs_1x2"]
    assert pytest.approx(p1x2["H"] + p1x2["D"] + p1x2["A"], abs=1e-3) == 1.0
    assert p1x2["H"] > p1x2["A"]


def test_xgstat_failure_falls_back_to_pure_fpl(monkeypatch, tmp_path):
    dash_path = tmp_path / "dashboard_live.json"
    dash_path.write_text(json.dumps({"matches": []}), encoding="utf-8")
    ratings_dir = tmp_path / "history"

    monkeypatch.setattr(
        "src.mode2_players.run_mode2.fetch_fpl_players",
        lambda use_mock=False: (get_mock_fpl_players(), None),
    )
    monkeypatch.setattr(
        "src.mode2_players.run_mode2.fetch_xgstat_players",
        lambda code, use_mock=False: ([], "xG Stat 503"),
    )
    monkeypatch.setattr(
        "src.mode2_players.run_mode2.fetch_espn_fixtures",
        lambda code, use_mock=False: ([], None),
    )

    res = run_mode2(use_mock=False, dashboard_path=dash_path, ratings_dir=ratings_dir)
    assert res["epl"]["data_sources"] == ["fpl"]
    assert res["epl"]["ratings_count"] == len(get_mock_fpl_players())
    assert dash_path.stat().st_size < 150 * 1024


def test_all_sources_failure_preserves_cached_ratings(monkeypatch, tmp_path):
    dash_path = tmp_path / "dashboard_live.json"
    dash_path.write_text(json.dumps({"matches": []}), encoding="utf-8")
    ratings_dir = tmp_path / "history"
    ratings_dir.mkdir(parents=True, exist_ok=True)
    cached_payload = {
        "league": "EPL",
        "match_stats": {"matched_count": 5},
        "players": score_players(get_mock_fpl_players()),
    }
    (ratings_dir / "player_ratings_epl.json").write_text(
        json.dumps(cached_payload), encoding="utf-8"
    )

    monkeypatch.setattr(
        "src.mode2_players.run_mode2.fetch_fpl_players",
        lambda use_mock=False: ([], "FPL timeout"),
    )
    monkeypatch.setattr(
        "src.mode2_players.run_mode2.fetch_xgstat_players",
        lambda code, use_mock=False: ([], "xG Stat timeout"),
    )
    monkeypatch.setattr(
        "src.mode2_players.run_mode2.fetch_espn_fixtures",
        lambda code, use_mock=False: ([], None),
    )

    res = run_mode2(use_mock=False, dashboard_path=dash_path, ratings_dir=ratings_dir)
    assert res["epl"]["data_sources"] == ["cache"]
    assert res["epl"]["ratings_count"] == len(cached_payload["players"])


def test_mode1_run_pipeline_preserves_existing_mode2(monkeypatch, tmp_path):
    from src.mode1_odds.run_pipeline import run_pipeline

    dash_path = tmp_path / "dashboard_live.json"
    existing_mode2 = {
        "updated_at": "2026-12-17T14:00:00+00:00",
        "mode": "LIVE",
        "epl": {"enabled": True, "ratings_count": 683, "predictions": []},
    }
    dash_path.write_text(json.dumps({"mode2": existing_mode2}), encoding="utf-8")

    monkeypatch.setattr("src.mode1_odds.run_pipeline.update_signals_and_clv", lambda *a, **kw: {"total_signals": 0, "settled_signals": 0, "avg_clv_pct": 0.0, "positive_clv_rate_pct": 0.0})
    result = run_pipeline(
        use_mock=True,
        dashboard_path=dash_path,
        snapshots_dir=tmp_path / "snapshots",
    )
    saved = json.loads(dash_path.read_text(encoding="utf-8"))
    assert saved["mode2"] == existing_mode2
    assert result["mode2"] == existing_mode2
