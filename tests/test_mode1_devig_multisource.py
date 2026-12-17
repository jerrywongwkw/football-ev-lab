"""Unit tests for Mode 1 Power devig, multi-source consensus, and per-match fair odds."""

import json

import pytest

from src.mode1_odds.analyzer import analyze_matches
from src.mode1_odds.devig import (
    american_to_decimal,
    calc_fair_odds,
    calc_margin_pct,
    devig_multiplicative,
    devig_power_safe,
)
from src.mode1_odds.multi_source_fetcher import build_consensus_sharp_map
from src.mode1_odds.run_pipeline import run_pipeline


def test_power_devig_reduces_longshot_vs_multiplicative():
    skewed = [1.30, 5.50, 10.00]
    p_pow = devig_power_safe(skewed)
    p_mul = devig_multiplicative(skewed)

    assert pytest.approx(sum(p_pow), abs=1e-9) == 1.0
    # Power method lowers longshot implied probability -> higher fair longshot odds
    assert p_pow[2] < p_mul[2]
    assert p_pow[0] > p_mul[0]

    fair = calc_fair_odds(skewed, method="power")
    assert fair[2] > round(1.0 / p_mul[2], 3)
    assert calc_margin_pct(skewed) > 4.0
    assert american_to_decimal("-105") == pytest.approx(1.9524, abs=1e-3)
    assert american_to_decimal("+260") == 3.6


def test_per_match_fair_odds_and_unmatched_handling():
    matches = [
        {
            "match_id": "M1",
            "league": "EPL",
            "home_team": "Arsenal",
            "away_team": "Chelsea",
            "kickoff_utc": "2026-12-19T15:00:00+00:00",
            "had": {"H": 1.95, "D": 3.55, "A": 3.80},
            "hilo": {"line": 2.5, "O": 1.85, "U": 1.95},
        },
        {
            "match_id": "M2",
            "league": "J-League",
            "home_team": "Urawa Reds",
            "away_team": "Gamba Osaka",
            "kickoff_utc": "2026-12-19T06:00:00+00:00",
            "had": {"H": 2.10, "D": 3.20, "A": 3.10},
            "hilo": None,
        },
    ]
    sharp_map = {
        "M1": {
            "source": "odds_api+polymarket",
            "ref_sources": ["odds_api", "polymarket"],
            "had": {"H": 1.80, "D": 3.80, "A": 4.50},
            "hilo": {"line": 2.5, "O": 1.88, "U": 2.00},
        }
    }
    res = analyze_matches(matches, sharp_map, snapshots=[])
    assert res["summary"]["total_matches"] == 2
    assert res["summary"]["matched_matches"] == 1

    m1, m2 = res["matches"][0], res["matches"][1]
    assert m1["hkjc_1x2"] == {"H": 1.95, "D": 3.55, "A": 3.8}
    assert m1["hkjc_margin_pct"] > 0.0
    assert m1["fair_1x2"] is not None
    assert m1["ref_sources"] == ["odds_api", "polymarket"]
    assert m1["ref_count"] == 2
    assert m1["ev_1x2"]["H"] > 0.0
    assert m1["best_side"] == "H"
    assert m1["best_ev_pct"] == m1["ev_1x2"]["H"]
    assert m1["fair_hilo"] is not None and m1["ev_hilo"] is not None

    assert m2["fair_1x2"] is None
    assert m2["ev_1x2"] is None
    assert m2["ref_count"] == 0
    assert m2["best_ev_pct"] is None


def test_consensus_fusion_renormalizes_weights(monkeypatch):
    matches = [
        {
            "match_id": "M1",
            "league": "EPL",
            "home_team": "Arsenal",
            "away_team": "Chelsea",
            "kickoff_utc": "2026-12-19T15:00:00+00:00",
        }
    ]
    monkeypatch.setattr(
        "src.mode1_odds.multi_source_fetcher.fetch_espn_odds",
        lambda: (
            [
                {
                    "source": "espn",
                    "home_team": "Arsenal",
                    "away_team": "Chelsea",
                    "kickoff_utc": "2026-12-19T15:00:00Z",
                    "had": {"H": 1.85, "D": 3.60, "A": 4.20},
                    "hilo": {"line": 2.5, "O": 1.85, "U": 2.00},
                }
            ],
            {"http_status": 200},
        ),
    )
    monkeypatch.setattr(
        "src.mode1_odds.multi_source_fetcher.fetch_polymarket_odds",
        lambda: ([], {"http_status": 200}),
    )
    monkeypatch.setattr(
        "src.mode1_odds.multi_source_fetcher.fetch_kalshi_odds",
        lambda: ([], {"http_status": 200}),
    )

    cons, diag = build_consensus_sharp_map(matches, odds_api_map={}, use_mock=False)
    assert diag["matched_matches"] == 1
    assert cons["M1"]["ref_sources"] == ["espn"]
    assert pytest.approx(sum(cons["M1"]["fair_probs_had"].values()), abs=1e-9) == 1.0


def test_run_pipeline_preserves_sections_and_size(monkeypatch, tmp_path):
    dash_path = tmp_path / "dashboard_live.json"
    dash_path.write_text(
        json.dumps(
            {
                "mode2": {"epl": {"enabled": True}},
                "mode3": {"champion_version": "v2-optuna"},
                "confluence": [],
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(
        "src.mode1_odds.run_pipeline.update_signals_and_clv",
        lambda *a, **kw: {
            "total_signals": 0,
            "settled_signals": 0,
            "avg_clv_pct": 0.0,
            "positive_clv_rate_pct": 0.0,
        },
    )
    res = run_pipeline(
        use_mock=True,
        dashboard_path=dash_path,
        snapshots_dir=tmp_path / "snapshots",
        sharp_cache_path=tmp_path / "sharp_cache.json",
    )
    saved = json.loads(dash_path.read_text(encoding="utf-8"))
    for key in ("mode", "clv_summary", "refresh_meta", "mode2", "mode3", "confluence"):
        assert key in saved
    assert len(res["matches"]) == 3
    assert all("fair_1x2" in m and "hkjc_margin_pct" in m for m in res["matches"])
    assert dash_path.stat().st_size < 150 * 1024
