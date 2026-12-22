"""Mode 3 CLI runner supporting Walk-Forward backtest and daily settlement."""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
from typing import Any

from src.common.leagues_config import get_league_config
from src.common.report_exporter import (
    DEFAULT_EVO_JSON,
    DEFAULT_MODE3_AH_OU_JSON,
    export_mode3_ah_ou_report,
    export_mode3_report,
)
from src.mode3_ai.features_and_models import (
    run_walk_forward_ah_ou_backtest,
    run_walk_forward_backtest,
)
from src.mode3_ai.history_loader import load_or_fetch_history
from src.mode3_ai.settlement import merge_mode3_into_dashboard, run_settlement

BASELINE_PATH = Path("data/history/mode3_baseline.json")
AH_OU_BASELINE_PATH = DEFAULT_MODE3_AH_OU_JSON


def run_backtest(
    league_code: str = "EPL",
    use_mock: bool = False,
    baseline_path: Path = BASELINE_PATH,
    ah_ou_path: Path = AH_OU_BASELINE_PATH,
) -> dict[str, Any]:
    """Load historical matches, run Walk-Forward backtest, and save baseline JSON."""
    cfg = get_league_config(league_code)
    df, err = load_or_fetch_history(cfg["code"], use_mock=use_mock)
    if df.empty:
        raise RuntimeError(f"Cannot run backtest: empty history ({err})")

    min_train = 120 if use_mock else 380
    step_size = 60 if use_mock else 190
    bt = run_walk_forward_backtest(df, min_train_matches=min_train, step_size=step_size)

    prev_baseline: dict[str, Any] = {}
    if baseline_path.exists():
        try:
            prev_baseline = json.loads(baseline_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            prev_baseline = {}

    seasons = sorted(df["season"].astype(str).unique().tolist())
    payload = {
        "updated_at": datetime.now(timezone.utc).isoformat(),
        "league": cfg["code"],
        "champion_version": prev_baseline.get("champion_version") or "v1-market-anchored",
        "history_matches": int(len(df)),
        "seasons": seasons,
        "fetch_warning": err,
        **({k: prev_baseline[k] for k in ("best_params", "nested_cv", "outer_holdout_metrics") if k in prev_baseline}),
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

    if baseline_path == BASELINE_PATH or ah_ou_path != AH_OU_BASELINE_PATH:
        ah_ou_bt = run_walk_forward_ah_ou_backtest(
            df, min_train_matches=min_train, step_size=step_size
        )
        ah_ou_payload = {
            "updated_at": payload["updated_at"],
            "league": cfg["code"],
            "history_matches": int(len(df)),
            "seasons": seasons,
            **ah_ou_bt,
        }
        ah_ou_path.parent.mkdir(parents=True, exist_ok=True)
        ah_ou_path.write_text(
            json.dumps(ah_ou_payload, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        if ah_ou_path == AH_OU_BASELINE_PATH and baseline_path == BASELINE_PATH:
            export_mode3_ah_ou_report(ah_ou_payload)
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
        if AH_OU_BASELINE_PATH.exists():
            try:
                ah_ou_res = json.loads(AH_OU_BASELINE_PATH.read_text(encoding="utf-8"))
                for mkt_key, mkt_label in (("ou25", "O/U 2.5"), ("ah", "AH")):
                    sub = (ah_ou_res.get(mkt_key) or {}).get("subsets", {}).get("pinnacle_subset", {})
                    if not sub:
                        continue
                    print(f"  [{mkt_label} pinnacle_subset: matches={sub.get('matches', 0)}]")
                    for model_name, mm in (sub.get("metrics") or {}).items():
                        print(
                            f"    * {model_name:18s}: LogLoss={mm.get('log_loss')}, "
                            f"Brier={mm.get('brier_score')}"
                        )
            except Exception:  # noqa: BLE001
                pass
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
