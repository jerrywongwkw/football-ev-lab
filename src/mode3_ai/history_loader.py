"""Historical match & closing odds loader (football-data.co.uk)."""

from __future__ import annotations

import argparse
from datetime import datetime, timedelta
import io
import logging
from pathlib import Path
import time
from typing import Any

import numpy as np
import pandas as pd
import requests

from src.common.leagues_config import get_league_config

logger = logging.getLogger(__name__)

SEASONS = ["2223", "2324", "2425", "2526", "2627"]
BASE_URL = "https://www.football-data.co.uk/mmz4281"
HISTORY_DIR = Path("data/history")

_HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; FootballEVLab/1.0)"}


def _pick_first_numeric(df: pd.DataFrame, candidates: list[str]) -> pd.Series:
    out = pd.Series(np.nan, index=df.index, dtype=float)
    for col in candidates:
        if col in df.columns:
            vals = pd.to_numeric(df[col], errors="coerce")
            out = out.fillna(vals)
    return out


def _parse_dates(series: pd.Series) -> pd.Series:
    s = series.astype(str).str.strip()
    d1 = pd.to_datetime(s, format="%d/%m/%Y", errors="coerce")
    d2 = pd.to_datetime(s, format="%d/%m/%y", errors="coerce")
    d3 = pd.to_datetime(s, format="%Y-%m-%d", errors="coerce")
    return d1.fillna(d2).fillna(d3)


def normalize_football_data_df(raw: pd.DataFrame, season: str) -> pd.DataFrame:
    """Normalize raw football-data.co.uk CSV columns into unified schema."""
    if raw.empty or not {"Date", "HomeTeam", "AwayTeam", "FTHG", "FTAG", "FTR"} <= set(raw.columns):
        return pd.DataFrame()

    df = raw.copy()
    df["date_dt"] = _parse_dates(df["Date"])
    df["fthg"] = pd.to_numeric(df["FTHG"], errors="coerce")
    df["ftag"] = pd.to_numeric(df["FTAG"], errors="coerce")
    df["ftr"] = df["FTR"].astype(str).str.strip().str.upper()

    df = df.dropna(subset=["date_dt", "fthg", "ftag"])
    df = df[df["ftr"].isin(["H", "D", "A"])].copy()
    if df.empty:
        return pd.DataFrame()

    open_h = _pick_first_numeric(df, ["PSH", "AvgH", "B365H"])
    open_d = _pick_first_numeric(df, ["PSD", "AvgD", "B365D"])
    open_a = _pick_first_numeric(df, ["PSA", "AvgA", "B365A"])

    avg_h = _pick_first_numeric(df, ["AvgH", "B365H"]).fillna(open_h)
    avg_d = _pick_first_numeric(df, ["AvgD", "B365D"]).fillna(open_d)
    avg_a = _pick_first_numeric(df, ["AvgA", "B365A"]).fillna(open_a)

    close_h = _pick_first_numeric(df, ["PSCH", "AvgCH", "B365CH"]).fillna(open_h)
    close_d = _pick_first_numeric(df, ["PSCD", "AvgCD", "B365CD"]).fillna(open_d)
    close_a = _pick_first_numeric(df, ["PSCA", "AvgCA", "B365CA"]).fillna(open_a)

    hs = _pick_first_numeric(df, ["HS"]).fillna(12.0)
    as_ = _pick_first_numeric(df, ["AS"]).fillna(10.0)
    hst = _pick_first_numeric(df, ["HST"]).fillna(4.0)
    ast = _pick_first_numeric(df, ["AST"]).fillna(3.5)
    hc = _pick_first_numeric(df, ["HC"]).fillna(5.0)
    ac = _pick_first_numeric(df, ["AC"]).fillna(4.5)

    open_o25 = _pick_first_numeric(df, ["P>2.5", "Avg>2.5", "B365>2.5"])
    open_u25 = _pick_first_numeric(df, ["P<2.5", "Avg<2.5", "B365<2.5"])
    close_o25 = _pick_first_numeric(df, ["PC>2.5", "AvgC>2.5", "B365C>2.5"]).fillna(open_o25)
    close_u25 = _pick_first_numeric(df, ["PC<2.5", "AvgC<2.5", "B365C<2.5"]).fillna(open_u25)

    ah_line = _pick_first_numeric(df, ["AHh", "AHCh"])
    open_ahh = _pick_first_numeric(df, ["PAHH", "AvgAHH", "B365AHH"])
    open_aha = _pick_first_numeric(df, ["PAHA", "AvgAHA", "B365AHA"])
    close_ah_line = _pick_first_numeric(df, ["AHCh", "AHh"]).fillna(ah_line)
    close_ahh = _pick_first_numeric(df, ["PCAHH", "AvgCAHH", "B365CAHH"]).fillna(open_ahh)
    close_aha = _pick_first_numeric(df, ["PCAHA", "AvgCAHA", "B365CAHA"]).fillna(open_aha)

    out = pd.DataFrame(
        {
            "season": season,
            "date": df["date_dt"].dt.strftime("%Y-%m-%d"),
            "home_team": df["HomeTeam"].astype(str).str.strip(),
            "away_team": df["AwayTeam"].astype(str).str.strip(),
            "fthg": df["fthg"].astype(int),
            "ftag": df["ftag"].astype(int),
            "ftr": df["ftr"],
            "hs": hs.round(1),
            "as_": as_.round(1),
            "hst": hst.round(1),
            "ast": ast.round(1),
            "hc": hc.round(1),
            "ac": ac.round(1),
            "open_h": open_h.round(3),
            "open_d": open_d.round(3),
            "open_a": open_a.round(3),
            "avg_h": avg_h.round(3),
            "avg_d": avg_d.round(3),
            "avg_a": avg_a.round(3),
            "close_h": close_h.round(3),
            "close_d": close_d.round(3),
            "close_a": close_a.round(3),
            "open_o25": open_o25.round(3),
            "open_u25": open_u25.round(3),
            "close_o25": close_o25.round(3),
            "close_u25": close_u25.round(3),
            "ah_line": ah_line.round(2),
            "open_ahh": open_ahh.round(3),
            "open_aha": open_aha.round(3),
            "close_ah_line": close_ah_line.round(2),
            "close_ahh": close_ahh.round(3),
            "close_aha": close_aha.round(3),
        }
    )
    out = out.dropna(subset=["open_h", "open_d", "open_a", "close_h", "close_d", "close_a"])
    return out


def get_mock_history_df(n_matches: int = 240) -> pd.DataFrame:
    """Generate deterministic chronological mock match history for tests/--mock."""
    rng = np.random.default_rng(42)
    teams = [
        "Arsenal",
        "Man City",
        "Liverpool",
        "Chelsea",
        "Newcastle",
        "Aston Villa",
        "Tottenham",
        "Brighton",
        "Man United",
        "West Ham",
    ]
    strength = {t: 1.0 - idx * 0.08 for idx, t in enumerate(teams)}
    start = datetime(2024, 8, 15)
    rows: list[dict[str, Any]] = []

    for i in range(n_matches):
        h_idx = i % len(teams)
        a_idx = (i + 1 + (i // len(teams)) % (len(teams) - 1)) % len(teams)
        ht, at = teams[h_idx], teams[a_idx]
        dt = start + timedelta(days=(i // 5) * 7)

        lam_h = max(0.5, 1.35 * (1.1 + strength[ht] - strength[at] * 0.6))
        lam_a = max(0.4, 1.15 * (1.0 + strength[at] - strength[ht] * 0.6))
        fthg = int(rng.poisson(lam_h))
        ftag = int(rng.poisson(lam_a))
        ftr = "H" if fthg > ftag else ("D" if fthg == ftag else "A")

        # True-ish odds + 4% overround
        p_h = min(0.75, max(0.15, 0.42 + 0.25 * (strength[ht] - strength[at])))
        p_d = 0.26
        p_a = max(0.10, 1.0 - p_h - p_d)
        oh = round(1.0 / (p_h * 1.04), 2)
        od = round(1.0 / (p_d * 1.04), 2)
        oa = round(1.0 / (p_a * 1.04), 2)
        ch = round(max(1.15, oh * float(rng.uniform(0.95, 1.05))), 2)
        cd = round(max(1.50, od * float(rng.uniform(0.96, 1.04))), 2)
        ca = round(max(1.15, oa * float(rng.uniform(0.95, 1.05))), 2)

        rows.append(
            {
                "season": "2425" if i < 120 else "2526",
                "date": dt.strftime("%Y-%m-%d"),
                "home_team": ht,
                "away_team": at,
                "fthg": fthg,
                "ftag": ftag,
                "ftr": ftr,
                "hs": int(max(3, round(lam_h * 8 + float(rng.normal(0, 2))))),
                "as_": int(max(3, round(lam_a * 8 + float(rng.normal(0, 2))))),
                "hst": int(max(1, round(lam_h * 3 + float(rng.normal(0, 1))))),
                "ast": int(max(1, round(lam_a * 3 + float(rng.normal(0, 1))))),
                "hc": int(max(1, round(lam_h * 4 + float(rng.normal(0, 1.5))))),
                "ac": int(max(1, round(lam_a * 4 + float(rng.normal(0, 1.5))))),
                "open_h": oh,
                "open_d": od,
                "open_a": oa,
                "avg_h": oh,
                "avg_d": od,
                "avg_a": oa,
                "close_h": ch,
                "close_d": cd,
                "close_a": ca,
                "open_o25": 1.88,
                "open_u25": 1.98,
                "close_o25": 1.88,
                "close_u25": 1.98,
                "ah_line": -0.25 if p_h >= 0.45 else 0.25,
                "open_ahh": 1.92,
                "open_aha": 1.94,
                "close_ah_line": -0.25 if p_h >= 0.45 else 0.25,
                "close_ahh": 1.92,
                "close_aha": 1.94,
            }
        )

    return pd.DataFrame(rows).sort_values("date").reset_index(drop=True)


def load_or_fetch_history(
    league_code: str = "EPL",
    seasons: list[str] | None = None,
    use_mock: bool = False,
    history_dir: Path = HISTORY_DIR,
) -> tuple[pd.DataFrame, str | None]:
    """Fetch football-data.co.uk seasons and cache to data/history/matches_{league}.csv.

    Never overwrites an existing valid cache with an empty DataFrame on network failure.
    """
    cfg = get_league_config(league_code)
    fd_code = cfg["football_data"]
    cache_path = history_dir / f"matches_{league_code.lower()}.csv"

    if use_mock:
        df_mock = get_mock_history_df()
        return df_mock, None

    target_seasons = seasons or SEASONS
    frames: list[pd.DataFrame] = []
    errors: list[str] = []
    proxy_cache_dir = history_dir / "proxy_cache"

    for idx, season in enumerate(target_seasons):
        raw: pd.DataFrame | None = None
        url = f"{BASE_URL}/{season}/{fd_code}.csv"
        try:
            if idx > 0:
                time.sleep(0.2)
            resp = requests.get(url, headers=_HEADERS, timeout=20)
            resp.raise_for_status()
            text = resp.content.decode("utf-8-sig", errors="replace")
            raw = pd.read_csv(io.StringIO(text))
        except Exception as exc:  # noqa: BLE001
            local_raw = proxy_cache_dir / f"{fd_code}_{season}.csv"
            if local_raw.exists():
                try:
                    raw = pd.read_csv(local_raw, encoding="utf-8-sig")
                except Exception:  # noqa: BLE001
                    raw = None
            if raw is None:
                err = f"Season {season} ({url}): {exc}"
                logger.warning(err)
                errors.append(err)

        if raw is not None and not raw.empty:
            norm = normalize_football_data_df(raw, season)
            if not norm.empty:
                frames.append(norm)

    if frames:
        merged = (
            pd.concat(frames, ignore_index=True)
            .drop_duplicates(subset=["date", "home_team", "away_team"], keep="last")
            .sort_values(["date", "home_team"])
            .reset_index(drop=True)
        )
        history_dir.mkdir(parents=True, exist_ok=True)
        merged.to_csv(cache_path, index=False, encoding="utf-8")
        return merged, ("; ".join(errors) if errors else None)

    if cache_path.exists():
        try:
            cached = pd.read_csv(cache_path)
            if not cached.empty:
                return cached, f"Network failed, loaded cached CSV ({'; '.join(errors)})"
        except Exception:  # noqa: BLE001
            pass

    return pd.DataFrame(), "; ".join(errors) or "No historical data fetched."


def main() -> None:
    parser = argparse.ArgumentParser(description="Fetch football-data.co.uk history.")
    parser.add_argument("--league", default="EPL")
    parser.add_argument("--mock", action="store_true")
    args = parser.parse_args()
    df, err = load_or_fetch_history(args.league, use_mock=args.mock)
    seasons_found = sorted(df["season"].astype(str).unique().tolist()) if not df.empty else []
    print(f"Loaded {len(df)} matches for {args.league}, seasons={seasons_found}, err={err}")


if __name__ == "__main__":
    main()
