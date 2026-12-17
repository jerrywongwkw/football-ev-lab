"""Unit tests for 3-league Pinnacle AH spreads, on-demand gate, 6h TTL cache, and circuit breaker."""

from datetime import datetime, timedelta, timezone
import json

import pytest

from src.mode1_odds.analyzer import analyze_matches
from src.mode1_odds.multi_source_fetcher import build_consensus_sharp_map
from src.mode1_odds.run_pipeline import run_pipeline
from src.mode1_odds.sharp_fetcher import (
    DEFAULT_SHARP_LEAGUES,
    fetch_sharp_odds_with_meta,
    get_sharp_leagues,
    normalize_hkjc_league_to_sport_key,
)


def _sample_matches(now: datetime) -> list[dict]:
    return [
        {
            "match_id": "M1",
            "league": "EPL",
            "home_team": "Arsenal",
            "away_team": "Chelsea",
            "kickoff_utc": (now + timedelta(minutes=25)).isoformat(),
            "had": {"H": 1.90, "D": 3.50, "A": 4.00},
            "hilo": {"line": 2.5, "O": 1.85, "U": 1.95},
            "ah": {"line": -0.75, "H": 1.98, "A": 1.88},
        }
    ]


def test_three_league_whitelist_and_hkjc_aliases(monkeypatch):
    monkeypatch.delenv("SHARP_LEAGUES", raising=False)
    assert get_sharp_leagues() == DEFAULT_SHARP_LEAGUES
    assert normalize_hkjc_league_to_sport_key("EPL") == "soccer_epl"
    assert normalize_hkjc_league_to_sport_key("La Liga") == "soccer_spain_la_liga"
    assert normalize_hkjc_league_to_sport_key("Spanish Division 1") == "soccer_spain_la_liga"
    assert normalize_hkjc_league_to_sport_key("German Division 1") == "soccer_germany_bundesliga"
    assert normalize_hkjc_league_to_sport_key("Bundesliga") == "soccer_germany_bundesliga"
    assert normalize_hkjc_league_to_sport_key("Thai League 1") is None

    monkeypatch.setenv("SHARP_LEAGUES", "soccer_epl,soccer_spain_la_liga")
    assert get_sharp_leagues() == ["soccer_epl", "soccer_spain_la_liga"]


def test_sharp_cache_skips_api_within_ttl(monkeypatch, tmp_path):
    monkeypatch.setenv("ODDS_API_KEY", "test_real_key")
    now = datetime(2026, 12, 17, 14, 0, tzinfo=timezone.utc)
    cache_path = tmp_path / "sharp_odds_cache.json"
    cache_path.write_text(
        json.dumps(
            {
                "fetched_at": (now - timedelta(hours=2)).isoformat(),
                "remaining_credits": 420,
                "used_credits": 80,
                "by_league": {
                    "soccer_epl": {
                        "fetched_at": (now - timedelta(hours=2)).isoformat(),
                        "odds_by_match": {
                            "M1": {
                                "source": "pinnacle",
                                "ah": {"line": -0.75, "home_point": -0.75, "away_point": 0.75, "H": 1.85, "A": 2.04},
                            }
                        },
                    }
                },
            }
        ),
        encoding="utf-8",
    )

    def _forbid_get(*args, **kwargs):
        raise AssertionError("The Odds API should not be called within 6h TTL.")

    monkeypatch.setattr("src.mode1_odds.sharp_fetcher.requests.get", _forbid_get)
    sharp_map, meta = fetch_sharp_odds_with_meta(
        _sample_matches(now),
        use_mock=False,
        now_utc=now,
        force_sharp=False,
        cache_path=cache_path,
        ttl_hours=6.0,
        min_credits=50,
    )
    assert "M1" in sharp_map
    assert meta["sharp_mode"] == "pinnacle_ah_3leagues"
    assert meta["sharp_active_leagues"] == ["soccer_epl"]
    assert meta["sharp_cache_reused"] is True
    assert meta["sharp_skip_reason"] == "ttl_valid"
    assert meta["sharp_remaining_credits"] == 420


def test_force_sharp_bypasses_ttl_and_records_headers(monkeypatch, tmp_path):
    monkeypatch.setenv("ODDS_API_KEY", "test_real_key")
    now = datetime(2026, 12, 17, 14, 0, tzinfo=timezone.utc)
    cache_path = tmp_path / "sharp_odds_cache.json"
    cache_path.write_text(
        json.dumps(
            {
                "fetched_at": (now - timedelta(minutes=10)).isoformat(),
                "remaining_credits": 420,
                "odds_by_match": {},
            }
        ),
        encoding="utf-8",
    )

    captured_params = []

    class _FakeResp:
        headers = {"x-requests-remaining": "395", "x-requests-used": "105"}

        def raise_for_status(self):
            return None

        def json(self):
            return [
                {
                    "home_team": "Arsenal",
                    "away_team": "Chelsea",
                    "commence_time": (now + timedelta(minutes=25)).isoformat(),
                    "bookmakers": [
                        {
                            "key": "pinnacle",
                            "markets": [
                                {
                                    "key": "spreads",
                                    "outcomes": [
                                        {"name": "Arsenal", "price": 1.84, "point": -0.75},
                                        {"name": "Chelsea", "price": 2.08, "point": 0.75},
                                    ],
                                }
                            ],
                        }
                    ],
                }
            ]

    def _fake_get(url, params=None, **kwargs):
        captured_params.append((url, dict(params or {})))
        return _FakeResp()

    monkeypatch.setattr("src.mode1_odds.sharp_fetcher.requests.get", _fake_get)
    sharp_map, meta = fetch_sharp_odds_with_meta(
        _sample_matches(now),
        use_mock=False,
        now_utc=now,
        force_sharp=True,
        cache_path=cache_path,
        ttl_hours=6.0,
        min_credits=50,
    )
    assert len(captured_params) == 1
    assert captured_params[0][1]["markets"] == "spreads"
    assert captured_params[0][1]["bookmakers"] == "pinnacle"
    assert sharp_map["M1"]["ah"]["line"] == -0.75
    assert sharp_map["M1"]["ah"]["H"] == 1.84
    assert meta["sharp_cache_reused"] is False
    assert meta["sharp_remaining_credits"] == 395

    saved_cache = json.loads(cache_path.read_text(encoding="utf-8"))
    assert saved_cache["remaining_credits"] == 395
    assert saved_cache["used_credits"] == 105
    assert "soccer_epl" in saved_cache["by_league"]


def test_on_demand_gate_and_per_league_6h_ttl(monkeypatch, tmp_path):
    monkeypatch.setenv("ODDS_API_KEY", "test_real_key")
    now = datetime(2026, 12, 17, 14, 0, tzinfo=timezone.utc)
    cache_path = tmp_path / "sharp_odds_cache.json"
    # EPL cached 2h ago (fresh under 6h), Bundesliga cached 8h ago (expired), La Liga has no AH line
    cache_path.write_text(
        json.dumps(
            {
                "remaining_credits": 300,
                "by_league": {
                    "soccer_epl": {
                        "fetched_at": (now - timedelta(hours=2)).isoformat(),
                        "odds_by_match": {
                            "M_EPL": {
                                "source": "pinnacle",
                                "ah": {"line": -0.75, "home_point": -0.75, "away_point": 0.75, "H": 1.88, "A": 2.00},
                            }
                        },
                    },
                    "soccer_germany_bundesliga": {
                        "fetched_at": (now - timedelta(hours=8)).isoformat(),
                        "odds_by_match": {},
                    },
                },
            }
        ),
        encoding="utf-8",
    )

    matches = [
        {
            "match_id": "M_EPL",
            "league": "EPL",
            "home_team": "Arsenal",
            "away_team": "Chelsea",
            "kickoff_utc": (now + timedelta(hours=4)).isoformat(),
            "ah": {"line": -0.75, "H": 1.98, "A": 1.88},
        },
        {
            "match_id": "M_LIGA_NO_AH",
            "league": "Spanish Division 1",
            "home_team": "Valencia",
            "away_team": "Espanyol",
            "kickoff_utc": (now + timedelta(hours=5)).isoformat(),
            "had": {"H": 1.87, "D": 3.20, "A": 3.50},
            "ah": None,
        },
        {
            "match_id": "M_BULI",
            "league": "German Division 1",
            "home_team": "Bayern Munich",
            "away_team": "Werder Bremen",
            "kickoff_utc": (now + timedelta(hours=6)).isoformat(),
            "ah": {"line": 0.25, "H": 1.96, "A": 1.88},
        },
        {
            "match_id": "M_THAI",
            "league": "Thai League 1",
            "home_team": "Rayong",
            "away_team": "Bangkok Utd",
            "kickoff_utc": (now + timedelta(hours=6)).isoformat(),
            "ah": {"line": 0.75, "H": 1.90, "A": 1.92},
        },
    ]

    urls_called = []

    class _FakeResp:
        headers = {"x-requests-remaining": "299", "x-requests-used": "201"}

        def raise_for_status(self):
            return None

        def json(self):
            return [
                {
                    "home_team": "Bayern Munich",
                    "away_team": "Werder Bremen",
                    "commence_time": (now + timedelta(hours=6)).isoformat(),
                    "bookmakers": [
                        {
                            "key": "pinnacle",
                            "markets": [
                                {
                                    "key": "spreads",
                                    "outcomes": [
                                        {"name": "Bayern Munich", "price": 1.82, "point": 0.25},
                                        {"name": "Werder Bremen", "price": 2.10, "point": -0.25},
                                    ],
                                }
                            ],
                        }
                    ],
                }
            ]

    def _fake_get(url, params=None, **kwargs):
        urls_called.append(url)
        return _FakeResp()

    monkeypatch.setattr("src.mode1_odds.sharp_fetcher.requests.get", _fake_get)
    sharp_map, meta = fetch_sharp_odds_with_meta(
        matches,
        use_mock=False,
        now_utc=now,
        force_sharp=False,
        cache_path=cache_path,
        ttl_hours=6.0,
        min_credits=50,
    )
    # Only expired active league (Bundesliga) should be called; EPL reused from 6h cache; La Liga & Thai skipped
    assert len(urls_called) == 1
    assert "soccer_germany_bundesliga" in urls_called[0]
    assert meta["sharp_active_leagues"] == ["soccer_epl", "soccer_germany_bundesliga"]
    assert meta["sharp_fetched_leagues"] == ["soccer_germany_bundesliga"]
    assert "M_EPL" in sharp_map and "M_BULI" in sharp_map
    assert sharp_map["M_BULI"]["ah"]["line"] == 0.25


def test_low_credits_circuit_breaker_skips_api(monkeypatch, tmp_path):
    monkeypatch.setenv("ODDS_API_KEY", "test_real_key")
    now = datetime(2026, 12, 17, 14, 0, tzinfo=timezone.utc)
    cache_path = tmp_path / "sharp_odds_cache.json"
    cache_path.write_text(
        json.dumps(
            {
                "fetched_at": (now - timedelta(hours=10)).isoformat(),
                "remaining_credits": 30,
                "odds_by_match": {
                    "M1": {"source": "pinnacle", "ah": {"line": -0.75, "H": 1.85, "A": 2.02}}
                },
            }
        ),
        encoding="utf-8",
    )

    def _forbid_get(*args, **kwargs):
        raise AssertionError("Low-credits circuit breaker must block API call.")

    monkeypatch.setattr("src.mode1_odds.sharp_fetcher.requests.get", _forbid_get)
    sharp_map, meta = fetch_sharp_odds_with_meta(
        _sample_matches(now),
        use_mock=False,
        now_utc=now,
        force_sharp=False,
        cache_path=cache_path,
        ttl_hours=6.0,
        min_credits=50,
    )
    assert "M1" in sharp_map
    assert meta["sharp_cache_reused"] is True
    assert meta["sharp_skip_reason"] == "low_credits"
    assert meta["sharp_remaining_credits"] == 30


def test_quarter_ball_pinnacle_ah_strict_alignment_and_mismatch_rejection(monkeypatch):
    matches = [
        {
            "match_id": "M_QTR",
            "league": "EPL",
            "home_team": "Arsenal",
            "away_team": "Chelsea",
            "kickoff_utc": "2026-12-19T15:00:00+00:00",
            "ah": {"line": -0.75, "H": 2.02, "A": 1.84},
        },
        {
            "match_id": "M_DIFF",
            "league": "German Division 1",
            "home_team": "Leverkusen",
            "away_team": "Frankfurt",
            "kickoff_utc": "2026-12-19T15:30:00+00:00",
            "ah": {"line": -0.75, "H": 1.90, "A": 1.94},
        },
    ]
    odds_api_map = {
        "M_QTR": {
            "source": "pinnacle",
            "ah": {"line": -0.75, "home_point": -0.75, "away_point": 0.75, "H": 1.86, "A": 2.04},
        },
        "M_DIFF": {
            "source": "pinnacle",
            "ah": {"line": -0.5, "home_point": -0.5, "away_point": 0.5, "H": 1.82, "A": 2.08},
        },
    }
    monkeypatch.setattr("src.mode1_odds.multi_source_fetcher.fetch_espn_odds", lambda: ([], {}))
    monkeypatch.setattr("src.mode1_odds.multi_source_fetcher.fetch_polymarket_odds", lambda: ([], {}))
    monkeypatch.setattr("src.mode1_odds.multi_source_fetcher.fetch_kalshi_odds", lambda: ([], {}))

    cons, _ = build_consensus_sharp_map(matches, odds_api_map, use_mock=False)
    res = analyze_matches(matches, cons, snapshots=[])

    m_ok, m_diff = res["matches"][0], res["matches"][1]
    assert m_ok["ah_ref_sources"] == ["pinnacle"]
    assert m_ok["fair_ah"] is not None and len(m_ok["fair_ah"]) == 2
    assert m_ok["ev_ah"][0] > 2.5
    assert any(vb["market"] == "AH" and vb["line"] == -0.75 for vb in res["value_bets"])

    # 0.25 ball mismatch (-0.75 vs -0.5) strictly rejected
    assert m_diff["fair_ah"] is None
    assert m_diff["ev_ah"] is None
    assert m_diff["ah_ref_sources"] == []


def test_run_pipeline_writes_refresh_meta_and_preserves_sections(monkeypatch, tmp_path):
    dash_path = tmp_path / "dashboard_live.json"
    dash_path.write_text(
        json.dumps(
            {
                "mode2": {"epl": {"enabled": True}},
                "mode3": {"champion_version": "v1"},
                "confluence": [{"match_id": "X"}],
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(
        "src.mode1_odds.run_pipeline.update_signals_and_clv",
        lambda *a, **kw: {"total_signals": 0, "settled_signals": 0, "avg_clv_pct": 0.0, "positive_clv_rate_pct": 0.0},
    )

    res = run_pipeline(
        use_mock=True,
        dashboard_path=dash_path,
        snapshots_dir=tmp_path / "snapshots",
        sharp_cache_path=tmp_path / "sharp_cache.json",
    )
    saved = json.loads(dash_path.read_text(encoding="utf-8"))
    assert "refresh_meta" in saved
    assert saved["refresh_meta"]["hkjc_updated_at"] == res["updated_at"]
    assert saved["refresh_meta"]["sharp_mode"] == "pinnacle_ah_3leagues"
    assert saved["refresh_meta"]["sharp_ah_matched_count"] == 3
    assert saved["mode2"] == {"epl": {"enabled": True}}
    assert saved["mode3"] == {"champion_version": "v1"}
    assert isinstance(saved["confluence"], list)
