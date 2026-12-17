"""Mode 3 CLI runner supporting Walk-Forward backtest and daily settlement."""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
from typing import Any

from src.common.leagues_config import get_league_config
from src.common.report_exporter import DEFAULT_EVO_JSON, export_mode3_report
from src.mode3_ai.features_and_models import run_walk_forward_backtest
from src.mode3_ai.history_loader import load_or_fetch_history
from src.mode3_ai.settlement import merge_mode3_into_dashboard, run_settlement

BASELINE_PATH = Path("data/history/mode3_baseline.json")


def run_backtest(
    league_code: str = "EPL",
    use_mock: bool = False,
    baseline_path: Path = BASELINE_PATH,
) -> dict[str, Any]:
    """Load historical matches, run Walk-Forward backtest, and save baseline JSON."""
    cfg = get_league_config(league_code)
    df, err = load_or_fetch_history(cfg["code"], use_mock=use_mock)
    if df.empty:
        raise RuntimeError(f"Cannot run backtest: empty history ({err})")

    min_train = 120 if use_mock else 380
    step_size = 60 if use_mock else 190
    bt = run_walk_forward_backtest(df, min_train_matches=min_train, step_size=step_size)

    seasons = sorted(df["season"].astype(str).unique().tolist())
    payload = {
        "updated_at": datetime.now(timezone.utc).isoformat(),
        "league": cfg["code"],
        "champion_version": "v1-market-anchored",
        "history_matches": int(len(df)),
        "seasons": seasons,
        "fetch_warning": err,
        **bt,
    }
    baseline_path.parent.mkdir(parents=True, exist_ok=True)
    baseline_path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    merge_mode3_into_dashboard(baseline_data=payload, baseline_path=baseline_path)
    if baseline_path == BASELINE_PATH:
        evo_log: list[dict[str, Any]] | None = None
        if DEFAULT_EVO_JSON.exists():
            try:
                evo_log = json.loads(DEFAULT_EVO_JSON.read_text(encoding="utf-8"))
            except Exception:  # noqa: BLE001
                evo_log = None
        export_mode3_report(payload, evolution_log=evo_log)
    return payload


def main() -> None:
    parser = argparse.ArgumentParser(description="Run Mode 3 AI Backtest or Settlement.")
    parser.add_argument(
        "--mode",
        required=True,
        choices=["backtest", "settle"],
        help="Execution mode: backtest or settle.",
    )
    parser.add_argument("--league", default="EPL", help="League code (default: EPL).")
    parser.add_argument("--mock", action="store_true", help="Use offline mock data.")
    args = parser.parse_args()

    if args.mode == "backtest":
        res = run_backtest(args.league, use_mock=args.mock)
        print(
            f"Mode 3 Backtest ({res['league']}, backend={res['tree_backend']}): "
            f"history={res['history_matches']} matches across {res['seasons']}, "
            f"OOS={res['oos_matches']} ({res['oos_start_date']}..{res['oos_end_date']}), "
            f"folds={res['folds_count']}, avg_T={res['avg_temperature']}"
        )
        for name, m in res["metrics"].items():
            print(
                f"  - {name:20s}: LogLoss={m['log_loss']:.4f}, "
                f"Brier={m['brier_score']:.4f}, "
                f"Bets={m['sim_bets']}, ROI={m['sim_roi_pct']}%"
            )
    else:
        summary = run_settlement(args.league, use_mock=args.mock)
        print(
            f"Mode 3 Settlement ({args.league}): "
            f"total_signals={summary['total_signals']}, "
            f"settled={summary['settled_bets']} (new={summary['newly_settled']}), "
            f"ROI={summary['roi_pct']}%, avg_CLV={summary['avg_clv_pct']}%"
        )


if __name__ == "__main__":
    main()
