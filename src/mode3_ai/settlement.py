"""Daily match result fetcher, signal settlement, and Mode 3 dashboard updater."""

from __future__ import annotations

from datetime import datetime, timezone
import json
import logging
import math
from pathlib import Path
from typing import Any

import pandas as pd
import requests

from src.common.confluence import compute_confluence
from src.common.devig import calc_ev, calc_kelly
from src.common.leagues_config import get_league_config
from src.common.match_db import (
    make_match_key,
    settle_all_ledgers,
    upsert_ledger_entries,
    upsert_match_results,
)
from src.common.report_exporter import export_db_settlement_report
from src.mode1_odds.clv_tracker import load_signals_log, save_signals_log
from src.mode1_odds.team_matcher import teams_match

logger = logging.getLogger(__name__)

ESPN_SCOREBOARD = "https://site.api.espn.com/apis/site/v2/sports/soccer/{slug}/scoreboard"
SIGNALS_LOG_PATH = Path("data/history/signals_log.json")
SETTLEMENT_SUMMARY_PATH = Path("data/history/settlement_summary.json")
BASELINE_PATH = Path("data/history/mode3_baseline.json")
EVOLUTION_LOG_PATH = Path("data/history/ai_evolution_log.json")
DASHBOARD_PATH = Path("public/data/dashboard_live.json")


def fetch_finished_espn_results(
    league_code: str = "EPL", use_mock: bool = False
) -> list[dict[str, Any]]:
    """Fetch recently finished fixtures from ESPN scoreboard API."""
    if use_mock:
        return [
            {
                "date": "2026-12-17",
                "home_team": "Arsenal",
                "away_team": "Chelsea",
                "fthg": 2,
                "ftag": 1,
                "ftr": "H",
            }
        ]

    cfg = get_league_config(league_code)
    url = ESPN_SCOREBOARD.format(slug=cfg["espn"])
    try:
        resp = requests.get(url, timeout=15)
        resp.raise_for_status()
        events = resp.json().get("events") or []
    except Exception as exc:  # noqa: BLE001
        logger.warning("ESPN settlement fetch failed (%s): %s", url, exc)
        return []

    results: list[dict[str, Any]] = []
    for ev in events:
        comp = (ev.get("competitions") or [{}])[0]
        state = str(((comp.get("status") or {}).get("type") or {}).get("state") or "").lower()
        if state != "post":
            continue
        competitors = comp.get("competitors") or []
        home = next((c for c in competitors if c.get("homeAway") == "home"), None)
        away = next((c for c in competitors if c.get("homeAway") == "away"), None)
        if not (home and away):
            continue
        try:
            hg = int(home.get("score") or 0)
            ag = int(away.get("score") or 0)
        except (TypeError, ValueError):
            continue
        ftr = "H" if hg > ag else ("D" if hg == ag else "A")
        results.append(
            {
                "date": str(ev.get("date") or "")[:10],
                "home_team": str((home.get("team") or {}).get("displayName") or ""),
                "away_team": str((away.get("team") or {}).get("displayName") or ""),
                "fthg": hg,
                "ftag": ag,
                "ftr": ftr,
            }
        )
    return results


def _load_csv_results(history_csv: Path, tail_n: int = 60) -> list[dict[str, Any]]:
    if not history_csv.exists():
        return []
    try:
        df = pd.read_csv(history_csv).tail(tail_n)
        return df[["date", "home_team", "away_team", "fthg", "ftag", "ftr"]].to_dict(
            orient="records"
        )
    except Exception:  # noqa: BLE001
        return []


def _date_close(d1: str, d2: str, max_days: int = 2) -> bool:
    try:
        dt1 = datetime.strptime(d1[:10], "%Y-%m-%d")
        dt2 = datetime.strptime(d2[:10], "%Y-%m-%d")
        return abs((dt1 - dt2).days) <= max_days
    except ValueError:
        return False


def _evaluate_signal_win(signal: dict[str, Any], result: dict[str, Any]) -> bool:
    mkt = str(signal.get("market") or "").upper()
    sel = str(signal.get("selection") or "").upper()
    if mkt == "HAD":
        return sel == str(result["ftr"]).upper()
    if mkt == "HILO":
        total = int(result["fthg"]) + int(result["ftag"])
        if sel == "O":
            return total >= 3
        if sel == "U":
            return total <= 2
    return False


def settle_signals(
    results: list[dict[str, Any]],
    log_path: Path = SIGNALS_LOG_PATH,
    summary_path: Path = SETTLEMENT_SUMMARY_PATH,
    now_utc: datetime | None = None,
) -> dict[str, Any]:
    """Match finished results to signals_log.json and compute cumulative ROI/Brier/LogLoss."""
    now = now_utc or datetime.now(timezone.utc)
    now_iso = now.isoformat()
    records = load_signals_log(log_path)

    newly_settled = 0
    for rec in records:
        if rec.get("outcome") in {"WIN", "LOSS"}:
            continue
        ko_date = str(rec.get("kickoff_utc") or "")[:10]
        matched = next(
            (
                r
                for r in results
                if teams_match(rec.get("home_team", ""), r.get("home_team", ""))
                and teams_match(rec.get("away_team", ""), r.get("away_team", ""))
                and _date_close(ko_date, str(r.get("date") or ""))
            ),
            None,
        )
        if not matched:
            continue

        won = _evaluate_signal_win(rec, matched)
        odds = float(rec.get("hkjc_odds") or 1.0)
        rec["outcome"] = "WIN" if won else "LOSS"
        rec["final_score"] = f"{matched['fthg']}-{matched['ftag']}"
        rec["pnl_units"] = round((odds - 1.0) if won else -1.0, 4)
        rec["settled_at"] = now_iso
        newly_settled += 1

    if records:
        save_signals_log(records, log_path)

    settled = [r for r in records if r.get("outcome") in {"WIN", "LOSS"}]
    wins = sum(1 for r in settled if r["outcome"] == "WIN")
    total_pnl = sum(float(r.get("pnl_units") or 0.0) for r in settled)
    clv_vals = [float(r["clv_pct"]) for r in settled if r.get("clv_pct") is not None]

    ll_vals: list[float] = []
    bs_vals: list[float] = []
    for r in settled:
        y = 1.0 if r["outcome"] == "WIN" else 0.0
        if r.get("true_prob") is not None:
            p = float(r["true_prob"])
        else:
            odds = max(float(r.get("hkjc_odds") or 2.0), 1.01)
            ev = float(r.get("ev_pct") or 0.0) / 100.0
            p = (1.0 + ev) / odds
        p = max(1e-6, min(1.0 - 1e-6, p))
        ll_vals.append(-(y * math.log(p) + (1.0 - y) * math.log(1.0 - p)))
        bs_vals.append((p - y) ** 2)

    summary = {
        "updated_at": now_iso,
        "total_signals": len(records),
        "settled_bets": len(settled),
        "newly_settled": newly_settled,
        "wins": wins,
        "win_rate_pct": round((wins / len(settled) * 100.0), 2) if settled else 0.0,
        "total_pnl_units": round(total_pnl, 3),
        "roi_pct": round((total_pnl / len(settled) * 100.0), 2) if settled else 0.0,
        "avg_clv_pct": round(sum(clv_vals) / len(clv_vals), 2) if clv_vals else 0.0,
        "log_loss": round(sum(ll_vals) / len(ll_vals), 4) if ll_vals else None,
        "brier_score": round(sum(bs_vals) / len(bs_vals), 4) if bs_vals else None,
    }

    summary_path.parent.mkdir(parents=True, exist_ok=True)
    summary_path.write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return summary


def _build_mode3_preview_predictions(dashboard: dict[str, Any]) -> list[dict[str, Any]]:
    """Build compact Mode 3 preview predictions blending Market + Mode 2 where available."""
    epl_m2 = ((dashboard.get("mode2") or {}).get("epl") or {}).get("predictions") or []
    hkjc_by_id = {
        m.get("match_id"): m for m in (dashboard.get("matches") or []) if m.get("match_id")
    }
    previews: list[dict[str, Any]] = []
    for pred in epl_m2[:10]:
        mid = pred.get("match_id")
        m_hkjc = hkjc_by_id.get(mid) or {}
        p_m2 = pred.get("probs_1x2") or {}
        p_mkt = ((m_hkjc.get("true_probs") or {}).get("had")) or {}

        # 50/50 baseline blend when market probs exist, else Mode 2 probs
        probs = {}
        for k in ("H", "D", "A"):
            v2 = float(p_m2.get(k) or 0.33)
            vm = float(p_mkt.get(k)) if k in p_mkt else v2
            probs[k] = round(0.5 * v2 + 0.5 * vm, 4)
        tot = sum(probs.values()) or 1.0
        probs = {k: round(v / tot, 4) for k, v in probs.items()}

        had = m_hkjc.get("hkjc_had") or {}
        best_ev = 0.0
        best_kelly = 0.0
        best_sel = None
        for k in ("H", "D", "A"):
            odds = had.get(k)
            if odds and float(odds) > 1.0:
                ev = calc_ev(probs[k], float(odds))
                if ev >= 0.025 and ev * 100.0 > best_ev:
                    best_ev = round(ev * 100.0, 2)
                    best_kelly = round(calc_kelly(probs[k], float(odds)) * 100.0, 2)
                    best_sel = k

        previews.append(
            {
                "match_id": mid,
                "home_team": pred.get("home_team"),
                "away_team": pred.get("away_team"),
                "kickoff_utc": pred.get("kickoff_utc"),
                "probs_1x2": probs,
                "best_selection": best_sel,
                "best_ev_pct": best_ev,
                "kelly_stake_pct": best_kelly,
            }
        )
    return previews


def merge_mode3_into_dashboard(
    settlement_summary: dict[str, Any] | None = None,
    baseline_data: dict[str, Any] | None = None,
    dashboard_path: Path = DASHBOARD_PATH,
    baseline_path: Path = BASELINE_PATH,
    summary_path: Path = SETTLEMENT_SUMMARY_PATH,
    evolution_log_path: Path = EVOLUTION_LOG_PATH,
) -> dict[str, Any]:
    """Safely merge Mode 3 summary & recompute confluence without clearing Mode 1/2."""
    dashboard: dict[str, Any] = {}
    if dashboard_path.exists():
        try:
            loaded = json.loads(dashboard_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                dashboard = loaded
        except (OSError, ValueError):
            dashboard = {}

    if baseline_data is None and baseline_path.exists():
        try:
            baseline_data = json.loads(baseline_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            baseline_data = None

    if settlement_summary is None and summary_path.exists():
        try:
            settlement_summary = json.loads(summary_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            settlement_summary = None

    evolution_log: list[dict[str, Any]] = []
    if evolution_log_path.exists():
        try:
            loaded_evo = json.loads(evolution_log_path.read_text(encoding="utf-8"))
            if isinstance(loaded_evo, list):
                evolution_log = loaded_evo[-10:]
        except (OSError, ValueError):
            evolution_log = []

    all_metrics = (baseline_data or {}).get("metrics") or {}
    mc_metrics = all_metrics.get("model_c_market_anchored") or all_metrics.get("ensemble_calibrated") or {}
    mkt_metrics = all_metrics.get("market_baseline") or {}
    benchmark_status = (baseline_data or {}).get("benchmark_status", "BELOW_MARKET_CALIBRATING")

    mode3_block = {
        "updated_at": datetime.now(timezone.utc).isoformat(),
        "champion_version": (baseline_data or {}).get("champion_version", "v1-market-anchored"),
        "benchmark_status": benchmark_status,
        "tree_backend": (baseline_data or {}).get("tree_backend", "lightgbm"),
        "avg_temperature": (baseline_data or {}).get("avg_temperature", 1.0),
        "avg_alpha_dc": (baseline_data or {}).get("avg_alpha_dc", 0.0),
        "avg_alpha_tree": (baseline_data or {}).get("avg_alpha_tree", 0.0),
        "nested_cv": (baseline_data or {}).get("nested_cv"),
        "backtest_oos_matches": (baseline_data or {}).get("oos_matches", 0),
        "metrics": {
            "log_loss": mc_metrics.get("log_loss"),
            "brier_score": mc_metrics.get("brier_score"),
            "sim_roi_pct": mc_metrics.get("sim_roi_pct"),
            "market_log_loss": mkt_metrics.get("log_loss"),
            "market_brier_score": mkt_metrics.get("brier_score"),
        },
        "all_models": all_metrics,
        "stratified_ev": (baseline_data or {}).get("stratified_ev") or {},
        "settlement": settlement_summary or {},
        "predictions": _build_mode3_preview_predictions(dashboard),
        "evolution_log": evolution_log,
    }

    dashboard["mode3"] = mode3_block
    dashboard["confluence"] = compute_confluence(dashboard)
    dashboard_path.parent.mkdir(parents=True, exist_ok=True)
    dashboard_path.write_text(
        json.dumps(dashboard, ensure_ascii=False, separators=(",", ":")),
        encoding="utf-8",
    )
    if dashboard_path == DASHBOARD_PATH and mode3_block.get("predictions"):
        hkjc_by_id = {
            m.get("match_id"): m for m in (dashboard.get("matches") or []) if m.get("match_id")
        }
        m3_rows: list[dict[str, Any]] = []
        for p in mode3_block["predictions"]:
            sel = p.get("best_selection")
            if not sel:
                continue
            odds = ((hkjc_by_id.get(p.get("match_id")) or {}).get("hkjc_had") or {}).get(sel)
            m3_rows.append(
                {
                    "recorded_at": mode3_block["updated_at"],
                    "league": "EPL",
                    "match_date": str(p.get("kickoff_utc") or "")[:10],
                    "home_team": p.get("home_team"),
                    "away_team": p.get("away_team"),
                    "market": "HAD",
                    "selection": sel,
                    "line": "",
                    "odds": odds or "",
                    "model_prob": (p.get("probs_1x2") or {}).get(sel, ""),
                    "ev_pct": p.get("best_ev_pct"),
                    "kelly_pct": p.get("kelly_stake_pct"),
                }
            )
        if m3_rows:
            upsert_ledger_entries(3, m3_rows)
    return mode3_block


def run_settlement(
    league_code: str = "EPL",
    use_mock: bool = False,
    history_csv: Path = Path("data/history/matches_epl.csv"),
    log_path: Path = SIGNALS_LOG_PATH,
    summary_path: Path = SETTLEMENT_SUMMARY_PATH,
    dashboard_path: Path = DASHBOARD_PATH,
) -> dict[str, Any]:
    """Fetch recent finished results, settle signals, and merge summary into dashboard."""
    results = fetch_finished_espn_results(league_code, use_mock=use_mock)
    if not use_mock:
        results.extend(_load_csv_results(history_csv))
    summary = settle_signals(results, log_path=log_path, summary_path=summary_path)
    if not use_mock and dashboard_path == DASHBOARD_PATH:
        db_rows = [
            {
                "match_key": make_match_key(str(r.get("date") or ""), str(r.get("home_team") or ""), str(r.get("away_team") or "")),
                "season": "2627",
                "match_date": str(r.get("date") or "")[:10],
                "league": league_code,
                "home_team": str(r.get("home_team") or ""),
                "away_team": str(r.get("away_team") or ""),
                "home_goals": int(r["fthg"]),
                "away_goals": int(r["ftag"]),
                "total_goals": int(r["fthg"]) + int(r["ftag"]),
                "result_1x2": str(r.get("ftr") or ""),
                "ou25_result": "OVER" if (int(r["fthg"]) + int(r["ftag"])) >= 3 else "UNDER",
                "btts": "Y" if (int(r["fthg"]) > 0 and int(r["ftag"]) > 0) else "N",
                "result_source": "espn-settlement",
            }
            for r in results
            if r.get("home_team") and r.get("away_team") and r.get("fthg") is not None and r.get("ftag") is not None
        ]
        if db_rows:
            upsert_match_results(db_rows)
        db_summary = settle_all_ledgers()
        export_db_settlement_report(db_summary)
    merge_mode3_into_dashboard(
        settlement_summary=summary, dashboard_path=dashboard_path, summary_path=summary_path
    )
    return summary
