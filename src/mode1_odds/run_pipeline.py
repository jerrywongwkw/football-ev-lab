"""Mode 1 automated odds pipeline: fetch -> snapshot -> analyze -> dashboard JSON."""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
from typing import Any

from src.common.confluence import compute_confluence
from src.common.match_db import upsert_ledger_entries
from src.mode1_odds.analyzer import analyze_matches, load_snapshots
from src.mode1_odds.clv_tracker import update_signals_and_clv
from src.mode1_odds.hkjc_fetcher import fetch_hkjc_matches
from src.mode1_odds.multi_source_fetcher import build_consensus_sharp_map
from src.mode1_odds.sharp_fetcher import SHARP_CACHE_PATH, fetch_sharp_odds_with_meta

SNAPSHOTS_DIR = Path("data/snapshots")
DASHBOARD_OUTPUT_PATH = Path("public/data/dashboard_live.json")


def _append_snapshot(
    snapshot_path: Path, timestamp: str, matches: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """Append current odds snapshot to daily JSON file and return full history."""
    snapshot_path.parent.mkdir(parents=True, exist_ok=True)
    history = load_snapshots(snapshot_path)
    history.append({"timestamp": timestamp, "matches": matches})
    snapshot_path.write_text(
        json.dumps(history, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return history


def _load_preserved_sections(dashboard_path: Path) -> dict[str, Any]:
    """Preserve mode2/mode3/confluence sections when Mode 1 refreshes dashboard_live.json."""
    if not dashboard_path.exists():
        return {}
    try:
        existing = json.loads(dashboard_path.read_text(encoding="utf-8"))
        if not isinstance(existing, dict):
            return {}
        return {
            k: existing[k]
            for k in ("mode2", "mode3", "confluence")
            if k in existing
        }
    except (OSError, ValueError):
        return {}


def run_pipeline(
    use_mock: bool = False,
    dashboard_path: Path = DASHBOARD_OUTPUT_PATH,
    snapshots_dir: Path = SNAPSHOTS_DIR,
    force_sharp: bool | None = None,
    sharp_cache_path: Path = SHARP_CACHE_PATH,
) -> dict[str, Any]:
    """Execute end-to-end Mode 1 pipeline and write public/data/dashboard_live.json."""
    now_utc = datetime.now(timezone.utc)
    now_iso = now_utc.isoformat()
    today_str = now_utc.strftime("%Y-%m-%d")

    api_key = os.getenv("ODDS_API_KEY", "").strip()
    is_mock_sharp = use_mock or not api_key or api_key.upper() == "MOCK"
    if force_sharp is None:
        force_sharp = os.getenv("FORCE_SHARP", "").strip().lower() in {"1", "true", "yes"}

    matches = fetch_hkjc_matches(use_mock=use_mock)
    used_mock_fallback = False
    if not matches and not use_mock and api_key.upper() == "MOCK":
        matches = fetch_hkjc_matches(use_mock=True)
        used_mock_fallback = True
    is_mock_all = use_mock or used_mock_fallback
    sharp_map, sharp_meta = fetch_sharp_odds_with_meta(
        matches,
        use_mock=is_mock_all,
        now_utc=now_utc,
        force_sharp=force_sharp,
        cache_path=sharp_cache_path,
    )
    consensus_map, free_diag = build_consensus_sharp_map(
        matches,
        sharp_map,
        use_mock=is_mock_all,
    )

    snapshot_path = snapshots_dir / f"{today_str}.json"
    history = _append_snapshot(snapshot_path, now_iso, matches)

    analysis = analyze_matches(matches, consensus_map, history)
    clv_summary = update_signals_and_clv(
        analysis["value_bets"], consensus_map, now_utc=now_utc
    )
    preserved = _load_preserved_sections(dashboard_path)
    sharp_ah_matched_count = sum(
        1
        for m in analysis["matches"]
        if m.get("fair_ah")
        and any(
            s in {"pinnacle", "mock_pinnacle", "odds_api"}
            for s in (m.get("ah_ref_sources") or [])
        )
    )
    refresh_meta = {
        "hkjc_updated_at": now_iso,
        **sharp_meta,
        "sharp_ah_matched_count": sharp_ah_matched_count,
        "free_sources": free_diag,
    }
    dashboard = {
        "updated_at": now_iso,
        "mode": "MOCK" if is_mock_all else "LIVE",
        "refresh_meta": refresh_meta,
        "clv_summary": clv_summary,
        **analysis,
        **preserved,
    }
    if "confluence" not in preserved or analysis["value_bets"]:
        dashboard["confluence"] = compute_confluence(dashboard)
    else:
        computed = compute_confluence(dashboard)
        if computed:
            dashboard["confluence"] = computed

    dashboard_path.parent.mkdir(parents=True, exist_ok=True)
    dashboard_path.write_text(
        json.dumps(dashboard, ensure_ascii=False, separators=(",", ":")),
        encoding="utf-8",
    )
    if dashboard_path == DASHBOARD_OUTPUT_PATH and not is_mock_all and analysis["value_bets"]:
        ledger_rows = [
            {
                "recorded_at": now_iso,
                "league": b.get("league"),
                "match_date": str(b.get("kickoff_utc") or "")[:10],
                "home_team": b.get("home_team"),
                "away_team": b.get("away_team"),
                "market": b.get("market"),
                "selection": b.get("selection"),
                "line": b.get("line", 2.5 if str(b.get("market") or "").upper() == "HILO" else ""),
                "odds": b.get("hkjc_odds"),
                "model_prob": round(float(b["true_prob_pct"]) / 100.0, 4) if b.get("true_prob_pct") is not None else "",
                "ev_pct": b.get("ev_pct"),
                "kelly_pct": b.get("kelly_stake_pct"),
            }
            for b in analysis["value_bets"]
        ]
        upsert_ledger_entries(1, ledger_rows)
    return dashboard


def main() -> None:
    parser = argparse.ArgumentParser(description="Run Mode 1 Odds & EV pipeline.")
    parser.add_argument(
        "--mock",
        action="store_true",
        help="Run with offline mock HKJC & Pinnacle data.",
    )
    parser.add_argument(
        "--force-sharp",
        action="store_true",
        help="Bypass sharp TTL cache and remaining-credits guard.",
    )
    args = parser.parse_args()
    result = run_pipeline(
        use_mock=args.mock,
        force_sharp=True if args.force_sharp else None,
    )
    summary = result["summary"]
    print(
        f"Pipeline complete ({result['mode']}): "
        f"{summary['total_matches']} matches, "
        f"{summary['value_bets_count']} value bets, "
        f"max EV={summary['max_ev_pct']}%."
    )


if __name__ == "__main__":
    main()
