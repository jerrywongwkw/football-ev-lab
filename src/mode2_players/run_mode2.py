"""Mode 2 pipeline runner: FPL + xG Stat -> fusion -> Dixon-Coles -> dashboard_live.json."""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
from typing import Any

from src.common.confluence import compute_confluence
from src.common.leagues_config import LEAGUES, get_enabled_leagues, get_league_config
from src.common.match_db import upsert_ledger_entries
from src.mode2_players.espn_fetcher import fetch_espn_fixtures
from src.mode2_players.fpl_fetcher import fetch_fpl_players
from src.mode2_players.match_predictor import predict_fixtures
from src.mode2_players.rating_engine import (
    compute_team_ratings,
    fuse_fpl_and_xgstat,
    save_league_ratings,
    score_players,
)
from src.mode2_players.understat_fetcher import fetch_understat_players
from src.mode2_players.xgstat_fetcher import fetch_xgstat_players

DASHBOARD_PATH = Path("public/data/dashboard_live.json")
RATINGS_DIR = Path("data/history")


def _load_json_dict(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _extract_hkjc_matches(dashboard: dict[str, Any]) -> list[dict[str, Any]]:
    """Normalize dashboard_live.json matches into had/hilo schema."""
    out: list[dict[str, Any]] = []
    for m in dashboard.get("matches") or []:
        out.append(
            {
                "match_id": m.get("match_id", ""),
                "league": m.get("league", ""),
                "home_team": m.get("home_team", ""),
                "away_team": m.get("away_team", ""),
                "kickoff_utc": m.get("kickoff_utc", ""),
                "had": m.get("hkjc_had") or m.get("had"),
                "hilo": m.get("hkjc_hilo") or m.get("hilo"),
            }
        )
    return out


def _compact_top_players(rated: list[dict[str, Any]], per_pos: int = 8) -> list[dict[str, Any]]:
    """Return compact top-N players per position (GK/DF/MF/FW) for dashboard_live.json."""
    out: list[dict[str, Any]] = []
    for pos in ("GK", "DF", "MF", "FW"):
        candidates = [
            p for p in rated if p.get("pos_group") == pos and (p.get("minutes") or 0) >= 270
        ]
        if not candidates:
            candidates = [p for p in rated if p.get("pos_group") == pos]
        for p in candidates[:per_pos]:
            out.append(
                {
                    "player_name": p.get("web_name") or p.get("player_name"),
                    "team_title": p.get("team_title"),
                    "pos_group": pos,
                    "minutes": p.get("minutes", 0),
                    "rating": p.get("rating"),
                    "attack_score": p.get("attack_score"),
                    "defense_score": p.get("defense_score"),
                    "xg_fpl": p.get("xg_fpl"),
                    "xg_xgstat": p.get("xg_xgstat"),
                    "xa_fpl": p.get("xa_fpl"),
                    "xa_xgstat": p.get("xa_xgstat"),
                    "saves": p.get("saves"),
                    "goals_conceded": p.get("goals_conceded"),
                    "xgc": round(float(p["xGConceded"]), 2) if p.get("xGConceded") is not None else None,
                    "def_contrib_90": p.get("defensive_contribution_per_90"),
                }
            )
    return out


def _compact_teams(rated: list[dict[str, Any]]) -> dict[str, dict[str, float]]:
    """Compute attack/defense/overall ratings for all teams present in rated players."""
    teams = sorted({str(p.get("team_title") or "") for p in rated if p.get("team_title")})
    return {t: compute_team_ratings(rated, t) for t in teams}


def _run_league_ratings(
    code: str,
    cfg: dict[str, Any],
    use_mock: bool,
    source_override: str | None,
    ratings_dir: Path,
) -> tuple[list[dict[str, Any]], list[str], dict[str, Any], list[str]]:
    """Fetch player sources per leagues_config, fuse, and fall back to cache on failure."""
    errors: list[str] = []
    sources = ["understat"] if source_override == "understat" else cfg.get("player_sources", [])

    if "understat" in sources:
        u_players, u_err = fetch_understat_players(code, use_mock=use_mock)
        if u_err:
            errors.append(u_err)
        if u_players:
            rated = score_players(u_players)
            save_league_ratings(code, rated, output_dir=ratings_dir, data_sources=["understat"])
            return rated, ["understat"], {"understat_count": len(u_players)}, errors

    fpl_players: list[dict[str, Any]] = []
    xgs_players: list[dict[str, Any]] = []
    active_sources: list[str] = []

    if "fpl" in sources:
        fpl_players, f_err = fetch_fpl_players(use_mock=use_mock)
        if f_err:
            errors.append(f_err)
        elif fpl_players:
            active_sources.append("fpl")

    if "xgstat" in sources:
        xgs_players, x_err = fetch_xgstat_players(code, use_mock=use_mock)
        if x_err:
            errors.append(x_err)
        elif xgs_players:
            active_sources.append("xgstat")

    if fpl_players:
        fused, match_stats = fuse_fpl_and_xgstat(fpl_players, xgs_players)
        rated = score_players(fused)
        save_league_ratings(
            code,
            rated,
            output_dir=ratings_dir,
            data_sources=active_sources,
            match_stats=match_stats,
        )
        return rated, active_sources, match_stats, errors

    if xgs_players:
        rated = score_players(xgs_players)
        save_league_ratings(
            code,
            rated,
            output_dir=ratings_dir,
            data_sources=["xgstat"],
            match_stats={"xgstat_count": len(xgs_players)},
        )
        return rated, ["xgstat"], {"xgstat_count": len(xgs_players)}, errors

    # All external sources failed -> preserve last valid cached ratings
    cache_path = ratings_dir / f"player_ratings_{code.lower()}.json"
    cached = _load_json_dict(cache_path)
    cached_players = cached.get("players") or []
    if cached_players:
        return cached_players, ["cache"], cached.get("match_stats") or {}, errors

    return [], [], {}, errors


def run_mode2(
    league_codes: list[str] | None = None,
    use_mock: bool = False,
    source_override: str | None = None,
    dashboard_path: Path = DASHBOARD_PATH,
    ratings_dir: Path = RATINGS_DIR,
) -> dict[str, Any]:
    """Run Mode 2 pipeline for enabled leagues and merge into dashboard_live.json."""
    now_iso = datetime.now(timezone.utc).isoformat()
    targets = [c.upper() for c in league_codes] if league_codes else get_enabled_leagues()

    dashboard = _load_json_dict(dashboard_path)
    hkjc_matches = _extract_hkjc_matches(dashboard)

    mode2_block: dict[str, Any] = {
        "updated_at": now_iso,
        "mode": "MOCK" if use_mock else "LIVE",
    }
    all_errors: list[str] = []

    for code, cfg in LEAGUES.items():
        key_lower = code.lower()
        if code not in targets or not cfg.get("enabled"):
            mode2_block[key_lower] = {"enabled": False, "predictions": []}
            continue

        rated, active_sources, match_stats, r_errs = _run_league_ratings(
            code, cfg, use_mock, source_override, ratings_dir
        )
        all_errors.extend(r_errs)

        fixtures, e_err = fetch_espn_fixtures(code, use_mock=use_mock)
        if e_err:
            all_errors.append(e_err)

        league_hkjc = [
            m for m in hkjc_matches if m.get("league") == cfg.get("hkjc_league")
        ]
        preds = predict_fixtures(fixtures, rated, league_hkjc) if rated else []

        mode2_block[key_lower] = {
            "enabled": True,
            "league": code,
            "data_sources": active_sources,
            "match_stats": match_stats,
            "ratings_count": len(rated),
            "fixtures_count": len(fixtures),
            "teams": _compact_teams(rated),
            "top_players": _compact_top_players(rated),
            "predictions": preds,
        }

    if all_errors:
        mode2_block["errors"] = all_errors

    dashboard["mode2"] = mode2_block
    dashboard["confluence"] = compute_confluence(dashboard)
    dashboard_path.parent.mkdir(parents=True, exist_ok=True)
    dashboard_path.write_text(
        json.dumps(dashboard, ensure_ascii=False, separators=(",", ":")),
        encoding="utf-8",
    )
    if dashboard_path == DASHBOARD_PATH and not use_mock:
        m2_rows: list[dict[str, Any]] = []
        for code_lower in (k.lower() for k in targets):
            block = mode2_block.get(code_lower) or {}
            for pred in block.get("predictions") or []:
                for cand in pred.get("ev_candidates") or []:
                    mkt = str(cand.get("market") or "").upper()
                    m2_rows.append(
                        {
                            "recorded_at": now_iso,
                            "league": block.get("league", "EPL"),
                            "match_date": str(pred.get("kickoff_utc") or "")[:10],
                            "home_team": pred.get("home_team"),
                            "away_team": pred.get("away_team"),
                            "market": mkt,
                            "selection": cand.get("selection"),
                            "line": 2.5 if mkt == "HILO" else "",
                            "odds": cand.get("hkjc_odds"),
                            "model_prob": round(float(cand["model_prob_pct"]) / 100.0, 4) if cand.get("model_prob_pct") is not None else "",
                            "ev_pct": cand.get("ev_pct"),
                            "kelly_pct": cand.get("kelly_stake_pct"),
                        }
                    )
        if m2_rows:
            upsert_ledger_entries(2, m2_rows)
    return mode2_block


def main() -> None:
    parser = argparse.ArgumentParser(description="Run Mode 2 Player Ratings & Dixon-Coles pipeline.")
    parser.add_argument("--league", default=None, help="Optional league code (e.g. EPL).")
    parser.add_argument("--mock", action="store_true", help="Use offline mock data.")
    parser.add_argument(
        "--source",
        default=None,
        choices=["auto", "understat"],
        help="Override player data source (use 'understat' for manual testing).",
    )
    args = parser.parse_args()

    codes = [get_league_config(args.league)["code"]] if args.league else None
    src = None if args.source in (None, "auto") else args.source
    res = run_mode2(league_codes=codes, use_mock=args.mock, source_override=src)
    epl = res.get("epl", {})
    print(
        f"Mode 2 complete ({res['mode']}): "
        f"sources={epl.get('data_sources', [])}, "
        f"ratings={epl.get('ratings_count', 0)}, "
        f"match_stats={epl.get('match_stats', {})}, "
        f"fixtures={epl.get('fixtures_count', 0)}, "
        f"predictions={len(epl.get('predictions', []))}."
    )
    if res.get("errors"):
        for err in res["errors"]:
            print(f"  [WARN] {err}")


if __name__ == "__main__":
    main()
