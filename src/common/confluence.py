"""Three-mode confluence detector (Mode 1 + Mode 2 + Mode 3 same-direction +EV)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from src.mode1_odds.team_matcher import kickoff_within_tolerance, teams_match

DEFAULT_EV_THRESHOLD = 2.5
MODE_WEIGHTS = {"mode1": 0.45, "mode2": 0.35, "mode3": 0.20}


def _collect_mode_signals(
    dashboard: dict[str, Any], ev_threshold: float
) -> list[dict[str, Any]]:
    """Normalize positive-EV signals from Mode 1, Mode 2, and Mode 3."""
    signals: list[dict[str, Any]] = []

    # Mode 1 value_bets
    for vb in dashboard.get("value_bets") or []:
        ev = float(vb.get("ev_pct") or 0.0)
        if ev >= ev_threshold:
            signals.append(
                {
                    "mode": "mode1",
                    "match_id": vb.get("match_id", ""),
                    "home_team": str(vb.get("home_team") or ""),
                    "away_team": str(vb.get("away_team") or ""),
                    "kickoff_utc": str(vb.get("kickoff_utc") or ""),
                    "market": str(vb.get("market") or "").upper(),
                    "selection": str(vb.get("selection") or "").upper(),
                    "hkjc_odds": vb.get("hkjc_odds"),
                    "ev_pct": round(ev, 2),
                    "kelly_stake_pct": float(vb.get("kelly_stake_pct") or 0.0),
                }
            )

    # Mode 2 EPL predictions -> value_bets
    epl_preds = ((dashboard.get("mode2") or {}).get("epl") or {}).get("predictions") or []
    for pred in epl_preds:
        for vb in pred.get("value_bets") or []:
            ev = float(vb.get("ev_pct") or 0.0)
            if ev >= ev_threshold:
                signals.append(
                    {
                        "mode": "mode2",
                        "match_id": pred.get("match_id", ""),
                        "home_team": str(pred.get("home_team") or ""),
                        "away_team": str(pred.get("away_team") or ""),
                        "kickoff_utc": str(pred.get("kickoff_utc") or ""),
                        "market": str(vb.get("market") or "").upper(),
                        "selection": str(vb.get("selection") or "").upper(),
                        "hkjc_odds": vb.get("hkjc_odds"),
                        "ev_pct": round(ev, 2),
                        "kelly_stake_pct": float(vb.get("kelly_stake_pct") or 0.0),
                    }
                )

    # Mode 3 predictions (HAD best_selection)
    m3_preds = (dashboard.get("mode3") or {}).get("predictions") or []
    hkjc_by_id = {
        m.get("match_id"): m for m in (dashboard.get("matches") or []) if m.get("match_id")
    }
    for pred in m3_preds:
        ev = float(pred.get("best_ev_pct") or 0.0)
        sel = str(pred.get("best_selection") or "").upper()
        if ev >= ev_threshold and sel in {"H", "D", "A"}:
            mid = pred.get("match_id", "")
            had = (hkjc_by_id.get(mid) or {}).get("hkjc_had") or {}
            signals.append(
                {
                    "mode": "mode3",
                    "match_id": mid,
                    "home_team": str(pred.get("home_team") or ""),
                    "away_team": str(pred.get("away_team") or ""),
                    "kickoff_utc": str(pred.get("kickoff_utc") or ""),
                    "market": "HAD",
                    "selection": sel,
                    "hkjc_odds": had.get(sel),
                    "ev_pct": round(ev, 2),
                    "kelly_stake_pct": float(pred.get("kelly_stake_pct") or 0.0),
                }
            )

    return signals


def _same_fixture_and_direction(a: dict[str, Any], b: dict[str, Any]) -> bool:
    if a["market"] != b["market"] or a["selection"] != b["selection"]:
        return False
    if not (
        teams_match(a["home_team"], b["home_team"])
        and teams_match(a["away_team"], b["away_team"])
    ):
        return False
    if a["kickoff_utc"] and b["kickoff_utc"]:
        return kickoff_within_tolerance(a["kickoff_utc"], b["kickoff_utc"], 60.0)
    return True


def compute_confluence(
    dashboard: dict[str, Any], ev_threshold: float = DEFAULT_EV_THRESHOLD
) -> list[dict[str, Any]]:
    """Detect fixtures where >=2 independent modes agree on the same +EV direction."""
    signals = _collect_mode_signals(dashboard, ev_threshold)
    if not signals:
        return []

    clusters: list[list[dict[str, Any]]] = []
    for sig in signals:
        placed = False
        for grp in clusters:
            if _same_fixture_and_direction(grp[0], sig):
                # Keep one entry per mode per cluster
                if all(item["mode"] != sig["mode"] for item in grp):
                    grp.append(sig)
                placed = True
                break
        if not placed:
            clusters.append([sig])

    m3_status = (dashboard.get("mode3") or {}).get(
        "benchmark_status", "BELOW_MARKET_CALIBRATING"
    )
    m3_calibrating = m3_status != "BEATING_MARKET"

    confluence: list[dict[str, Any]] = []
    for grp in clusters:
        if len(grp) < 2:
            continue
        grp.sort(key=lambda x: x["mode"])
        supporting = [g["mode"] for g in grp]
        mode_evs = {g["mode"]: g["ev_pct"] for g in grp}
        avg_ev = round(sum(mode_evs.values()) / len(mode_evs), 2)

        w_sum = sum(MODE_WEIGHTS.get(m, 0.33) for m in supporting)
        weighted_ev = round(
            sum(mode_evs[m] * (MODE_WEIGHTS.get(m, 0.33) / w_sum) for m in supporting),
            2,
        )
        kelly_vals = [g["kelly_stake_pct"] for g in grp if g["kelly_stake_pct"] > 0]
        avg_kelly = round(sum(kelly_vals) / len(kelly_vals), 2) if kelly_vals else 0.0
        odds = next((g["hkjc_odds"] for g in grp if g["hkjc_odds"]), None)
        rep = grp[0]

        confluence.append(
            {
                "match_id": rep["match_id"],
                "home_team": rep["home_team"],
                "away_team": rep["away_team"],
                "kickoff_utc": rep["kickoff_utc"],
                "market": rep["market"],
                "selection": rep["selection"],
                "hkjc_odds": odds,
                "level": f"{len(supporting)}/3",
                "supporting_modes": supporting,
                "mode_evs": mode_evs,
                "avg_ev_pct": avg_ev,
                "weighted_ev_pct": weighted_ev,
                "kelly_stake_pct": avg_kelly,
                "mode3_calibrating": ("mode3" in supporting) and m3_calibrating,
            }
        )

    confluence.sort(key=lambda x: (len(x["supporting_modes"]), x["weighted_ev_pct"]), reverse=True)
    return confluence


def update_confluence(
    dashboard_path: Path = Path("public/data/dashboard_live.json"),
    ev_threshold: float = DEFAULT_EV_THRESHOLD,
) -> list[dict[str, Any]]:
    """Recompute confluence on dashboard_live.json while preserving all existing keys."""
    if not dashboard_path.exists():
        return []
    try:
        dashboard = json.loads(dashboard_path.read_text(encoding="utf-8"))
        if not isinstance(dashboard, dict):
            return []
    except (OSError, ValueError):
        return []

    conf = compute_confluence(dashboard, ev_threshold=ev_threshold)
    dashboard["confluence"] = conf
    dashboard_path.write_text(
        json.dumps(dashboard, ensure_ascii=False, separators=(",", ":")),
        encoding="utf-8",
    )
    return conf
