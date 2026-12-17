"""Unit tests for 3-league Pinnacle AH fixed HKT schedule (18:00 & 22:00), dedup, and breaker."""

from datetime import datetime, timedelta, timezone
import json

from src.mode1_odds.analyzer import analyze_matches
from src.mode1_odds.multi_source_fetcher import build_consensus_sharp_map
from src.mode1_odds.run_pipeline import run_pipeline
from src.mode1_odds.sharp_fetcher import (
    DEFAULT_SHARP_LEAGUES,
    fetch_sharp_odds_with_meta,
    get_schedule_hours_hkt,
    get_sharp_leagues,
    normalize_hkjc_league_to_sport_key,
)

_HKT = timezone(timedelta(hours=8))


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


def _fake_spread_resp(home="Arsenal", away="Chelsea", line=-0.75, h_price=1.84, a_price=2.08, rem="395", used="105", kickoff=None):
    ko = kickoff or datetime(2026, 12, 18, 15, 0, tzinfo=timezone.utc)

    class _FakeResp:
        headers = {"x-requests-remaining": rem, "x-requests-used": used}

        def raise_for_status(self):
            return None

        def json(self):
            return [
                {
                    "home_team": home,
                    "away_team": away,
                    "commence_time": ko.isoformat(),
                    "bookmakers": [
                        {
                            "key": "pinnacle",
                            "markets": [
                                {
                                    "key": "spreads",
                                    "outcomes": [
                                        {"name": home, "price": h_price, "point": line},
                                        {"name": away, "price": a_price, "point": -line},
                                    ],
                                }
                            ],
                        }
                    ],
                }
            ]

    return _FakeResp()


def test_three_league_whitelist_and_schedule_config(monkeypatch):
    monkeypatch.delenv("SHARP_LEAGUES", raising=False)
    monkeypatch.delenv("SHARP_SCHEDULE_HOURS_HKT", raising=False)
    assert get_sharp_leagues() == DEFAULT_SHARP_LEAGUES
    assert get_schedule_hours_hkt() == [18, 22]
    assert normalize_hkjc_league_to_sport_key("EPL") == "soccer_epl"
    assert normalize_hkjc_league_to_sport_key("La Liga") == "soccer_spain_la_liga"
    assert normalize_hkjc_league_to_sport_key("Spanish Division 1") == "soccer_spain_la_liga"
    assert normalize_hkjc_league_to_sport_key("German Division 1") == "soccer_germany_bundesliga"
    assert normalize_hkjc_league_to_sport_key("Bundesliga") == "soccer_germany_bundesliga"
    assert normalize_hkjc_league_to_sport_key("Thai League 1") is None

    monkeypatch.setenv("SHARP_LEAGUES", "soccer_epl,soccer_spain_la_liga")
    monkeypatch.setenv("SHARP_SCHEDULE_HOURS_HKT", "18, 22")
    assert get_sharp_leagues() == ["soccer_epl", "soccer_spain_la_liga"]
    assert get_schedule_hours_hkt() == [18, 22]


def test_outside_hkt_schedule_hours_skips_api_and_reuses_cache(monkeypatch, tmp_path):
    monkeypatch.setenv("ODDS_API_KEY", "test_real_key")
    cache_path = tmp_path / "sharp_odds_cache.json"
    cache_path.write_text(
        json.dumps(
            {
                "fetched_at": "2026-12-17T14:07:00+00:00",
                "last_slot": "2026-12-17_22",
                "remaining_credits": 420,
                "by_league": {
                    "soccer_epl": {
                        "fetched_at": "2026-12-17T14:07:00+00:00",
                        "last_slot": "2026-12-17_22",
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
        raise AssertionError("API must NOT be called outside 18:00 / 22:00 HKT.")

    monkeypatch.setattr("src.mode1_odds.sharp_fetcher.requests.get", _forbid_get)

    for hour_hkt, min_hkt in ((8, 7), (14, 7), (21, 37)):
        now_utc = datetime(2026, 12, 18, hour_hkt, min_hkt, tzinfo=_HKT).astimezone(timezone.utc)
        sharp_map, meta = fetch_sharp_odds_with_meta(
            _sample_matches(now_utc),
            use_mock=False,
            now_utc=now_utc,
            force_sharp=False,
            cache_path=cache_path,
            min_credits=50,
        )
        assert "M1" in sharp_map
        assert meta["sharp_skip_reason"] == "outside_hkt_schedule"
        assert meta["sharp_cache_reused"] is True
        assert meta["sharp_schedule_hkt"] == ["18:00", "22:00"]
        assert meta["sharp_last_slot"] == "2026-12-17_22"


def test_hkt_18_and_22_slots_fetch_once_and_dedup_within_hour(monkeypatch, tmp_path):
    monkeypatch.setenv("ODDS_API_KEY", "test_real_key")
    cache_path = tmp_path / "sharp_odds_cache.json"
    calls = []

    def _fake_get(url, params=None, **kwargs):
        calls.append(url)
        ko = datetime(2026, 12, 18, 18, 32, tzinfo=_HKT).astimezone(timezone.utc)
        return _fake_spread_resp(kickoff=ko, h_price=1.84, a_price=2.08, rem="399", used="101")

    monkeypatch.setattr("src.mode1_odds.sharp_fetcher.requests.get", _fake_get)

    # 1) 18:07 HKT -> calls API and records 2026-12-18_18
    t_1807 = datetime(2026, 12, 18, 18, 7, tzinfo=_HKT).astimezone(timezone.utc)
    matches = _sample_matches(t_1807)
    sharp_1, meta_1 = fetch_sharp_odds_with_meta(
        matches, use_mock=False, now_utc=t_1807, cache_path=cache_path
    )
    assert len(calls) == 1
    assert sharp_1["M1"]["ah"]["H"] == 1.84
    assert meta_1["sharp_last_slot"] == "2026-12-18_18"
    assert meta_1["sharp_fetched_leagues"] == ["soccer_epl"]

    # 2) 18:37 HKT same day -> dedup skips API and reuses cached odds
    t_1837 = datetime(2026, 12, 18, 18, 37, tzinfo=_HKT).astimezone(timezone.utc)
    matches_37 = _sample_matches(t_1807)  # same kickoff
    sharp_2, meta_2 = fetch_sharp_odds_with_meta(
        matches_37, use_mock=False, now_utc=t_1837, cache_path=cache_path
    )
    assert len(calls) == 1
    assert meta_2["sharp_skip_reason"] == "slot_already_fetched"
    assert meta_2["sharp_cache_reused"] is True
    assert sharp_2["M1"]["ah"]["H"] == 1.84

    # 3) 22:07 HKT -> new slot triggers API again and stores 2026-12-18_22
    t_2207 = datetime(2026, 12, 18, 22, 7, tzinfo=_HKT).astimezone(timezone.utc)
    matches_22 = _sample_matches(t_1807)
    sharp_3, meta_3 = fetch_sharp_odds_with_meta(
        matches_22, use_mock=False, now_utc=t_2207, cache_path=cache_path
    )
    assert len(calls) == 2
    assert meta_3["sharp_last_slot"] == "2026-12-18_22"
    assert meta_3["sharp_fetched_leagues"] == ["soccer_epl"]


def test_force_sharp_bypasses_hkt_schedule_and_records_headers(monkeypatch, tmp_path):
    monkeypatch.setenv("ODDS_API_KEY", "test_real_key")
    t_1407 = datetime(2026, 12, 18, 14, 7, tzinfo=_HKT).astimezone(timezone.utc)
    cache_path = tmp_path / "sharp_odds_cache.json"
    calls = []

    def _fake_get(url, params=None, **kwargs):
        calls.append((url, dict(params or {})))
        ko = t_1407 + timedelta(minutes=25)
        return _fake_spread_resp(kickoff=ko, rem="395", used="105")

    monkeypatch.setattr("src.mode1_odds.sharp_fetcher.requests.get", _fake_get)
    sharp_map, meta = fetch_sharp_odds_with_meta(
        _sample_matches(t_1407),
        use_mock=False,
        now_utc=t_1407,
        force_sharp=True,
        cache_path=cache_path,
        min_credits=50,
    )
    assert len(calls) == 1
    assert calls[0][1]["markets"] == "spreads"
    assert calls[0][1]["bookmakers"] == "pinnacle"
    assert sharp_map["M1"]["ah"]["line"] == -0.75
    assert meta["sharp_cache_reused"] is False
    assert meta["sharp_remaining_credits"] == 395


def test_on_demand_gate_skips_leagues_without_ah(monkeypatch, tmp_path):
    monkeypatch.setenv("ODDS_API_KEY", "test_real_key")
    t_1807 = datetime(2026, 12, 18, 18, 7, tzinfo=_HKT).astimezone(timezone.utc)
    cache_path = tmp_path / "sharp_odds_cache.json"
    matches = [
        {
            "match_id": "M_EPL",
            "league": "EPL",
            "home_team": "Arsenal",
            "away_team": "Chelsea",
            "kickoff_utc": (t_1807 + timedelta(hours=3)).isoformat(),
            "ah": {"line": -0.75, "H": 1.98, "A": 1.88},
        },
        {
            "match_id": "M_LIGA_NO_AH",
            "league": "Spanish Division 1",
            "home_team": "Valencia",
            "away_team": "Espanyol",
            "kickoff_utc": (t_1807 + timedelta(hours=4)).isoformat(),
            "had": {"H": 1.87, "D": 3.20, "A": 3.50},
            "ah": None,
        },
    ]

    urls_called = []

    def _fake_get(url, params=None, **kwargs):
        urls_called.append(url)
        return _fake_spread_resp(kickoff=t_1807 + timedelta(hours=3))

    monkeypatch.setattr("src.mode1_odds.sharp_fetcher.requests.get", _fake_get)
    sharp_map, meta = fetch_sharp_odds_with_meta(
        matches, use_mock=False, now_utc=t_1807, cache_path=cache_path
    )
    assert len(urls_called) == 1
    assert "soccer_epl" in urls_called[0]
    assert meta["sharp_active_leagues"] == ["soccer_epl"]
    assert "M_EPL" in sharp_map


def test_low_credits_circuit_breaker_at_scheduled_slot(monkeypatch, tmp_path):
    monkeypatch.setenv("ODDS_API_KEY", "test_real_key")
    t_1807 = datetime(2026, 12, 18, 18, 7, tzinfo=_HKT).astimezone(timezone.utc)
    cache_path = tmp_path / "sharp_odds_cache.json"
    cache_path.write_text(
        json.dumps(
            {
                "last_slot": "2026-12-17_22",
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
        _sample_matches(t_1807),
        use_mock=False,
        now_utc=t_1807,
        force_sharp=False,
        cache_path=cache_path,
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
    assert saved["refresh_meta"]["sharp_schedule_hkt"] == ["18:00", "22:00"]
    assert "sharp_last_slot" in saved["refresh_meta"]
    assert saved["refresh_meta"]["sharp_ah_matched_count"] == 3
    assert saved["mode2"] == {"epl": {"enabled": True}}
    assert saved["mode3"] == {"champion_version": "v1"}
    assert isinstance(saved["confluence"], list)
