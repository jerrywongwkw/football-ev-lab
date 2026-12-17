"""Multi-league soft-vs-sharp historical proxy backtest (Power vs Multiplicative)."""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import logging
from pathlib import Path
import time
from typing import Any

import pandas as pd
import requests

from src.common.report_exporter import DEFAULT_LIVE_JSON, export_mode1_report
from src.mode1_odds.devig import (
    calc_ev,
    devig_multiplicative,
    devig_power_safe,
)

logger = logging.getLogger(__name__)

LEAGUES = ["E0", "D1", "SP1", "I1", "F1", "E1"]
SEASONS = ["1819", "1920", "2021", "2122", "2223", "2324", "2425", "2526"]
BASE_URL = "https://www.football-data.co.uk/mmz4281"
CACHE_DIR = Path("data/history/proxy_cache")
OUTPUT_PATH = Path("data/history/mode1_proxy_backtest.json")

_HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; FootballEVLab/1.0)"}


def _fetch_or_load_csv(
    league: str, season: str, cache_dir: Path = CACHE_DIR
) -> pd.DataFrame:
    """Download football-data.co.uk CSV once and cache locally to avoid re-fetching."""
    cache_dir.mkdir(parents=True, exist_ok=True)
    cache_file = cache_dir / f"{league}_{season}.csv"
    if cache_file.exists():
        try:
            return pd.read_csv(cache_file, encoding="utf-8-sig")
        except Exception:  # noqa: BLE001
            pass

    url = f"{BASE_URL}/{season}/{league}.csv"
    time.sleep(0.2)
    try:
        resp = requests.get(url, headers=_HEADERS, timeout=20)
        if resp.status_code != 200:
            return pd.DataFrame()
        text = resp.content.decode("utf-8-sig", errors="replace")
        cache_file.write_text(text, encoding="utf-8")
        return pd.read_csv(cache_file, encoding="utf-8-sig")
    except Exception as exc:  # noqa: BLE001
        logger.warning("Proxy backtest fetch failed (%s): %s", url, exc)
        return pd.DataFrame()


def _extract_aligned_rows(df: pd.DataFrame, league: str, season: str) -> list[dict[str, Any]]:
    """Extract strictly same-timepoint opening Pinnacle vs B365/Avg soft odds rows."""
    req = {"FTR", "PSH", "PSD", "PSA", "B365H", "B365D", "B365A"}
    if df.empty or not req <= set(df.columns):
        return []

    has_avg = {"AvgH", "AvgD", "AvgA"} <= set(df.columns)
    work = df.copy()
    for col in ["PSH", "PSD", "PSA", "B365H", "B365D", "B365A"]:
        work[col] = pd.to_numeric(work[col], errors="coerce")
    if has_avg:
        for col in ["AvgH", "AvgD", "AvgA"]:
            work[col] = pd.to_numeric(work[col], errors="coerce")

    work["FTR"] = work["FTR"].astype(str).str.strip().str.upper()
    work = work[work["FTR"].isin(["H", "D", "A"])]
    work = work.dropna(subset=["PSH", "PSD", "PSA", "B365H", "B365D", "B365A"])

    rows: list[dict[str, Any]] = []
    for r in work.itertuples(index=False):
        pin = [float(r.PSH), float(r.PSD), float(r.PSA)]
        b365 = [float(r.B365H), float(r.B365D), float(r.B365A)]
        if any(o <= 1.01 for o in pin + b365):
            continue

        if has_avg and pd.notna(r.AvgH) and pd.notna(r.AvgD) and pd.notna(r.AvgA):
            soft_avg = [
                max(float(r.B365H), float(r.AvgH)),
                max(float(r.B365D), float(r.AvgD)),
                max(float(r.B365A), float(r.AvgA)),
            ]
        else:
            soft_avg = b365

        p_pow = devig_power_safe(pin)
        p_mul = devig_multiplicative(pin)
        ftr_idx = {"H": 0, "D": 1, "A": 2}[r.FTR]

        # Best single bet per match for Power and Multiplicative against soft odds
        best_pow = max(((calc_ev(p_pow[k], b365[k]), k) for k in range(3)), key=lambda x: x[0])
        best_mul = max(((calc_ev(p_mul[k], b365[k]), k) for k in range(3)), key=lambda x: x[0])
        best_pow_avg = max(((calc_ev(p_pow[k], soft_avg[k]), k) for k in range(3)), key=lambda x: x[0])

        rows.append(
            {
                "league": league,
                "season": season,
                "ftr_idx": ftr_idx,
                "pow_ev": best_pow[0],
                "pow_odds": b365[best_pow[1]],
                "pow_won": int(ftr_idx == best_pow[1]),
                "mul_ev": best_mul[0],
                "mul_odds": b365[best_mul[1]],
                "mul_won": int(ftr_idx == best_mul[1]),
                "pow_avg_ev": best_pow_avg[0],
                "pow_avg_odds": soft_avg[best_pow_avg[1]],
                "pow_avg_won": int(ftr_idx == best_pow_avg[1]),
            }
        )
    return rows


def _summarize_bets(sub: pd.DataFrame, odds_col: str, won_col: str) -> dict[str, Any]:
    n = int(len(sub))
    if n == 0:
        return {"bets": 0, "avg_odds": 0.0, "win_rate_pct": 0.0, "roi_pct": 0.0}
    wins = int(sub[won_col].sum())
    pnl = float((sub[won_col] * (sub[odds_col] - 1.0) - (1 - sub[won_col])).sum())
    return {
        "bets": n,
        "avg_odds": round(float(sub[odds_col].mean()), 3),
        "win_rate_pct": round(wins / n * 100.0, 2),
        "roi_pct": round(pnl / n * 100.0, 2),
    }


def _odds_bucket(odds: float) -> str:
    if odds < 2.0:
        return "<2.0"
    if odds <= 3.5:
        return "2.0-3.5"
    if odds <= 6.0:
        return "3.5-6.0"
    return ">6.0"


def run_proxy_backtest(
    leagues: list[str] | None = None,
    seasons: list[str] | None = None,
    cache_dir: Path = CACHE_DIR,
    output_path: Path = OUTPUT_PATH,
) -> dict[str, Any]:
    """Run multi-league soft-vs-Pinnacle proxy backtest and write report JSON."""
    target_leagues = leagues or LEAGUES
    target_seasons = seasons or SEASONS

    all_rows: list[dict[str, Any]] = []
    seasons_used: dict[str, list[str]] = {}
    for lg in target_leagues:
        seasons_used[lg] = []
        for s in target_seasons:
            df_raw = _fetch_or_load_csv(lg, s, cache_dir=cache_dir)
            extracted = _extract_aligned_rows(df_raw, lg, s)
            if extracted:
                seasons_used[lg].append(s)
                all_rows.extend(extracted)

    if not all_rows:
        raise RuntimeError("No aligned Pinnacle + B365 rows found for proxy backtest.")

    rdf = pd.DataFrame(all_rows)
    rdf["pow_bucket"] = rdf["pow_odds"].map(_odds_bucket)

    by_ev_power: dict[str, Any] = {}
    by_ev_mult: dict[str, Any] = {}
    by_ev_power_bestsoft: dict[str, Any] = {}
    for th in (0.0, 0.02, 0.03, 0.05):
        key = f"ev_{int(round(th * 100))}"
        by_ev_power[key] = _summarize_bets(rdf[rdf["pow_ev"] >= th], "pow_odds", "pow_won")
        by_ev_mult[key] = _summarize_bets(rdf[rdf["mul_ev"] >= th], "mul_odds", "mul_won")
        by_ev_power_bestsoft[key] = _summarize_bets(
            rdf[rdf["pow_avg_ev"] >= th], "pow_avg_odds", "pow_avg_won"
        )

    longshot_power = _summarize_bets(
        rdf[(rdf["pow_ev"] >= 0.02) & (rdf["pow_odds"] > 5.0)], "pow_odds", "pow_won"
    )
    longshot_mult = _summarize_bets(
        rdf[(rdf["mul_ev"] >= 0.02) & (rdf["mul_odds"] > 5.0)], "mul_odds", "mul_won"
    )

    by_league = {
        lg: _summarize_bets(
            rdf[(rdf["league"] == lg) & (rdf["pow_ev"] >= 0.02)], "pow_odds", "pow_won"
        )
        for lg in target_leagues
    }
    by_bucket = {
        b: _summarize_bets(
            rdf[(rdf["pow_bucket"] == b) & (rdf["pow_ev"] >= 0.02)], "pow_odds", "pow_won"
        )
        for b in ("<2.0", "2.0-3.5", "3.5-6.0", ">6.0")
    }

    report = {
        "updated_at": datetime.now(timezone.utc).isoformat(),
        "total_matches": int(len(rdf)),
        "leagues": target_leagues,
        "seasons_used": seasons_used,
        "power_vs_multiplicative_ev_tiers": {
            "power_b365": by_ev_power,
            "multiplicative_b365": by_ev_mult,
            "power_max_b365_avg": by_ev_power_bestsoft,
        },
        "longshot_gt5_ev2": {
            "power": longshot_power,
            "multiplicative": longshot_mult,
            "false_positive_reduction_bets": longshot_mult["bets"] - longshot_power["bets"],
        },
        "by_league_ev2_power_b365": by_league,
        "by_odds_bucket_ev2_power_b365": by_bucket,
    }

    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    if output_path == OUTPUT_PATH:
        live_dash: dict[str, Any] | None = None
        if DEFAULT_LIVE_JSON.exists():
            try:
                live_dash = json.loads(DEFAULT_LIVE_JSON.read_text(encoding="utf-8"))
            except Exception:  # noqa: BLE001
                live_dash = None
        export_mode1_report(report, live_dashboard=live_dash)
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description="Run Mode 1 multi-league soft-vs-sharp proxy backtest.")
    parser.add_argument("--leagues", nargs="+", default=None)
    args = parser.parse_args()
    rep = run_proxy_backtest(leagues=args.leagues)
    print(f"Mode 1 Proxy Backtest complete: total_matches={rep['total_matches']}")
    print("Longshot (>5.0, EV>=2%) Power vs Multiplicative:", rep["longshot_gt5_ev2"])
    print("By EV tier (Power B365):", rep["power_vs_multiplicative_ev_tiers"]["power_b365"])
    print("By League (EV>=2%):", rep["by_league_ev2_power_b365"])
    print("By Odds Bucket (EV>=2%):", rep["by_odds_bucket_ev2_power_b365"])


if __name__ == "__main__":
    main()
