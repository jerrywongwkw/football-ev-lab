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

from src.common.devig import calc_clv
from src.common.match_db import settle_asian_handicap
from src.common.report_exporter import (
    DEFAULT_LIVE_JSON,
    export_mode1_ah_ou_report,
    export_mode1_report,
)
from src.mode1_odds.devig import (
    calc_ev,
    devig_multiplicative,
    devig_power_safe,
)

logger = logging.getLogger(__name__)

LEAGUES = ["E0", "D1", "SP1", "I1", "F1", "E1"]
CORE_3_LEAGUES = ["E0", "SP1", "D1"]
SEASONS = ["1819", "1920", "2021", "2122", "2223", "2324", "2425", "2526"]
BASE_URL = "https://www.football-data.co.uk/mmz4281"
CACHE_DIR = Path("data/history/proxy_cache")
OUTPUT_PATH = Path("data/history/mode1_proxy_backtest.json")
AH_OU_OUTPUT_PATH = Path("data/history/mode1_ah_ou_backtest.json")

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


def _extract_ah_rows(df: pd.DataFrame, league: str, season: str) -> list[dict[str, Any]]:
    """Extract strictly opening-vs-opening Asian Handicap rows (PAHH/PAHA vs B365AHH/AHA)."""
    req = {"FTHG", "FTAG", "AHh", "PAHH", "PAHA", "B365AHH", "B365AHA"}
    if df.empty or not req <= set(df.columns):
        return []

    work = df.copy()
    num_cols = ["FTHG", "FTAG", "AHh", "PAHH", "PAHA", "B365AHH", "B365AHA"]
    has_avg = {"AvgAHH", "AvgAHA"} <= set(work.columns)
    has_close = {"AHCh", "PCAHH", "PCAHA"} <= set(work.columns)
    for col in num_cols + (["AvgAHH", "AvgAHA"] if has_avg else []) + (["AHCh", "PCAHH", "PCAHA"] if has_close else []):
        work[col] = pd.to_numeric(work[col], errors="coerce")
    work = work.dropna(subset=num_cols)

    rows: list[dict[str, Any]] = []
    for r in work.itertuples(index=False):
        pin = [float(r.PAHH), float(r.PAHA)]
        b365 = [float(r.B365AHH), float(r.B365AHA)]
        if any(o <= 1.01 for o in pin + b365):
            continue

        ah_line = float(r.AHh)
        hg, ag = int(r.FTHG), int(r.FTAG)
        p_pow = devig_power_safe(pin)

        if has_avg and pd.notna(r.AvgAHH) and pd.notna(r.AvgAHA):
            max_soft = [max(b365[0], float(r.AvgAHH)), max(b365[1], float(r.AvgAHA))]
        else:
            max_soft = b365

        ev_h, ev_a = calc_ev(p_pow[0], b365[0]), calc_ev(p_pow[1], b365[1])
        idx = 0 if ev_h >= ev_a else 1
        best_ev = max(ev_h, ev_a)
        sel = "H" if idx == 0 else "A"
        bet_odds = b365[idx]
        out_str, pnl = settle_asian_handicap(hg, ag, ah_line, sel, bet_odds, stake=1.0)

        ev_mh, ev_ma = calc_ev(p_pow[0], max_soft[0]), calc_ev(p_pow[1], max_soft[1])
        m_idx = 0 if ev_mh >= ev_ma else 1
        m_ev = max(ev_mh, ev_ma)
        m_sel = "H" if m_idx == 0 else "A"
        m_odds = max_soft[m_idx]
        m_out, m_pnl = settle_asian_handicap(hg, ag, ah_line, m_sel, m_odds, stake=1.0)

        clv_pct = None
        m_clv_pct = None
        if (
            has_close
            and pd.notna(r.AHCh)
            and pd.notna(r.PCAHH)
            and pd.notna(r.PCAHA)
            and abs(float(r.AHCh) - ah_line) < 1e-6
            and min(float(r.PCAHH), float(r.PCAHA)) > 1.01
        ):
            cp = devig_power_safe([float(r.PCAHH), float(r.PCAHA)])
            clv_pct = calc_clv(bet_odds, 1.0 / max(cp[idx], 1e-9)) * 100.0
            m_clv_pct = calc_clv(m_odds, 1.0 / max(cp[m_idx], 1e-9)) * 100.0

        line_type = "quarter" if abs(round(ah_line * 4) % 2) == 1 else "half_or_whole"
        rows.append(
            {
                "league": league,
                "season": season,
                "line_type": line_type,
                "ev": best_ev,
                "odds": bet_odds,
                "pnl": pnl,
                "won_or_half": int(out_str in {"WIN", "HALF_WIN"}),
                "is_push": int(out_str == "PUSH"),
                "clv_pct": clv_pct,
                "max_ev": m_ev,
                "max_odds": m_odds,
                "max_pnl": m_pnl,
                "max_won_or_half": int(m_out in {"WIN", "HALF_WIN"}),
                "max_push": int(m_out == "PUSH"),
                "max_clv_pct": m_clv_pct,
            }
        )
    return rows


def _extract_ou_rows(df: pd.DataFrame, league: str, season: str) -> list[dict[str, Any]]:
    """Extract strictly opening-vs-opening O/U 2.5 rows (P>2.5/P<2.5 vs B365>2.5/B365<2.5)."""
    req = {"FTHG", "FTAG", "P>2.5", "P<2.5", "B365>2.5", "B365<2.5"}
    if df.empty or not req <= set(df.columns):
        return []

    work = df.copy()
    num_cols = ["FTHG", "FTAG", "P>2.5", "P<2.5", "B365>2.5", "B365<2.5"]
    has_avg = {"Avg>2.5", "Avg<2.5"} <= set(work.columns)
    has_close = {"PC>2.5", "PC<2.5"} <= set(work.columns)
    for col in num_cols + (["Avg>2.5", "Avg<2.5"] if has_avg else []) + (["PC>2.5", "PC<2.5"] if has_close else []):
        work[col] = pd.to_numeric(work[col], errors="coerce")
    work = work.dropna(subset=num_cols)

    rows: list[dict[str, Any]] = []
    for _, raw in work.iterrows():
        pin = [float(raw["P>2.5"]), float(raw["P<2.5"])]
        b365 = [float(raw["B365>2.5"]), float(raw["B365<2.5"])]
        if any(o <= 1.01 for o in pin + b365):
            continue

        tot = int(raw["FTHG"]) + int(raw["FTAG"])
        actual_idx = 0 if tot >= 3 else 1
        p_pow = devig_power_safe(pin)

        if has_avg and pd.notna(raw["Avg>2.5"]) and pd.notna(raw["Avg<2.5"]):
            max_soft = [max(b365[0], float(raw["Avg>2.5"])), max(b365[1], float(raw["Avg<2.5"]))]
        else:
            max_soft = b365

        ev_o, ev_u = calc_ev(p_pow[0], b365[0]), calc_ev(p_pow[1], b365[1])
        idx = 0 if ev_o >= ev_u else 1
        best_ev = max(ev_o, ev_u)
        bet_odds = b365[idx]
        won = int(idx == actual_idx)
        pnl = (bet_odds - 1.0) if won else -1.0

        ev_mo, ev_mu = calc_ev(p_pow[0], max_soft[0]), calc_ev(p_pow[1], max_soft[1])
        m_idx = 0 if ev_mo >= ev_mu else 1
        m_ev = max(ev_mo, ev_mu)
        m_odds = max_soft[m_idx]
        m_won = int(m_idx == actual_idx)
        m_pnl = (m_odds - 1.0) if m_won else -1.0

        clv_pct = None
        m_clv_pct = None
        if (
            has_close
            and pd.notna(raw["PC>2.5"])
            and pd.notna(raw["PC<2.5"])
            and min(float(raw["PC>2.5"]), float(raw["PC<2.5"])) > 1.01
        ):
            cp = devig_power_safe([float(raw["PC>2.5"]), float(raw["PC<2.5"])])
            clv_pct = calc_clv(bet_odds, 1.0 / max(cp[idx], 1e-9)) * 100.0
            m_clv_pct = calc_clv(m_odds, 1.0 / max(cp[m_idx], 1e-9)) * 100.0

        rows.append(
            {
                "league": league,
                "season": season,
                "side": "OVER" if idx == 0 else "UNDER",
                "ev": best_ev,
                "odds": bet_odds,
                "pnl": pnl,
                "won": won,
                "clv_pct": clv_pct,
                "max_side": "OVER" if m_idx == 0 else "UNDER",
                "max_ev": m_ev,
                "max_odds": m_odds,
                "max_pnl": m_pnl,
                "max_won": m_won,
                "max_clv_pct": m_clv_pct,
            }
        )
    return rows


def _summarize_ah_ou_slice(
    sub: pd.DataFrame,
    *,
    is_ah: bool,
    odds_col: str = "odds",
    pnl_col: str = "pnl",
    win_col: str = "won_or_half",
    push_col: str = "is_push",
    clv_col: str = "clv_pct",
) -> dict[str, Any]:
    n = int(len(sub))
    if n == 0:
        base = {"bets": 0, "avg_odds": 0.0, "roi_pct": 0.0, "avg_clv_pct": None}
        if is_ah:
            base.update({"win_or_half_rate_pct": 0.0, "pushes": 0})
        else:
            base["win_rate_pct"] = 0.0
        return base

    wins = int(sub[win_col].sum())
    pnl = float(sub[pnl_col].sum())
    clvs = sub[clv_col].dropna()
    avg_clv = round(float(clvs.mean()), 2) if len(clvs) > 0 else None
    out: dict[str, Any] = {
        "bets": n,
        "avg_odds": round(float(sub[odds_col].mean()), 3),
        "roi_pct": round(pnl / n * 100.0, 2),
        "avg_clv_pct": avg_clv,
    }
    if is_ah:
        out["win_or_half_rate_pct"] = round(wins / n * 100.0, 2)
        out["pushes"] = int(sub[push_col].sum())
    else:
        out["win_rate_pct"] = round(wins / n * 100.0, 2)
    return out


def run_ah_ou_proxy_backtest(
    leagues: list[str] | None = None,
    seasons: list[str] | None = None,
    cache_dir: Path = CACHE_DIR,
    output_path: Path = AH_OU_OUTPUT_PATH,
) -> dict[str, Any]:
    """Run strictly opening-vs-opening AH & O/U 2.5 proxy backtest with Core-3 focus."""
    target_leagues = leagues or LEAGUES
    target_seasons = seasons or SEASONS

    ah_rows: list[dict[str, Any]] = []
    ou_rows: list[dict[str, Any]] = []
    seasons_used: dict[str, list[str]] = {}
    for lg in target_leagues:
        seasons_used[lg] = []
        for s in target_seasons:
            df_raw = _fetch_or_load_csv(lg, s, cache_dir=cache_dir)
            ext_ah = _extract_ah_rows(df_raw, lg, s)
            ext_ou = _extract_ou_rows(df_raw, lg, s)
            if ext_ah or ext_ou:
                seasons_used[lg].append(s)
                ah_rows.extend(ext_ah)
                ou_rows.extend(ext_ou)

    ah_df = pd.DataFrame(ah_rows)
    ou_df = pd.DataFrame(ou_rows)
    core_set = set(CORE_3_LEAGUES)
    thresholds = (0.0, 0.01, 0.02, 0.03, 0.05)

    def _build_tiers(df_in: pd.DataFrame, is_ah: bool, use_max: bool = False) -> dict[str, Any]:
        ev_c = "max_ev" if use_max else "ev"
        odds_c = "max_odds" if use_max else "odds"
        pnl_c = "max_pnl" if use_max else "pnl"
        win_c = ("max_won_or_half" if is_ah else "max_won") if use_max else ("won_or_half" if is_ah else "won")
        push_c = "max_push" if use_max else "is_push"
        clv_c = "max_clv_pct" if use_max else "clv_pct"
        res: dict[str, Any] = {}
        for th in thresholds:
            k = f"ev_{int(round(th * 100))}"
            sub = df_in[df_in[ev_c] >= th] if not df_in.empty else df_in
            res[k] = _summarize_ah_ou_slice(
                sub,
                is_ah=is_ah,
                odds_col=odds_c,
                pnl_col=pnl_c,
                win_col=win_c,
                push_col=push_c,
                clv_col=clv_c,
            )
        return res

    ah_core = ah_df[ah_df["league"].isin(core_set)] if not ah_df.empty else ah_df
    ou_core = ou_df[ou_df["league"].isin(core_set)] if not ou_df.empty else ou_df

    report = {
        "updated_at": datetime.now(timezone.utc).isoformat(),
        "leagues": target_leagues,
        "core_3_leagues": CORE_3_LEAGUES,
        "seasons_used": seasons_used,
        "ah": {
            "total_matches": int(len(ah_df)),
            "core_3_matches": int(len(ah_core)),
            "core_3_tiers": _build_tiers(ah_core, is_ah=True),
            "core_3_max_soft_tiers": _build_tiers(ah_core, is_ah=True, use_max=True),
            "all_6_tiers": _build_tiers(ah_df, is_ah=True),
            "core_3_by_league": {
                lg: {
                    "ev_0": _summarize_ah_ou_slice(ah_df[(ah_df["league"] == lg) & (ah_df["ev"] >= 0.0)] if not ah_df.empty else ah_df, is_ah=True),
                    "ev_2": _summarize_ah_ou_slice(ah_df[(ah_df["league"] == lg) & (ah_df["ev"] >= 0.02)] if not ah_df.empty else ah_df, is_ah=True),
                }
                for lg in CORE_3_LEAGUES
                if lg in target_leagues
            },
            "all_by_league_ev2": {
                lg: _summarize_ah_ou_slice(ah_df[(ah_df["league"] == lg) & (ah_df["ev"] >= 0.02)] if not ah_df.empty else ah_df, is_ah=True)
                for lg in target_leagues
            },
            "core_3_by_line_type": {
                lt: {
                    "ev_0": _summarize_ah_ou_slice(ah_core[(ah_core["line_type"] == lt) & (ah_core["ev"] >= 0.0)] if not ah_core.empty else ah_core, is_ah=True),
                    "ev_2": _summarize_ah_ou_slice(ah_core[(ah_core["line_type"] == lt) & (ah_core["ev"] >= 0.02)] if not ah_core.empty else ah_core, is_ah=True),
                }
                for lt in ("quarter", "half_or_whole")
            },
            "all_6_by_line_type": {
                lt: {
                    "ev_0": _summarize_ah_ou_slice(ah_df[(ah_df["line_type"] == lt) & (ah_df["ev"] >= 0.0)] if not ah_df.empty else ah_df, is_ah=True),
                    "ev_2": _summarize_ah_ou_slice(ah_df[(ah_df["line_type"] == lt) & (ah_df["ev"] >= 0.02)] if not ah_df.empty else ah_df, is_ah=True),
                }
                for lt in ("quarter", "half_or_whole")
            },
        },
        "ou25": {
            "total_matches": int(len(ou_df)),
            "core_3_matches": int(len(ou_core)),
            "core_3_tiers": _build_tiers(ou_core, is_ah=False),
            "core_3_max_soft_tiers": _build_tiers(ou_core, is_ah=False, use_max=True),
            "all_6_tiers": _build_tiers(ou_df, is_ah=False),
            "core_3_by_league": {
                lg: {
                    "ev_0": _summarize_ah_ou_slice(ou_df[(ou_df["league"] == lg) & (ou_df["ev"] >= 0.0)] if not ou_df.empty else ou_df, is_ah=False, win_col="won"),
                    "ev_2": _summarize_ah_ou_slice(ou_df[(ou_df["league"] == lg) & (ou_df["ev"] >= 0.02)] if not ou_df.empty else ou_df, is_ah=False, win_col="won"),
                }
                for lg in CORE_3_LEAGUES
                if lg in target_leagues
            },
            "all_by_league_ev2": {
                lg: _summarize_ah_ou_slice(ou_df[(ou_df["league"] == lg) & (ou_df["ev"] >= 0.02)] if not ou_df.empty else ou_df, is_ah=False, win_col="won")
                for lg in target_leagues
            },
            "core_3_by_side": {
                s: {
                    "ev_0": _summarize_ah_ou_slice(ou_core[(ou_core["side"] == s) & (ou_core["ev"] >= 0.0)] if not ou_core.empty else ou_core, is_ah=False, win_col="won"),
                    "ev_2": _summarize_ah_ou_slice(ou_core[(ou_core["side"] == s) & (ou_core["ev"] >= 0.02)] if not ou_core.empty else ou_core, is_ah=False, win_col="won"),
                }
                for s in ("OVER", "UNDER")
            },
            "all_6_by_side": {
                s: {
                    "ev_0": _summarize_ah_ou_slice(ou_df[(ou_df["side"] == s) & (ou_df["ev"] >= 0.0)] if not ou_df.empty else ou_df, is_ah=False, win_col="won"),
                    "ev_2": _summarize_ah_ou_slice(ou_df[(ou_df["side"] == s) & (ou_df["ev"] >= 0.02)] if not ou_df.empty else ou_df, is_ah=False, win_col="won"),
                }
                for s in ("OVER", "UNDER")
            },
        },
    }

    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    if output_path == AH_OU_OUTPUT_PATH:
        export_mode1_ah_ou_report(report)
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description="Run Mode 1 multi-league soft-vs-sharp proxy backtest.")
    parser.add_argument("--leagues", nargs="+", default=None)
    args = parser.parse_args()
    rep = run_proxy_backtest(leagues=args.leagues)
    ao = run_ah_ou_proxy_backtest(leagues=args.leagues)
    print(f"Mode 1 Proxy Backtest complete: total_matches={rep['total_matches']}")
    print("Longshot (>5.0, EV>=2%) Power vs Multiplicative:", rep["longshot_gt5_ev2"])
    print("By EV tier (Power B365):", rep["power_vs_multiplicative_ev_tiers"]["power_b365"])
    print("By League (EV>=2%):", rep["by_league_ev2_power_b365"])
    print("By Odds Bucket (EV>=2%):", rep["by_odds_bucket_ev2_power_b365"])
    print(f"Mode 1 AH/OU Backtest complete: AH={ao['ah']['total_matches']} (Core3={ao['ah']['core_3_matches']}), OU={ao['ou25']['total_matches']} (Core3={ao['ou25']['core_3_matches']})")
    print("AH Core3 EV tiers:", ao["ah"]["core_3_tiers"])
    print("OU25 Core3 EV tiers:", ao["ou25"]["core_3_tiers"])


if __name__ == "__main__":
    main()
