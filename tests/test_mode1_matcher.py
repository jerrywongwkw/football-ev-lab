"""Unit tests for team matching and CLV signal tracking."""

from datetime import datetime, timedelta, timezone

import pytest

from src.mode1_odds.clv_tracker import load_signals_log, update_signals_and_clv
from src.mode1_odds.team_matcher import (
    kickoff_within_tolerance,
    match_api_event,
    teams_match,
)


def test_team_aliases_and_fuzzy_match():
    assert teams_match("Man City", "Manchester City")
    assert teams_match("Wolves", "Wolverhampton Wanderers")
    assert teams_match("Paris SG", "Paris Saint-Germain")
    assert teams_match("Bayern Munchen", "Bayern Munich")
    assert not teams_match("Arsenal", "Chelsea")


def test_kickoff_tolerance_and_event_matching():
    base = datetime(2026, 12, 18, 20, 0, tzinfo=timezone.utc)
    hkjc = {
        "home_team": "Man City",
        "away_team": "Wolves",
        "kickoff_utc": base.isoformat(),
    }
    events = [
        {
            "home_team": "Manchester City",
            "away_team": "Wolverhampton Wanderers",
            "commence_time": (base + timedelta(minutes=15)).isoformat(),
        },
        {
            "home_team": "Manchester City",
            "away_team": "Wolverhampton Wanderers",
            "commence_time": (base + timedelta(hours=3)).isoformat(),
        },
    ]

    matched = match_api_event(hkjc, events, tolerance_minutes=30.0)
    assert matched is not None
    assert matched["commence_time"] == events[0]["commence_time"]
    assert not kickoff_within_tolerance(
        base.isoformat(), (base + timedelta(minutes=45)).isoformat(), 30.0
    )


def test_clv_tracker_logs_and_settles_within_35m(tmp_path):
    log_file = tmp_path / "signals_log.json"
    now = datetime(2026, 12, 18, 19, 30, tzinfo=timezone.utc)
    kickoff_soon = (now + timedelta(minutes=25)).isoformat()
    kickoff_later = (now + timedelta(hours=2)).isoformat()

    value_bets = [
        {
            "match_id": "M1",
            "league": "EPL",
            "home_team": "Arsenal",
            "away_team": "Chelsea",
            "kickoff_utc": kickoff_soon,
            "market": "HAD",
            "selection": "H",
            "hkjc_odds": 1.95,
            "ev_pct": 4.5,
            "kelly_stake_pct": 1.2,
        },
        {
            "match_id": "M2",
            "league": "La Liga",
            "home_team": "Real Madrid",
            "away_team": "Atletico Madrid",
            "kickoff_utc": kickoff_later,
            "market": "HILO",
            "selection": "O",
            "hkjc_odds": 1.95,
            "ev_pct": 2.8,
            "kelly_stake_pct": 0.7,
        },
    ]
    sharp_map = {
        "M1": {"had": {"H": 1.78, "D": 3.80, "A": 4.50}},
        "M2": {"hilo": {"line": 2.5, "O": 1.85, "U": 2.02}},
    }

    summary = update_signals_and_clv(
        value_bets, sharp_map, now_utc=now, log_path=log_file
    )
    records = load_signals_log(log_file)

    assert summary["total_signals"] == 2
    assert summary["settled_signals"] == 1
    assert summary["positive_clv_rate_pct"] == 100.0
    assert summary["avg_clv_pct"] > 0.0

    m1 = next(r for r in records if r["match_id"] == "M1")
    m2 = next(r for r in records if r["match_id"] == "M2")
    assert m1["clv_pct"] is not None and m1["close_devig_odds"] is not None
    assert m2["clv_pct"] is None

    # Re-running with same signal should not duplicate records
    summary2 = update_signals_and_clv(
        value_bets, sharp_map, now_utc=now, log_path=log_file
    )
    assert summary2["total_signals"] == 2
