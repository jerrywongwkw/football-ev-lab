"""Unit tests for Mode 1 Asian Handicap (AH) & O/U 2.5 fair odds and strict line matching."""

from __future__ import annotations

import json
import math
from pathlib import Path

from src.mode1_odds.analyzer import analyze_matches
from src.mode1_odds.devig import devig_power_safe
from src.mode1_odds.hkjc_fetcher import _normalize_match, parse_hkjc_ah_line


def test_parse_hkjc_ah_line_formats() -> None:
    assert parse_hkjc_ah_line("-0.5/-1") == -0.75
    assert parse_hkjc_ah_line("[-0.5/-1]") == -0.75
    assert parse_hkjc_ah_line("+0/+0.5") == 0.25
    assert parse_hkjc_ah_line("0.0/+0.5") == 0.25
    assert parse_hkjc_ah_line("+2.0/+2.5") == 2.25
    assert parse_hkjc_ah_line("0") == 0.0
    assert parse_hkjc_ah_line("+1.0") == 1.0
    assert parse_hkjc_ah_line("-1.5") == -1.5
    assert parse_hkjc_ah_line(None) is None


def test_two_way_power_devig_sums_to_one() -> None:
    probs = devig_power_safe([1.92, 1.94])
    assert len(probs) == 2
    assert math.isclose(sum(probs), 1.0, rel_tol=1e-6)
    assert probs[0] > probs[1]


def test_strict_line_matching_rejects_mismatched_ah_and_non25_ou() -> None:
    matches = [
        {
            "match_id": "M_MATCH",
            "league": "EPL",
            "home_team": "Arsenal",
            "away_team": "Chelsea",
            "kickoff_utc": "2026-12-19T15:00:00+00:00",
            "had": {"H": 1.95, "D": 3.5, "A": 3.6},
            "ah": {"line": -0.75, "H": 2.02, "A": 1.85},
            "ou25": {"line": 2.5, "O": 1.95, "U": 1.85},
            "hilo": {"line": 2.5, "O": 1.95, "U": 1.85},
        },
        {
            "match_id": "M_MISMATCH",
            "league": "EPL",
            "home_team": "Liverpool",
            "away_team": "Everton",
            "kickoff_utc": "2026-12-19T17:30:00+00:00",
            "had": {"H": 1.45, "D": 4.2, "A": 6.0},
            "ah": {"line": -0.75, "H": 1.90, "A": 1.95},
            "ou25": {"line": 2.5, "O": 1.80, "U": 2.00},
            "hilo": {"line": 3.5, "O": 2.30, "U": 1.55},
        },
    ]
    sharp_map = {
        "M_MATCH": {
            "source": "pinnacle",
            "ref_sources": ["odds_api"],
            "had": {"H": 1.90, "D": 3.6, "A": 4.1},
            "ah": {"line": -0.75, "H": 1.86, "A": 2.05},  # exact match -> +EV on Home
            "ou25": {"line": 2.5, "O": 1.82, "U": 2.08},   # exact 2.5 -> +EV on Over
            "ah_ref_sources": ["odds_api"],
            "ou_ref_sources": ["odds_api"],
        },
        "M_MISMATCH": {
            "source": "espn",
            "ref_sources": ["espn"],
            "had": {"H": 1.42, "D": 4.6, "A": 7.5},
            "ah": {"line": -0.5, "H": 1.75, "A": 2.10},   # line mismatch (-0.5 != -0.75)
            "ou25": None,
            "hilo": {"line": 3.5, "O": 2.15, "U": 1.70},   # not 2.5 -> must not fill fair_ou
            "ah_ref_sources": ["espn"],
            "ou_ref_sources": [],
        },
    }

    res = analyze_matches(matches, sharp_map, snapshots=[])
    m0 = res["matches"][0]
    m1 = res["matches"][1]

    assert m0["ah_line"] == -0.75
    assert m0["fair_ah"] is not None and len(m0["fair_ah"]) == 2
    assert m0["ev_ah"][0] > 2.5
    assert m0["ou_line"] == 2.5
    assert m0["fair_ou"] is not None and len(m0["fair_ou"]) == 2
    assert m0["ev_ou"][0] > 2.5

    # Mismatch must strictly reject cross-line fair odds calculation
    assert m1["fair_ah"] is None
    assert m1["ev_ah"] is None
    assert m1["fair_ou"] is None
    assert m1["ev_ou"] is None


def test_normalize_match_parses_hdc_and_exact_25_from_graphql() -> None:
    raw = {
        "id": "999",
        "kickOffTime": "2026-12-19T15:00:00+08:00",
        "homeTeam": {"name_en": "Arsenal"},
        "awayTeam": {"name_en": "Chelsea"},
        "tournament": {"code": "EPL", "name_en": "EPL"},
        "foPools": [
            {
                "oddsType": "HIL",
                "lines": [
                    {"condition": "3.5", "main": True, "combinations": [{"str": "H", "currentOdds": "2.4"}, {"str": "L", "currentOdds": "1.5"}]},
                    {"condition": "2.5", "main": False, "combinations": [{"str": "H", "currentOdds": "1.6"}, {"str": "L", "currentOdds": "2.2"}]},
                ],
            },
            {
                "oddsType": "HDC",
                "lines": [
                    {"condition": "-0.5/-1", "main": True, "combinations": [{"str": "H", "currentOdds": "1.92"}, {"str": "A", "currentOdds": "1.90"}]},
                ],
            },
        ],
    }
    norm = _normalize_match(raw)
    assert norm is not None
    assert norm["ah"] == {"line": -0.75, "H": 1.92, "A": 1.90}
    assert norm["ou25"] == {"line": 2.5, "O": 1.6, "U": 2.2}
    assert norm["hilo"] == {"line": 3.5, "O": 2.4, "U": 1.5}


def test_live_dashboard_size_and_keys_after_schema_upgrade() -> None:
    p = Path("public/data/dashboard_live.json")
    if p.exists():
        assert p.stat().st_size < 150 * 1024
        d = json.loads(p.read_text(encoding="utf-8"))
        for key in ("mode", "clv_summary", "refresh_meta", "mode2", "mode3", "confluence"):
            assert key in d
