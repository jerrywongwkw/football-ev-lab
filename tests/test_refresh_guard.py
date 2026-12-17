"""Unit tests for sharp odds TTL cache, credit circuit breaker, and refresh_meta."""

from datetime import datetime, timedelta, timezone
import json

import pytest

from src.mode1_odds.run_pipeline import run_pipeline
from src.mode1_odds.sharp_fetcher import fetch_sharp_odds_with_meta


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
        }
    ]


def test_sharp_cache_skips_api_within_ttl(monkeypatch, tmp_path):
    monkeypatch.setenv("ODDS_API_KEY", "test_real_key")
    now = datetime(2026, 12, 17, 14, 0, tzinfo=timezone.utc)
    cache_path = tmp_path / "sharp_odds_cache.json"
    cache_path.write_text(
        json.dumps(
            {
                "fetched_at": (now - timedelta(hours=1)).isoformat(),
                "remaining_credits": 420,
                "used_credits": 80,
                "odds_by_match": {
                    "M1": {"source": "pinnacle", "had": {"H": 1.78, "D": 3.8, "A": 4.6}}
                },
            }
        ),
        encoding="utf-8",
    )

    def _forbid_get(*args, **kwargs):
        raise AssertionError("The Odds API should not be called within TTL.")

    monkeypatch.setattr("src.mode1_odds.sharp_fetcher.requests.get", _forbid_get)
    sharp_map, meta = fetch_sharp_odds_with_meta(
        _sample_matches(now),
        use_mock=False,
        now_utc=now,
        force_sharp=False,
        cache_path=cache_path,
        ttl_hours=4.0,
        min_credits=50,
    )
    assert "M1" in sharp_map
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
                                    "key": "h2h",
                                    "outcomes": [
                                        {"name": "Arsenal", "price": 1.76},
                                        {"name": "Draw", "price": 3.85},
                                        {"name": "Chelsea", "price": 4.65},
                                    ],
                                }
                            ],
                        }
                    ],
                }
            ]

    called = {"n": 0}

    def _fake_get(*args, **kwargs):
        called["n"] += 1
        return _FakeResp()

    monkeypatch.setattr("src.mode1_odds.sharp_fetcher.requests.get", _fake_get)
    sharp_map, meta = fetch_sharp_odds_with_meta(
        _sample_matches(now),
        use_mock=False,
        now_utc=now,
        force_sharp=True,
        cache_path=cache_path,
        ttl_hours=4.0,
        min_credits=50,
    )
    assert called["n"] == 1
    assert sharp_map["M1"]["had"]["H"] == 1.76
    assert meta["sharp_cache_reused"] is False
    assert meta["sharp_remaining_credits"] == 395

    saved_cache = json.loads(cache_path.read_text(encoding="utf-8"))
    assert saved_cache["remaining_credits"] == 395
    assert saved_cache["used_credits"] == 105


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
                    "M1": {"source": "pinnacle", "had": {"H": 1.80, "D": 3.6, "A": 4.5}}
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
        ttl_hours=4.0,
        min_credits=50,
    )
    assert "M1" in sharp_map
    assert meta["sharp_cache_reused"] is True
    assert meta["sharp_skip_reason"] == "low_credits"
    assert meta["sharp_remaining_credits"] == 30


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
    assert saved["mode2"] == {"epl": {"enabled": True}}
    assert saved["mode3"] == {"champion_version": "v1"}
    assert saved["confluence"] == [{"match_id": "X"}]
