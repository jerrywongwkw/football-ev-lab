"""Leak-free GW-by-GW backtest for Mode 2 (FPL GW 1..k-1 ratings + Dixon-Coles)."""

from __future__ import annotations

import argparse
import csv
from datetime import datetime, timezone
import json
import logging
import math
from pathlib import Path
from typing import Any

import numpy as np
import requests

from src.common.devig import calc_ev
from src.common.match_db import DEFAULT_DB_DIR, RESULTS_CSV, make_match_key, settle_asian_handicap
from src.common.report_exporter import export_mode2_report
from src.mode1_odds.devig import devig_power_safe
from src.mode1_odds.team_matcher import normalize_team_name, teams_match
from src.mode2_players.match_predictor import (
    dixon_coles_matrix,
    matrix_to_markets,
    ratings_to_lambdas,
)
from src.mode2_players.rating_engine import compute_team_ratings, map_position, score_players

logger = logging.getLogger(__name__)

FPL_BOOTSTRAP_URL = "https://fantasy.premierleague.com/api/bootstrap-static/"
FPL_FIXTURES_URL = "https://fantasy.premierleague.com/api/fixtures/"
FPL_GW_LIVE_URL = "https://fantasy.premierleague.com/api/event/{gw}/live/"
DEFAULT_FPL_CACHE_PATH = Path("data/history/fpl_gw_cache_2627.json")
DEFAULT_MODE2_BACKTEST_PATH = Path("data/history/mode2_backtest_2627.json")
_HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; FootballEVLab/1.0)"}

_ELEMENT_TYPE_MAP = {1: "GK", 2: "D", 3: "M", 4: "F"}

_SUM_STAT_FIELDS = (
    "minutes",
    "goals_scored",
    "assists",
    "clean_sheets",
    "goals_conceded",
    "own_goals",
    "penalties_saved",
    "penalties_missed",
    "yellow_cards",
    "red_cards",
    "saves",
    "bps",
    "creativity",
    "threat",
    "clearances_blocks_interceptions",
    "recoveries",
    "tackles",
    "defensive_contribution",
    "expected_goals",
    "expected_assists",
    "expected_goals_conceded",
)


def fetch_and_cache_fpl_season(
    cache_path: Path = DEFAULT_FPL_CACHE_PATH,
    refresh: bool = False,
) -> dict[str, Any]:
    """Fetch FPL bootstrap-static, fixtures, and finished GW live stats with local cache."""
    cached: dict[str, Any] = {}
    if cache_path.exists() and not refresh:
        try:
            cached = json.loads(cache_path.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            cached = {}

    if cached and not refresh and cached.get("gw_live") and cached.get("fixtures"):
        return cached

    bs = requests.get(FPL_BOOTSTRAP_URL, headers=_HEADERS, timeout=20).json()
    fx = requests.get(FPL_FIXTURES_URL, headers=_HEADERS, timeout=20).json()

    teams_by_id = {
        int(t["id"]): str(t.get("name") or "")
        for t in (bs.get("teams") or [])
    }
    players_meta: dict[str, dict[str, Any]] = {}
    for el in bs.get("elements") or []:
        eid = str(el["id"])
        first = str(el.get("first_name") or "").strip()
        second = str(el.get("second_name") or "").strip()
        full_name = f"{first} {second}".strip() or str(el.get("web_name") or eid)
        players_meta[eid] = {
            "id": int(el["id"]),
            "player_name": full_name,
            "web_name": str(el.get("web_name") or full_name),
            "team_id": int(el.get("team") or 0),
            "team_title": teams_by_id.get(int(el.get("team") or 0), ""),
            "position": _ELEMENT_TYPE_MAP.get(int(el.get("element_type") or 3), "M"),
        }

    finished_gws = sorted(
        int(e["id"]) for e in (bs.get("events") or []) if e.get("finished")
    )
    gw_live: dict[str, dict[str, dict[str, float]]] = dict(cached.get("gw_live") or {})
    for gw in finished_gws:
        gw_key = str(gw)
        if gw_key in gw_live and not refresh:
            continue
        resp = requests.get(FPL_GW_LIVE_URL.format(gw=gw), headers=_HEADERS, timeout=20)
        resp.raise_for_status()
        live_json = resp.json()
        gw_map: dict[str, dict[str, float]] = {}
        for el in live_json.get("elements") or []:
            eid = str(el["id"])
            st = el.get("stats") or {}
            if float(st.get("minutes") or 0) <= 0 and float(st.get("starts") or 0) <= 0:
                continue
            compact = {"starts": float(st.get("starts") or 0)}
            for fld in _SUM_STAT_FIELDS:
                compact[fld] = float(st.get(fld) or 0.0)
            gw_map[eid] = compact
        gw_live[gw_key] = gw_map

    compact_fixtures = [
        {
            "id": int(f["id"]),
            "event": int(f["event"]),
            "kickoff_time": str(f.get("kickoff_time") or ""),
            "team_h": int(f["team_h"]),
            "team_a": int(f["team_a"]),
            "team_h_name": teams_by_id.get(int(f["team_h"]), ""),
            "team_a_name": teams_by_id.get(int(f["team_a"]), ""),
            "team_h_score": int(f["team_h_score"]) if f.get("team_h_score") is not None else None,
            "team_a_score": int(f["team_a_score"]) if f.get("team_a_score") is not None else None,
            "finished": bool(f.get("finished")),
        }
        for f in fx
        if f.get("finished") and f.get("event") is not None
    ]

    payload = {
        "fetched_at": datetime.now(timezone.utc).isoformat(),
        "teams_by_id": {str(k): v for k, v in teams_by_id.items()},
        "players_meta": players_meta,
        "finished_gws": finished_gws,
        "fixtures": compact_fixtures,
        "gw_live": gw_live,
    }
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    cache_path.write_text(
        json.dumps(payload, ensure_ascii=False, separators=(",", ":")),
        encoding="utf-8",
    )
    return payload


def aggregate_players_before_gw(
    fpl_data: dict[str, Any],
    eval_gw: int,
) -> tuple[list[dict[str, Any]], int]:
    """Aggregate cumulative FPL stats strictly from GW 1 .. eval_gw - 1 (no leakage)."""
    players_meta: dict[str, dict[str, Any]] = fpl_data.get("players_meta") or {}
    gw_live: dict[str, dict[str, dict[str, float]]] = fpl_data.get("gw_live") or {}

    sums: dict[str, dict[str, float]] = {}
    max_gw_used = 0
    for gw_str, elements in gw_live.items():
        gw_num = int(gw_str)
        if gw_num >= eval_gw:
            continue
        max_gw_used = max(max_gw_used, gw_num)
        for eid, st in elements.items():
            acc = sums.setdefault(eid, {fld: 0.0 for fld in _SUM_STAT_FIELDS})
            for fld in _SUM_STAT_FIELDS:
                acc[fld] += float(st.get(fld) or 0.0)

    if max_gw_used >= eval_gw:
        raise AssertionError(f"Data leakage: used GW {max_gw_used} >= eval_gw {eval_gw}")

    players: list[dict[str, Any]] = []
    for eid, meta in players_meta.items():
        acc = sums.get(eid)
        if not acc or acc["minutes"] <= 0:
            continue
        mins = acc["minutes"]
        factor = 90.0 / mins
        players.append(
            {
                "player_id": eid,
                "player_name": meta["player_name"],
                "web_name": meta["web_name"],
                "team_title": meta["team_title"],
                "position": meta["position"],
                "pos_group": map_position(meta["position"]),
                "status": "a",
                "chance_of_playing_next_round": 100,
                "minutes": round(mins, 1),
                "goals": int(round(acc["goals_scored"])),
                "assists": int(round(acc["assists"])),
                "xG": round(acc["expected_goals"], 4),
                "xg_fpl": round(acc["expected_goals"], 4),
                "xA": round(acc["expected_assists"], 4),
                "xGConceded": round(acc["expected_goals_conceded"], 4),
                "goals_conceded": int(round(acc["goals_conceded"])),
                "clean_sheets": int(round(acc["clean_sheets"])),
                "saves": int(round(acc["saves"])),
                "penalties_saved": int(round(acc["penalties_saved"])),
                "bps": round(acc["bps"], 1),
                "creativity": round(acc["creativity"], 2),
                "threat": round(acc["threat"], 2),
                "defensive_contribution_per_90": round(acc["defensive_contribution"] * factor, 3),
                "clearances_blocks_interceptions": int(round(acc["clearances_blocks_interceptions"])),
                "tackles": int(round(acc["tackles"])),
                "recoveries": int(round(acc["recoveries"])),
                "yellow_cards": int(round(acc["yellow_cards"])),
                "red_cards": int(round(acc["red_cards"])),
                "own_goals": int(round(acc["own_goals"])),
                "penalties_missed": int(round(acc["penalties_missed"])),
                "source": "fpl_gw_cum",
            }
        )
    return players, max_gw_used


def _extract_gw_starters(
    fpl_data: dict[str, Any], eval_gw: int, team_title: str
) -> list[str] | None:
    """Identify the matchday starting XI names for a team in eval_gw (no stat leakage)."""
    players_meta: dict[str, dict[str, Any]] = fpl_data.get("players_meta") or {}
    gw_map = (fpl_data.get("gw_live") or {}).get(str(eval_gw)) or {}
    norm_team = normalize_team_name(team_title)
    starters: list[str] = []
    for eid, st in gw_map.items():
        meta = players_meta.get(eid)
        if not meta:
            continue
        if normalize_team_name(meta.get("team_title", "")) != norm_team:
            continue
        if float(st.get("starts") or 0) >= 1.0:
            starters.append(meta["player_name"])
    return starters if len(starters) >= 5 else None


def ah_expected_from_matrix(
    matrix: np.ndarray,
    ah_line: float,
    odds_h: float,
    odds_a: float,
) -> dict[str, float]:
    """Compute exact expected EV% and win/half-win probability for Home/Away AH sides."""
    rows, cols = matrix.shape
    ev_h = 0.0
    ev_a = 0.0
    p_win_h = 0.0
    p_win_a = 0.0
    for i in range(rows):
        for j in range(cols):
            p = float(matrix[i, j])
            if p <= 0:
                continue
            out_h, pnl_h = settle_asian_handicap(i, j, ah_line, "H", odds_h, stake=1.0)
            out_a, pnl_a = settle_asian_handicap(i, j, ah_line, "A", odds_a, stake=1.0)
            ev_h += p * pnl_h
            ev_a += p * pnl_a
            if out_h in {"WIN", "HALF_WIN"}:
                p_win_h += p
            if out_a in {"WIN", "HALF_WIN"}:
                p_win_a += p
    return {
        "ev_h_pct": round(ev_h * 100.0, 2),
        "ev_a_pct": round(ev_a * 100.0, 2),
        "p_win_or_half_h": round(p_win_h, 4),
        "p_win_or_half_a": round(p_win_a, 4),
    }


def _load_db_results_for_season(db_dir: Path, season: str) -> list[dict[str, str]]:
    res_path = db_dir / RESULTS_CSV
    if not res_path.exists():
        return []
    with res_path.open("r", encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f))
    return [r for r in rows if str(r.get("season") or "") == str(season)]


def _date_close(d1: str, d2: str, max_days: int = 2) -> bool:
    try:
        dt1 = datetime.strptime(d1[:10], "%Y-%m-%d")
        dt2 = datetime.strptime(d2[:10], "%Y-%m-%d")
        return abs((dt1 - dt2).days) <= max_days
    except ValueError:
        return False


def _match_db_row(
    fx: dict[str, Any],
    by_key: dict[str, dict[str, str]],
    season_rows: list[dict[str, str]],
) -> dict[str, str] | None:
    ko_date = str(fx.get("kickoff_time") or "")[:10]
    home = str(fx.get("team_h_name") or "")
    away = str(fx.get("team_a_name") or "")
    mk = make_match_key(ko_date, home, away)
    if mk in by_key:
        return by_key[mk]
    for r in season_rows:
        if (
            teams_match(home, r.get("home_team", ""))
            and teams_match(away, r.get("away_team", ""))
            and _date_close(ko_date, r.get("match_date", ""))
        ):
            return r
    return None


def _safe_float(v: Any) -> float | None:
    if v in (None, ""):
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _summarize_bet_list(bets: list[dict[str, Any]]) -> dict[str, Any]:
    n = len(bets)
    if n == 0:
        return {"bets": 0, "win_rate_pct": 0.0, "roi_pct": 0.0}
    wins = sum(1 for b in bets if b["won_or_half"])
    pnl = sum(b["pnl"] for b in bets)
    return {
        "bets": n,
        "win_rate_pct": round(wins / n * 100.0, 2),
        "roi_pct": round(pnl / n * 100.0, 2),
    }


def _brier_multiclass(probs: list[float], outcome_idx: int) -> float:
    return sum((probs[i] - (1.0 if i == outcome_idx else 0.0)) ** 2 for i in range(3))


def run_mode2_backtest(
    season: str = "2627",
    warmup_gws: int = 5,
    db_dir: Path = DEFAULT_DB_DIR,
    cache_path: Path = DEFAULT_FPL_CACHE_PATH,
    output_json: Path = DEFAULT_MODE2_BACKTEST_PATH,
    export_report: bool = True,
    refresh: bool = False,
    fpl_data: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Run Mode 2 GW-by-GW leak-free backtest and evaluate against matches_results.csv."""
    data = fpl_data if fpl_data is not None else fetch_and_cache_fpl_season(cache_path=cache_path, refresh=refresh)
    season_rows = _load_db_results_for_season(db_dir, season)
    by_key = {r["match_key"]: r for r in season_rows if r.get("match_key")}

    finished_gws = sorted(int(g) for g in (data.get("finished_gws") or []))
    eval_gws = [g for g in finished_gws if g > warmup_gws]
    fixtures_by_gw: dict[int, list[dict[str, Any]]] = {}
    for fx in data.get("fixtures") or []:
        fixtures_by_gw.setdefault(int(fx["event"]), []).append(fx)

    model_ll: list[float] = []
    model_bs: list[float] = []
    mkt_ll: list[float] = []
    mkt_bs: list[float] = []
    x12_correct = 0

    ou_correct = 0
    ou_total = 0
    ou_dir_pnls: list[float] = []

    ah_wins = 0
    ah_total = 0
    ah_dir_pnls: list[float] = []

    had_bets: list[dict[str, Any]] = []
    ou_bets: list[dict[str, Any]] = []
    ah_bets: list[dict[str, Any]] = []

    zero_leakage_ok = True
    evaluated_matches = 0
    gw_evaluated: list[int] = []

    for gw in eval_gws:
        cum_players, max_gw_used = aggregate_players_before_gw(data, gw)
        if not cum_players:
            continue
        if max_gw_used >= gw:
            zero_leakage_ok = False
            raise AssertionError(f"Leakage check failed for GW {gw}: max_gw_used={max_gw_used}")

        rated = score_players(cum_players)
        gw_fixtures = fixtures_by_gw.get(gw, [])
        if not gw_fixtures:
            continue

        gw_had_any = False
        for fx in gw_fixtures:
            db_row = _match_db_row(fx, by_key, season_rows)
            if not db_row:
                continue
            hg = int(float(db_row["home_goals"]))
            ag = int(float(db_row["away_goals"]))
            ftr = str(db_row["result_1x2"]).upper()
            tot = hg + ag

            h_starters = _extract_gw_starters(data, gw, fx["team_h_name"])
            a_starters = _extract_gw_starters(data, gw, fx["team_a_name"])
            home_r = compute_team_ratings(rated, fx["team_h_name"], h_starters)
            away_r = compute_team_ratings(rated, fx["team_a_name"], a_starters)
            lam_h, lam_a = ratings_to_lambdas(
                home_r["attack"], home_r["defense"], away_r["attack"], away_r["defense"]
            )
            mat = dixon_coles_matrix(lam_h, lam_a)
            mkts = matrix_to_markets(mat)
            p1x2 = mkts["probs_1x2"]
            probs_vec = [
                max(1e-6, min(1.0 - 1e-6, float(p1x2["H"]))),
                max(1e-6, min(1.0 - 1e-6, float(p1x2["D"]))),
                max(1e-6, min(1.0 - 1e-6, float(p1x2["A"]))),
            ]
            s_prob = sum(probs_vec)
            probs_vec = [p / s_prob for p in probs_vec]
            out_idx = {"H": 0, "D": 1, "A": 2}[ftr]
            model_ll.append(-math.log(probs_vec[out_idx]))
            model_bs.append(_brier_multiclass(probs_vec, out_idx))
            pred_1x2 = ("H", "D", "A")[int(np.argmax(probs_vec))]
            if pred_1x2 == ftr:
                x12_correct += 1

            evaluated_matches += 1
            gw_had_any = True

            # Market 1X2 baseline & best 1X2 EV bet
            oh, od, oa = _safe_float(db_row.get("ref_h")), _safe_float(db_row.get("ref_d")), _safe_float(db_row.get("ref_a"))
            if oh and od and oa and min(oh, od, oa) > 1.0:
                mp = devig_power_safe([oh, od, oa])
                mkt_ll.append(-math.log(max(1e-6, mp[out_idx])))
                mkt_bs.append(_brier_multiclass(mp, out_idx))
                cand_1x2 = [
                    ("H", probs_vec[0], oh, calc_ev(probs_vec[0], oh) * 100.0),
                    ("D", probs_vec[1], od, calc_ev(probs_vec[1], od) * 100.0),
                    ("A", probs_vec[2], oa, calc_ev(probs_vec[2], oa) * 100.0),
                ]
                best_sel, _, best_odds, best_ev = max(cand_1x2, key=lambda x: x[3])
                won = best_sel == ftr
                had_bets.append(
                    {
                        "ev_pct": best_ev,
                        "won_or_half": won,
                        "pnl": (best_odds - 1.0) if won else -1.0,
                    }
                )

            # O/U 2.5 evaluation
            oo, ou = _safe_float(db_row.get("ref_o25")), _safe_float(db_row.get("ref_u25"))
            p_over = float(mkts["prob_over25"])
            p_under = float(mkts["prob_under25"])
            pred_ou = "OVER" if p_over >= p_under else "UNDER"
            actual_ou = "OVER" if tot >= 3 else "UNDER"
            ou_total += 1
            if pred_ou == actual_ou:
                ou_correct += 1
            if oo and ou and min(oo, ou) > 1.0:
                cand_ou = [
                    ("OVER", oo, calc_ev(p_over, oo) * 100.0),
                    ("UNDER", ou, calc_ev(p_under, ou) * 100.0),
                ]
                best_ou_sel, best_ou_odds, best_ou_ev = max(cand_ou, key=lambda x: x[2])
                won_ou = best_ou_sel == actual_ou
                ou_dir_pnls.append((best_ou_odds - 1.0) if won_ou else -1.0)
                ou_bets.append(
                    {
                        "ev_pct": best_ou_ev,
                        "won_or_half": won_ou,
                        "pnl": (best_ou_odds - 1.0) if won_ou else -1.0,
                    }
                )

            # Asian Handicap evaluation
            ah_line = _safe_float(db_row.get("ah_line"))
            ohh, oha = _safe_float(db_row.get("ref_ahh")), _safe_float(db_row.get("ref_aha"))
            if ah_line is not None and ohh and oha and min(ohh, oha) > 1.0:
                ah_info = ah_expected_from_matrix(mat, ah_line, ohh, oha)
                best_ah_sel = "H" if ah_info["ev_h_pct"] >= ah_info["ev_a_pct"] else "A"
                best_ah_ev = max(ah_info["ev_h_pct"], ah_info["ev_a_pct"])
                best_ah_odds = ohh if best_ah_sel == "H" else oha
                out_ah, pnl_ah = settle_asian_handicap(
                    hg, ag, ah_line, best_ah_sel, best_ah_odds, stake=1.0
                )
                ah_total += 1
                won_ah = out_ah in {"WIN", "HALF_WIN"}
                if won_ah:
                    ah_wins += 1
                ah_dir_pnls.append(pnl_ah)
                ah_bets.append(
                    {
                        "ev_pct": best_ah_ev,
                        "won_or_half": won_ah,
                        "pnl": pnl_ah,
                    }
                )

        if gw_had_any:
            gw_evaluated.append(gw)

    stratified_ev: dict[str, dict[str, Any]] = {}
    all_bets = had_bets + ou_bets + ah_bets
    for m_key, b_list in (("had_1x2", had_bets), ("ou25", ou_bets), ("ah", ah_bets), ("combined", all_bets)):
        stratified_ev[m_key] = {
            f"ev_{th}": _summarize_bet_list([b for b in b_list if b["ev_pct"] >= th])
            for th in (0, 3, 5)
        }

    gw_range = f"GW {min(gw_evaluated)}..{max(gw_evaluated)}" if gw_evaluated else "--"
    result: dict[str, Any] = {
        "updated_at": datetime.now(timezone.utc).isoformat(),
        "season": str(season),
        "warmup_gws": warmup_gws,
        "gw_range": gw_range,
        "evaluated_gws": gw_evaluated,
        "evaluated_matches": evaluated_matches,
        "zero_leakage_verified": zero_leakage_ok,
        "metrics_1x2": {
            "matches": len(model_ll),
            "model_log_loss": round(sum(model_ll) / len(model_ll), 4) if model_ll else None,
            "model_brier": round(sum(model_bs) / len(model_bs), 4) if model_bs else None,
            "accuracy_pct": round(x12_correct / len(model_ll) * 100.0, 2) if model_ll else 0.0,
            "market_matches": len(mkt_ll),
            "market_log_loss": round(sum(mkt_ll) / len(mkt_ll), 4) if mkt_ll else None,
            "market_brier": round(sum(mkt_bs) / len(mkt_bs), 4) if mkt_bs else None,
        },
        "metrics_ou25": {
            "matches": ou_total,
            "accuracy_pct": round(ou_correct / ou_total * 100.0, 2) if ou_total else 0.0,
            "flat_best_ev_roi_pct": round(sum(ou_dir_pnls) / len(ou_dir_pnls) * 100.0, 2) if ou_dir_pnls else 0.0,
        },
        "metrics_ah": {
            "matches": ah_total,
            "win_or_half_win_rate_pct": round(ah_wins / ah_total * 100.0, 2) if ah_total else 0.0,
            "flat_best_ev_roi_pct": round(sum(ah_dir_pnls) / len(ah_dir_pnls) * 100.0, 2) if ah_dir_pnls else 0.0,
        },
        "stratified_ev": stratified_ev,
    }

    output_json.parent.mkdir(parents=True, exist_ok=True)
    output_json.write_text(
        json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    if export_report:
        export_mode2_report(result)
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description="Run Mode 2 GW-by-GW leak-free backtest.")
    parser.add_argument("--season", default="2627", help="Season code (default: 2627).")
    parser.add_argument("--warmup", type=int, default=5, help="Warmup gameweeks (default: 5).")
    parser.add_argument("--refresh", action="store_true", help="Force re-fetch FPL GW cache.")
    args = parser.parse_args()

    res = run_mode2_backtest(
        season=args.season,
        warmup_gws=args.warmup,
        refresh=args.refresh,
    )
    m1 = res["metrics_1x2"]
    mou = res["metrics_ou25"]
    mah = res["metrics_ah"]
    print(
        f"Mode 2 Backtest ({res['season']}, {res['gw_range']}, n={res['evaluated_matches']}): "
        f"1X2 LL={m1['model_log_loss']} (mkt {m1['market_log_loss']}), "
        f"Brier={m1['model_brier']} (mkt {m1['market_brier']}), "
        f"OU25 acc={mou['accuracy_pct']}% ROI={mou['flat_best_ev_roi_pct']}%, "
        f"AH win/half={mah['win_or_half_win_rate_pct']}% ROI={mah['flat_best_ev_roi_pct']}%"
    )


if __name__ == "__main__":
    main()
