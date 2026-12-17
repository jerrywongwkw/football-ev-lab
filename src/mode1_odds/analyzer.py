"""Odds movement tracker, steam detector, and full-match Power-devigged EV analyzer."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from src.mode1_odds.devig import (
    calc_ev,
    calc_kelly,
    calc_margin_pct,
    devig_power_safe,
)

EV_THRESHOLD = 0.025  # 2.5% minimum EV
SHORT_TERM_DROP_THRESHOLD = -0.05  # -5% vs previous snapshot
OPEN_TO_LATEST_DROP_THRESHOLD = -0.08  # -8% vs opening snapshot


def load_snapshots(snapshot_path: Path) -> list[dict[str, Any]]:
    """Load daily snapshot list from JSON; return [] if missing or invalid."""
    if not snapshot_path.exists():
        return []
    try:
        data = json.loads(snapshot_path.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except (OSError, ValueError):
        return []


def _extract_outcome_history(
    match_id: str, snapshots: list[dict[str, Any]], market: str, key: str
) -> list[float]:
    """Collect historical HKJC odds series for a specific match/market/outcome."""
    series: list[float] = []
    for snap in snapshots:
        for m in snap.get("matches") or []:
            if m.get("match_id") == match_id:
                mkt = m.get(market) or {}
                val = mkt.get(key)
                if isinstance(val, (int, float)) and val > 1.0:
                    series.append(float(val))
                break
    return series


def _calc_movement_and_steam(
    match_id: str,
    current_match: dict[str, Any],
    snapshots: list[dict[str, Any]],
) -> tuple[dict[str, Any], bool]:
    """Compute opening-to-latest odds movement and detect sharp steam drops."""
    movement: dict[str, Any] = {}
    steam_alert = False

    market_keys = [("had", ("H", "D", "A")), ("hilo", ("O", "U"))]
    for market, keys in market_keys:
        cur_mkt = current_match.get(market)
        if not cur_mkt:
            continue
        mkt_move: dict[str, Any] = {}
        for k in keys:
            cur_val = cur_mkt.get(k)
            if not isinstance(cur_val, (int, float)) or cur_val <= 1.0:
                continue
            history = _extract_outcome_history(match_id, snapshots, market, k)
            open_val = history[0] if history else float(cur_val)
            prev_val = history[-2] if len(history) >= 2 else open_val

            open_pct = (float(cur_val) - open_val) / open_val
            short_pct = (float(cur_val) - prev_val) / prev_val
            if (
                short_pct <= SHORT_TERM_DROP_THRESHOLD
                or open_pct <= OPEN_TO_LATEST_DROP_THRESHOLD
            ):
                steam_alert = True

            mkt_move[k] = {
                "open": round(open_val, 3),
                "current": round(float(cur_val), 3),
                "change_pct": round(open_pct * 100.0, 2),
            }
        if mkt_move:
            movement[market] = mkt_move

    return movement, steam_alert


def _evaluate_market(
    match: dict[str, Any],
    hkjc_odds: dict[str, float],
    sharp_odds: dict[str, float],
    market_name: str,
    keys: tuple[str, ...],
    ev_threshold: float,
    precomputed_probs: dict[str, float] | None = None,
) -> tuple[dict[str, float], dict[str, float], dict[str, float], list[dict[str, Any]]]:
    """Devig sharp odds with Power method and evaluate all-outcome fair odds & EV."""
    if precomputed_probs and all(k in precomputed_probs for k in keys):
        true_probs = [float(precomputed_probs[k]) for k in keys]
    else:
        true_probs = devig_power_safe([sharp_odds[k] for k in keys])

    prob_map = {k: round(p, 4) for k, p in zip(keys, true_probs)}
    fair_map = {k: round(1.0 / max(p, 1e-9), 3) for k, p in zip(keys, true_probs)}
    ev_map: dict[str, float] = {}
    bets: list[dict[str, Any]] = []

    for k, p_true in zip(keys, true_probs):
        offered = hkjc_odds.get(k)
        if not offered or offered <= 1.0:
            continue
        ev = calc_ev(p_true, offered)
        ev_pct = round(ev * 100.0, 2)
        ev_map[k] = ev_pct
        if ev >= ev_threshold:
            stake = calc_kelly(p_true, offered, fraction=0.25, max_stake=0.05)
            bets.append(
                {
                    "match_id": match["match_id"],
                    "league": match["league"],
                    "home_team": match["home_team"],
                    "away_team": match["away_team"],
                    "kickoff_utc": match["kickoff_utc"],
                    "market": market_name.upper(),
                    "selection": k,
                    "hkjc_odds": round(offered, 3),
                    "sharp_odds": round(sharp_odds[k], 3),
                    "fair_odds": fair_map[k],
                    "true_prob_pct": round(p_true * 100.0, 2),
                    "ev_pct": ev_pct,
                    "kelly_stake_pct": round(stake * 100.0, 2),
                }
            )
    return prob_map, fair_map, ev_map, bets


def analyze_matches(
    matches: list[dict[str, Any]],
    sharp_map: dict[str, dict[str, Any]],
    snapshots: list[dict[str, Any]],
    ev_threshold: float = EV_THRESHOLD,
) -> dict[str, Any]:
    """Analyze every HKJC match for margin, Power fair odds, EV% on all sides, and steam."""
    analyzed_matches: list[dict[str, Any]] = []
    value_bets: list[dict[str, Any]] = []
    steam_count = 0
    matched_count = 0

    for m in matches:
        mid = m["match_id"]
        movement, steam_alert = _calc_movement_and_steam(mid, m, snapshots)
        if steam_alert:
            steam_count += 1

        sharp = sharp_map.get(mid) or {}
        true_probs_out: dict[str, Any] = {}

        hkjc_had = m.get("had")
        hkjc_1x2 = (
            {k: round(float(hkjc_had[k]), 3) for k in ("H", "D", "A")}
            if hkjc_had and all(k in hkjc_had for k in ("H", "D", "A"))
            else None
        )
        hkjc_margin_pct = (
            calc_margin_pct([hkjc_1x2["H"], hkjc_1x2["D"], hkjc_1x2["A"]])
            if hkjc_1x2
            else None
        )

        fair_1x2: dict[str, float] | None = None
        ref_1x2: dict[str, float] | None = None
        ev_1x2: dict[str, float] | None = None
        best_side: str | None = None
        best_ev_pct: float | None = None
        ref_sources: list[str] = list(sharp.get("ref_sources") or [])

        if hkjc_1x2 and sharp.get("had"):
            matched_count += 1
            probs, fair_map, ev_map, bets = _evaluate_market(
                m,
                hkjc_1x2,
                sharp["had"],
                "HAD",
                ("H", "D", "A"),
                ev_threshold,
                precomputed_probs=sharp.get("fair_probs_had"),
            )
            true_probs_out["had"] = probs
            fair_1x2 = fair_map
            ref_1x2 = {k: round(float(sharp["had"][k]), 3) for k in ("H", "D", "A")}
            ev_1x2 = ev_map
            if ev_map:
                best_side = max(ev_map, key=lambda s: ev_map[s])
                best_ev_pct = ev_map[best_side]
            if not ref_sources and sharp.get("source"):
                ref_sources = [str(sharp["source"])]
            value_bets.extend(bets)

        hkjc_hilo = m.get("hilo")
        sharp_hilo = sharp.get("hilo")
        fair_hilo: dict[str, Any] | None = None
        ev_hilo: dict[str, float] | None = None
        if (
            hkjc_hilo
            and sharp_hilo
            and hkjc_hilo.get("line") == sharp_hilo.get("line")
        ):
            probs, fair_hl, ev_hl, bets = _evaluate_market(
                m, hkjc_hilo, sharp_hilo, "HILO", ("O", "U"), ev_threshold
            )
            true_probs_out["hilo"] = {"line": hkjc_hilo["line"], **probs}
            fair_hilo = {"line": hkjc_hilo["line"], **fair_hl}
            ev_hilo = ev_hl
            value_bets.extend(bets)

        analyzed_matches.append(
            {
                "match_id": mid,
                "league": m["league"],
                "home_team": m["home_team"],
                "away_team": m["away_team"],
                "kickoff_utc": m["kickoff_utc"],
                "hkjc_had": hkjc_had,
                "hkjc_1x2": hkjc_1x2,
                "hkjc_margin_pct": hkjc_margin_pct,
                "fair_1x2": fair_1x2,
                "ref_1x2": ref_1x2,
                "ref_sources": ref_sources,
                "ref_count": len(ref_sources),
                "ev_1x2": ev_1x2,
                "best_side": best_side,
                "best_ev_pct": best_ev_pct,
                "hkjc_hilo": hkjc_hilo,
                "fair_hilo": fair_hilo,
                "ev_hilo": ev_hilo,
                "true_probs": true_probs_out,
                "movement": movement,
                "steam_alert": steam_alert,
            }
        )

    value_bets.sort(key=lambda b: b["ev_pct"], reverse=True)
    max_ev_pct = value_bets[0]["ev_pct"] if value_bets else 0.0

    return {
        "summary": {
            "total_matches": len(analyzed_matches),
            "matched_matches": matched_count,
            "value_bets_count": len(value_bets),
            "steam_alerts_count": steam_count,
            "max_ev_pct": max_ev_pct,
        },
        "matches": analyzed_matches,
        "value_bets": value_bets,
    }
