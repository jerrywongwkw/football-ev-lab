"""Dual-source (FPL + xG Stat) player fusion and Bayesian-shrunk rating engine."""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timezone
from difflib import SequenceMatcher
import json
import math
from pathlib import Path
import re
from statistics import mean, pstdev
from typing import Any
import unicodedata

from src.mode1_odds.team_matcher import normalize_team_name

PRIOR_MINUTES = 450.0  # 5 full matches for standard per-90 stats
PRIOR_MINUTES_LOW_FREQ = 1800.0  # 20 full matches for noisy/low-frequency events

LOW_FREQ_METRICS = {"goals_prevented", "pen_saved90", "finishing", "discipline"}

POSITION_WEIGHTS: dict[str, dict[str, float]] = {
    "GK": {
        "goals_prevented": 0.35,
        "save_rate": 0.20,
        "neg_xgc90": 0.15,
        "cs90": 0.10,
        "bps90": 0.10,
        "pen_saved90": 0.05,
        "discipline": 0.05,
    },
    "DF": {
        "neg_xgc90": 0.30,
        "def_contrib": 0.20,
        "xa90": 0.10,
        "xg90": 0.05,
        "creativity90": 0.05,
        "neg_gc90": 0.10,
        "cs90": 0.05,
        "bps90": 0.10,
        "discipline": 0.05,
    },
    "MF": {
        "creativity90": 0.15,
        "threat90": 0.10,
        "xa90": 0.20,
        "xg90": 0.15,
        "neg_xgc90": 0.125,
        "def_contrib": 0.125,
        "bps90": 0.10,
        "discipline": 0.05,
    },
    "FW": {
        "xg90": 0.40,
        "xa90": 0.15,
        "finishing": 0.15,
        "threat90": 0.15,
        "bps90": 0.10,
        "discipline": 0.05,
    },
}

ATTACK_WEIGHTS: dict[str, dict[str, float]] = {
    "GK": {},
    "DF": {"xa90": 0.50, "xg90": 0.25, "creativity90": 0.25},
    "MF": {"xg90": 0.25, "xa90": 0.35, "creativity90": 0.25, "threat90": 0.15},
    "FW": {"xg90": 0.45, "xa90": 0.20, "finishing": 0.15, "threat90": 0.20},
}

DEFENSE_WEIGHTS: dict[str, dict[str, float]] = {
    "GK": POSITION_WEIGHTS["GK"],
    "DF": {
        "neg_xgc90": 0.45,
        "def_contrib": 0.30,
        "neg_gc90": 0.15,
        "cs90": 0.05,
        "discipline": 0.05,
    },
    "MF": {"neg_xgc90": 0.45, "def_contrib": 0.45, "discipline": 0.10},
    "FW": {"def_contrib": 0.65, "discipline": 0.35},
}

TEAM_DEFENSE_WEIGHTS = {"GK": 0.30, "DF": 0.45, "MF": 0.20, "FW": 0.05}
TEAM_ATTACK_WEIGHTS = {"FW": 0.45, "MF": 0.40, "DF": 0.15}


def normalize_person_name(name: str) -> str:
    """Strip accents and punctuation for cross-source player name matching."""
    ascii_text = (
        unicodedata.normalize("NFKD", name or "")
        .encode("ascii", "ignore")
        .decode("ascii")
    )
    cleaned = re.sub(r"[^a-z0-9\s]", " ", ascii_text.lower())
    return " ".join(cleaned.split())


def is_player_available(player: dict[str, Any]) -> bool:
    """Return False if FPL marks player injured, suspended, or <25% chance to play."""
    status = str(player.get("status") or "a").lower()
    if status in {"i", "s", "u", "n"}:
        return False
    chance = player.get("chance_of_playing_next_round")
    if chance is not None:
        try:
            if int(chance) < 25:
                return False
        except (TypeError, ValueError):
            pass
    return True


def _name_similarity(fpl_p: dict[str, Any], xgs_p: dict[str, Any]) -> float:
    """Compute similarity between an FPL player and an xG Stat player."""
    fpl_names = [
        normalize_person_name(fpl_p.get("player_name", "")),
        normalize_person_name(fpl_p.get("web_name", "")),
    ]
    xgs_names = [
        normalize_person_name(xgs_p.get("player_name", "")),
        normalize_person_name(xgs_p.get("short_name", "")),
    ]
    fpl_names = [n for n in fpl_names if n]
    xgs_names = [n for n in xgs_names if n]

    best = 0.0
    for fn in fpl_names:
        for xn in xgs_names:
            if fn == xn:
                return 1.0
            f_toks = fn.split()
            x_toks = xn.split()
            if f_toks and x_toks and f_toks[-1] == x_toks[-1]:
                if len(f_toks[-1]) >= 4 and f_toks[0][0] == x_toks[0][0]:
                    return 0.95
                best = max(best, 0.80)
            best = max(best, SequenceMatcher(None, fn, xn).ratio())
    return best


def fuse_fpl_and_xgstat(
    fpl_players: list[dict[str, Any]],
    xgstat_players: list[dict[str, Any]],
    xg_weight: float = 0.5,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Align FPL and xG Stat players by team + name and fuse per-90 xG/xA without double counting."""
    xgs_by_team: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for xp in xgstat_players:
        t_norm = normalize_team_name(xp.get("team_title", ""))
        if t_norm:
            xgs_by_team[t_norm].append(xp)

    used_xgs_ids: set[str] = set()
    fused: list[dict[str, Any]] = []
    matched_count = 0

    for fp in fpl_players:
        mins = max(float(fp.get("minutes") or 0), 0.0)
        factor = 90.0 / max(mins, 1.0)
        xg_fpl_90 = float(fp.get("xG") or 0.0) * factor if mins > 0 else 0.0
        xa_fpl_90 = float(fp.get("xA") or 0.0) * factor if mins > 0 else 0.0

        t_norm = normalize_team_name(fp.get("team_title", ""))
        candidates = xgs_by_team.get(t_norm, [])

        best_xp: dict[str, Any] | None = None
        best_score = 0.0
        for xp in candidates:
            pid = str(xp.get("player_id") or "")
            if pid and pid in used_xgs_ids:
                continue
            sim = _name_similarity(fp, xp)
            if sim > best_score:
                best_score = sim
                best_xp = xp

        if best_xp is not None and best_score >= 0.78:
            pid = str(best_xp.get("player_id") or "")
            if pid:
                used_xgs_ids.add(pid)
            matched_count += 1

            xgs_mins = float(best_xp.get("minutes") or 0.0)
            scope_aligned = mins == 0 or abs(xgs_mins - mins) <= max(270.0, 0.35 * mins)
            xgs_factor = 90.0 / xgs_mins if xgs_mins > 0 else 0.0

            if best_xp.get("npxG_per90") is not None:
                xg_xgs_90 = float(best_xp["npxG_per90"])
            elif best_xp.get("xG_per90") is not None:
                xg_xgs_90 = float(best_xp["xG_per90"])
            else:
                raw_xgs_xg = best_xp.get("npxG") if best_xp.get("npxG") is not None else best_xp.get("xG")
                xg_xgs_90 = float(raw_xgs_xg or 0.0) * xgs_factor

            if best_xp.get("xA_per90") is not None:
                xa_xgs_90 = float(best_xp["xA_per90"])
            else:
                xa_xgs_90 = float(best_xp.get("xA") or 0.0) * xgs_factor
            w = max(0.0, min(1.0, xg_weight)) if scope_aligned else 0.0

            fused_xg90 = (1.0 - w) * xg_fpl_90 + w * xg_xgs_90
            fused_xa90 = (1.0 - w) * xa_fpl_90 + w * xa_xgs_90
            sources = ["fpl", "xgstat"] if scope_aligned else ["fpl"]
            xg_xgs_raw = (
                best_xp.get("npxG") if best_xp.get("npxG") is not None else best_xp.get("xG")
            )
            xa_xgs_raw = best_xp.get("xA")
            extra_xgs = {
                "xgs_minutes": int(xgs_mins),
                "psxg_total": best_xp.get("psxg_total"),
                "psxg_per90": best_xp.get("psxg_per90"),
                "cbit_per90": best_xp.get("cbit_per90"),
                "gk_saves_xgs": best_xp.get("gk_saves"),
                "gk_conceded_xgs": best_xp.get("gk_conceded"),
            }
        else:
            fused_xg90 = xg_fpl_90
            fused_xa90 = xa_fpl_90
            sources = ["fpl"]
            xg_xgs_raw = None
            xa_xgs_raw = None
            extra_xgs = {}

        fused.append(
            {
                **fp,
                **extra_xgs,
                "fused_xg90": round(fused_xg90, 4),
                "fused_xa90": round(fused_xa90, 4),
                "xg_fpl": round(float(fp.get("xG") or 0.0), 3),
                "xa_fpl": round(float(fp.get("xA") or 0.0), 3),
                "xg_xgstat": round(float(xg_xgs_raw), 3) if xg_xgs_raw is not None else None,
                "xa_xgstat": round(float(xa_xgs_raw), 3) if xa_xgs_raw is not None else None,
                "fused_sources": sources,
            }
        )

    fpl_active = sum(1 for p in fpl_players if (p.get("minutes") or 0) > 0)
    match_rate = round((matched_count / fpl_active) * 100.0, 2) if fpl_active else 0.0
    stats = {
        "fpl_count": len(fpl_players),
        "fpl_with_minutes": fpl_active,
        "xgstat_count": len(xgstat_players),
        "matched_count": matched_count,
        "match_rate_pct": match_rate,
    }
    return fused, stats


def map_position(pos_str: str) -> str:
    """Map FPL/Understat/xGStat position string into FW, MF, DF, or GK."""
    tokens = (pos_str or "M").upper().split()
    primary = tokens[0] if tokens else "M"
    if "GK" in primary:
        return "GK"
    if primary.startswith("F"):
        return "FW"
    if primary.startswith("D"):
        return "DF"
    return "MF"


def _extract_raw_metrics(player: dict[str, Any]) -> dict[str, float | None]:
    """Extract atomic per-90 / rate metrics (None if unavailable)."""
    mins = float(player.get("minutes") or 0)
    if mins <= 0:
        return {
            "xg90": 0.0,
            "xa90": 0.0,
            "creativity90": 0.0,
            "threat90": 0.0,
            "bps90": 0.0,
            "neg_xgc90": None,
            "neg_gc90": None,
            "cs90": 0.0,
            "save_rate": None,
            "goals_prevented": None,
            "pen_saved90": 0.0,
            "finishing": 0.0,
            "def_contrib": None,
            "discipline": 0.0,
        }

    factor = 90.0 / mins
    xg90 = float(
        player["fused_xg90"]
        if "fused_xg90" in player
        else float(player.get("xG") or 0.0) * factor
    )
    xa90 = float(
        player["fused_xa90"]
        if "fused_xa90" in player
        else float(player.get("xA") or 0.0) * factor
    )
    xg_fpl_tot = float(player.get("xg_fpl") if player.get("xg_fpl") is not None else player.get("xG") or 0.0)
    goals = float(player.get("goals") or 0.0)

    xgc_raw = player.get("xGConceded")
    gc_raw = player.get("goals_conceded")
    neg_xgc90 = -float(xgc_raw) * factor if xgc_raw is not None else None
    neg_gc90 = -float(gc_raw) * factor if gc_raw is not None else None

    saves = player.get("saves")
    save_rate: float | None = None
    if saves is not None and gc_raw is not None and (float(saves) + float(gc_raw)) > 0:
        save_rate = float(saves) / (float(saves) + float(gc_raw))

    psxg = player.get("psxg_total")
    xgs_gc = player.get("gk_conceded_xgs")
    xgs_mins = float(player.get("xgs_minutes") or 0)
    goals_prevented: float | None = None
    if psxg is not None and xgs_gc is not None and xgs_mins > 0:
        goals_prevented = (float(psxg) - float(xgs_gc)) * (90.0 / xgs_mins)
    elif xgc_raw is not None and gc_raw is not None:
        goals_prevented = (float(xgc_raw) - float(gc_raw)) * factor

    def_c_90 = player.get("defensive_contribution_per_90")
    cbi = player.get("clearances_blocks_interceptions")
    tackles = player.get("tackles")
    recov = player.get("recoveries")
    cbit_90 = player.get("cbit_per90")
    if def_c_90 is not None and float(def_c_90) > 0:
        def_contrib: float | None = float(def_c_90)
    elif cbi is not None and tackles is not None:
        def_contrib = (float(cbi) + float(tackles) + float(recov or 0.0)) * factor
    elif cbit_90 is not None:
        def_contrib = float(cbit_90)
    else:
        def_contrib = None

    yc = float(player.get("yellow_cards") or 0.0)
    rc = float(player.get("red_cards") or 0.0)
    og = float(player.get("own_goals") or 0.0)
    pm = float(player.get("penalties_missed") or 0.0)
    discipline = -(0.20 * yc + 1.50 * rc + 1.50 * og + 1.00 * pm) * factor

    return {
        "xg90": xg90,
        "xa90": xa90,
        "creativity90": float(player.get("creativity") or 0.0) * factor,
        "threat90": float(player.get("threat") or 0.0) * factor,
        "bps90": float(player.get("bps") or 0.0) * factor,
        "neg_xgc90": neg_xgc90,
        "neg_gc90": neg_gc90,
        "cs90": float(player.get("clean_sheets") or 0.0) * factor,
        "save_rate": save_rate,
        "goals_prevented": goals_prevented,
        "pen_saved90": float(player.get("penalties_saved") or 0.0) * factor,
        "finishing": (goals - xg_fpl_tot) * factor,
        "def_contrib": def_contrib,
        "discipline": discipline,
    }


def _weighted_sum(
    z_metrics: dict[str, float | None], weights: dict[str, float]
) -> float | None:
    """Compute weighted sum over available non-None metrics, renormalizing weights to 1.0."""
    if not weights:
        return None
    active = [
        (float(z_metrics[k]), float(w))
        for k, w in weights.items()
        if z_metrics.get(k) is not None and w > 0
    ]
    if not active:
        return None
    w_sum = sum(w for _, w in active)
    return sum(val * (w / w_sum) for val, w in active)


def _z_to_score(z: float | None, default: float = 50.0) -> float:
    """Smooth non-saturating mapping from Z-score to [0.0, 99.5] (mean=62, top5%~82-95)."""
    if z is None:
        return default
    score = 62.0 + 35.0 * math.tanh(z / 2.2)
    return round(max(0.0, min(99.5, score)), 2)


def score_players(players: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Score all players (rating, attack_score, defense_score) via position Z-scores & shrinkage."""
    if not players:
        return []

    items: list[dict[str, Any]] = []
    by_pos: dict[str, list[dict[str, Any]]] = defaultdict(list)

    for p in players:
        pos = map_position(str(p.get("position") or p.get("role") or "M"))
        raw_metrics = _extract_raw_metrics(p)
        mins = max(float(p.get("minutes") or 0), 0.0)
        entry = {**p, "pos_group": pos, "_raw": raw_metrics, "_mins": mins}
        items.append(entry)
        by_pos[pos].append(entry)

    # Compute prior mean, shrunk values, and position Z-scores per metric
    for pos, group in by_pos.items():
        metric_names = set(POSITION_WEIGHTS[pos]) | set(ATTACK_WEIGHTS[pos]) | set(DEFENSE_WEIGHTS[pos])
        shrunk_by_metric: dict[str, list[float]] = defaultdict(list)

        for m_name in metric_names:
            active_vals = [
                e["_raw"][m_name]
                for e in group
                if e["_mins"] >= 90.0 and e["_raw"].get(m_name) is not None
            ]
            if not active_vals:
                active_vals = [
                    e["_raw"][m_name]
                    for e in group
                    if e["_raw"].get(m_name) is not None
                ]
            prior_mean = mean(active_vals) if active_vals else 0.0
            prior_mins = PRIOR_MINUTES_LOW_FREQ if m_name in LOW_FREQ_METRICS else PRIOR_MINUTES

            for e in group:
                raw_v = e["_raw"].get(m_name)
                if raw_v is None:
                    e.setdefault("_shrunk", {})[m_name] = None
                else:
                    mins = e["_mins"]
                    shrunk = (mins * raw_v + prior_mins * prior_mean) / (mins + prior_mins)
                    e.setdefault("_shrunk", {})[m_name] = shrunk
                    shrunk_by_metric[m_name].append(shrunk)

        for m_name in metric_names:
            vals_active = [
                e["_shrunk"][m_name]
                for e in group
                if e["_mins"] >= 90.0 and e["_shrunk"].get(m_name) is not None
            ]
            vals = vals_active if len(vals_active) >= 2 else shrunk_by_metric.get(m_name, [])
            mu = mean(vals) if vals else 0.0
            sd = pstdev(vals) if len(vals) > 1 else 0.0
            sd = sd if sd > 1e-9 else 1.0
            for e in group:
                sv = e["_shrunk"].get(m_name)
                e.setdefault("_z", {})[m_name] = None if sv is None else (sv - mu) / sd

    rated: list[dict[str, Any]] = []
    for e in items:
        pos = e["pos_group"]
        z_map = e["_z"]
        z_tot = _weighted_sum(z_map, POSITION_WEIGHTS[pos])
        z_att = _weighted_sum(z_map, ATTACK_WEIGHTS[pos])
        z_def = _weighted_sum(z_map, DEFENSE_WEIGHTS[pos])

        clean = {k: v for k, v in e.items() if not k.startswith("_")}
        clean["rating"] = _z_to_score(z_tot, default=50.0)
        clean["attack_score"] = 50.0 if pos == "GK" else _z_to_score(z_att, default=50.0)
        clean["defense_score"] = _z_to_score(z_def, default=50.0)
        rated.append(clean)

    rated.sort(key=lambda x: x["rating"], reverse=True)
    return rated


def _select_lineup(
    team_players: list[dict[str, Any]], starters_names: list[str] | None = None
) -> list[dict[str, Any]]:
    """Select confirmed starters if provided, else top-11 available by minutes played."""
    if starters_names:
        norm_targets = {normalize_person_name(n) for n in starters_names if n}
        matched = [
            p
            for p in team_players
            if normalize_person_name(p.get("player_name", "")) in norm_targets
            or normalize_person_name(p.get("web_name", "")) in norm_targets
        ]
        if len(matched) >= 5:
            return matched

    available = [p for p in team_players if is_player_available(p)]
    pool = available if len(available) >= 5 else team_players
    return sorted(pool, key=lambda p: p.get("minutes", 0), reverse=True)[:11]


def _group_weighted_avg(
    group_avgs: dict[str, float], weights: dict[str, float], fallback: float
) -> float:
    active = [(group_avgs[pos], w) for pos, w in weights.items() if pos in group_avgs]
    if not active:
        return fallback
    w_sum = sum(w for _, w in active)
    return sum(val * (w / w_sum) for val, w in active)


def compute_team_ratings(
    rated_players: list[dict[str, Any]],
    team_name: str,
    starters_names: list[str] | None = None,
) -> dict[str, float]:
    """Compute team XI attack (FW 45%, MF 40%, DF 15%) and defense (GK 30%, DF 45%, MF 20%, FW 5%)."""
    norm_target = normalize_team_name(team_name)
    team_players = [
        p
        for p in rated_players
        if normalize_team_name(p.get("team_title", "")) == norm_target
    ]
    if not team_players:
        return {"attack": 50.0, "defense": 50.0, "overall": 50.0}

    xi = _select_lineup(team_players, starters_names)
    overall = mean(p["rating"] for p in xi)

    att_by_pos: dict[str, list[float]] = defaultdict(list)
    def_by_pos: dict[str, list[float]] = defaultdict(list)
    for p in xi:
        pos = p.get("pos_group", "MF")
        att_by_pos[pos].append(float(p.get("attack_score", p["rating"])))
        def_by_pos[pos].append(float(p.get("defense_score", p["rating"])))

    att_avgs = {pos: mean(vals) for pos, vals in att_by_pos.items() if vals}
    def_avgs = {pos: mean(vals) for pos, vals in def_by_pos.items() if vals}

    att = _group_weighted_avg(att_avgs, TEAM_ATTACK_WEIGHTS, overall)
    defense = _group_weighted_avg(def_avgs, TEAM_DEFENSE_WEIGHTS, overall)

    return {
        "attack": round(max(0.0, min(99.5, att)), 2),
        "defense": round(max(0.0, min(99.5, defense)), 2),
        "overall": round(max(0.0, min(99.5, overall)), 2),
    }


def save_league_ratings(
    league_code: str,
    rated_players: list[dict[str, Any]],
    output_dir: Path = Path("data/history"),
    data_sources: list[str] | None = None,
    match_stats: dict[str, Any] | None = None,
) -> Path:
    """Save league player ratings (with dual-source audit fields) to JSON."""
    output_dir.mkdir(parents=True, exist_ok=True)
    path = output_dir / f"player_ratings_{league_code.lower()}.json"
    teams = sorted({p.get("team_title", "") for p in rated_players if p.get("team_title")})
    team_summary = {t: compute_team_ratings(rated_players, t) for t in teams}
    payload = {
        "league": league_code.upper(),
        "updated_at": datetime.now(timezone.utc).isoformat(),
        "data_sources": data_sources or ["fpl"],
        "match_stats": match_stats or {},
        "players_count": len(rated_players),
        "teams": team_summary,
        "players": rated_players,
    }
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return path
