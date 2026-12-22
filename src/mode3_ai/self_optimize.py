"""Weekly Optuna Nested Walk-Forward CV self-optimization & Champion/Challenger gatekeeper."""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
from typing import Any

import optuna
import pandas as pd

from src.common.leagues_config import get_league_config
from src.common.report_exporter import export_mode3_report
from src.mode3_ai.features_and_models import run_walk_forward_backtest
from src.mode3_ai.history_loader import load_or_fetch_history
from src.mode3_ai.settlement import merge_mode3_into_dashboard

optuna.logging.set_verbosity(optuna.logging.WARNING)

EVOLUTION_LOG_PATH = Path("data/history/ai_evolution_log.json")
BASELINE_PATH = Path("data/history/mode3_baseline.json")
DASHBOARD_PATH = Path("public/data/dashboard_live.json")
MAX_EVOLUTION_ENTRIES = 20


def load_evolution_log(log_path: Path = EVOLUTION_LOG_PATH) -> list[dict[str, Any]]:
    if not log_path.exists():
        return []
    try:
        data = json.loads(log_path.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except (OSError, ValueError):
        return []


def save_evolution_log(
    entries: list[dict[str, Any]], log_path: Path = EVOLUTION_LOG_PATH
) -> None:
    log_path.parent.mkdir(parents=True, exist_ok=True)
    trimmed = entries[-MAX_EVOLUTION_ENTRIES:]
    log_path.write_text(
        json.dumps(trimmed, ensure_ascii=False, indent=2), encoding="utf-8"
    )


def split_nested_holdout(
    df: pd.DataFrame, holdout_matches: int = 300
) -> tuple[pd.DataFrame, str]:
    """Split df chronologically into inner Optuna tuning set and outer unseen holdout cutoff.

    Guarantees inner_df['date'].max() < outer_cutoff_date with zero date overlap.
    """
    ordered = df.sort_values(["date", "home_team", "away_team"]).reset_index(drop=True)
    target_holdout = min(holdout_matches, max(40, int(len(ordered) * 0.25)))
    unique_dates = sorted(ordered["date"].astype(str).unique())

    cum = 0
    cutoff_date = unique_dates[-1]
    for d in reversed(unique_dates):
        cum += int((ordered["date"].astype(str) == d).sum())
        cutoff_date = d
        if cum >= target_holdout:
            break

    inner_df = ordered[ordered["date"].astype(str) < cutoff_date].copy()
    if inner_df.empty:
        raise ValueError("Inner tuning set is empty after holdout split.")
    assert str(inner_df["date"].max()) < cutoff_date
    return inner_df, cutoff_date


def evaluate_champion_vs_challenger(
    champion_metrics: dict[str, Any],
    challenger_metrics: dict[str, Any],
) -> tuple[bool, str]:
    """Gatekeeper: Challenger promotes ONLY if both LogLoss and Brier strictly improve."""
    champ_ll = float(champion_metrics.get("log_loss", 99.0))
    champ_bs = float(champion_metrics.get("brier_score", 99.0))
    chal_ll = float(challenger_metrics.get("log_loss", 99.0))
    chal_bs = float(challenger_metrics.get("brier_score", 99.0))

    if chal_ll < champ_ll and chal_bs < champ_bs:
        return True, "PROMOTED"
    return False, "REJECTED"


def _bt_with_params(
    df: pd.DataFrame,
    params: dict[str, Any] | None,
    min_train: int,
    step_size: int,
    eval_start_date: str | None = None,
) -> dict[str, Any]:
    p = params or {}
    return run_walk_forward_backtest(
        df,
        min_train_matches=min_train,
        step_size=step_size,
        dc_weight=float(p.get("dc_weight", 0.35)),
        lgbm_params={
            "learning_rate": float(p.get("learning_rate", 0.04)),
            "num_leaves": int(p.get("num_leaves", 15)),
            "min_child_samples": int(p.get("min_child_samples", 25)),
        },
        exp_decay_halflife=p.get("exp_decay_halflife"),
        eval_start_date=eval_start_date,
        l2_reg=float(p.get("l2_reg", 0.05)),
        max_logit_shift=float(p.get("max_logit_shift", 0.25)),
    )


def run_self_optimize(
    league_code: str = "EPL",
    n_trials: int = 25,
    timeout_sec: int = 60,
    holdout_matches: int = 300,
    use_mock: bool = False,
    baseline_path: Path = BASELINE_PATH,
    evolution_log_path: Path = EVOLUTION_LOG_PATH,
    dashboard_path: Path = DASHBOARD_PATH,
) -> dict[str, Any]:
    """Run Nested Walk-Forward Optuna tuning (inner) and Champion/Challenger gatekeeper (outer)."""
    cfg = get_league_config(league_code)
    df, err = load_or_fetch_history(cfg["code"], use_mock=use_mock)
    if df.empty:
        raise RuntimeError(f"Empty history for self-optimization ({err})")

    min_train = 100 if use_mock else 380
    step_size = 50 if use_mock else 190
    inner_df, outer_cutoff_date = split_nested_holdout(df, holdout_matches=holdout_matches)

    # Load or initialize Champion baseline on full dataset
    baseline: dict[str, Any] = {}
    if baseline_path.exists():
        try:
            baseline = json.loads(baseline_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            baseline = {}

    evo_log = load_evolution_log(evolution_log_path)
    champ_params = baseline.get("best_params") or {}
    champ_version = str(baseline.get("champion_version") or "v1-market-anchored")
    if not champ_params:
        promoted_entries = [e for e in evo_log if e.get("decision") == "PROMOTED" and e.get("best_params")]
        if promoted_entries:
            latest_champ = promoted_entries[-1]
            champ_params = dict(latest_champ["best_params"])
            champ_version = str(latest_champ.get("champion_version") or champ_version)

    # Evaluate Champion strictly on the unseen outer holdout set
    champ_outer_bt = _bt_with_params(
        df, champ_params, min_train, step_size, eval_start_date=outer_cutoff_date
    )
    champ_outer_mc = champ_outer_bt["subsets"]["overall"]["metrics"]["model_c_market_anchored"]
    outer_mkt = champ_outer_bt["subsets"]["overall"]["metrics"]["market_baseline"]

    def _objective(trial: optuna.Trial) -> float:
        trial_params = {
            "dc_weight": trial.suggest_float("dc_weight", 0.20, 0.55),
            "learning_rate": trial.suggest_float("learning_rate", 0.02, 0.08),
            "num_leaves": trial.suggest_int("num_leaves", 7, 31),
            "min_child_samples": trial.suggest_int("min_child_samples", 15, 45),
            "exp_decay_halflife": trial.suggest_categorical(
                "exp_decay_halflife", [None, 380.0, 760.0]
            ),
            "l2_reg": trial.suggest_float("l2_reg", 0.005, 0.10, log=True),
            "max_logit_shift": trial.suggest_float("max_logit_shift", 0.15, 0.40),
        }
        res = _bt_with_params(inner_df, trial_params, min_train, step_size)
        return float(res["subsets"]["overall"]["metrics"]["model_c_market_anchored"]["log_loss"])

    study = optuna.create_study(
        direction="minimize", sampler=optuna.samplers.TPESampler(seed=42)
    )
    study.optimize(_objective, n_trials=n_trials, timeout=timeout_sec)
    best_params = dict(study.best_params)

    # Evaluate Challenger strictly on the unseen outer holdout set
    chal_outer_bt = _bt_with_params(
        df, best_params, min_train, step_size, eval_start_date=outer_cutoff_date
    )
    chal_outer_mc = chal_outer_bt["subsets"]["overall"]["metrics"]["model_c_market_anchored"]

    promoted, decision = evaluate_champion_vs_challenger(champ_outer_mc, chal_outer_mc)
    now_iso = datetime.now(timezone.utc).isoformat()

    next_ver_num = sum(1 for e in evo_log if e.get("decision") == "PROMOTED") + 2
    new_version = f"v{next_ver_num}-nested" if promoted else champ_version

    nested_info = {
        "inner_matches": int(len(inner_df)),
        "inner_max_date": str(inner_df["date"].max()),
        "outer_start_date": outer_cutoff_date,
        "outer_matches": int(champ_outer_bt["oos_matches"]),
        "outer_market_log_loss": outer_mkt.get("log_loss"),
        "outer_market_brier": outer_mkt.get("brier_score"),
    }

    evo_entry = {
        "timestamp": now_iso,
        "decision": decision,
        "champion_version": new_version,
        "nested_cv": nested_info,
        "champion_log_loss": champ_outer_mc.get("log_loss"),
        "champion_brier": champ_outer_mc.get("brier_score"),
        "challenger_log_loss": chal_outer_mc.get("log_loss"),
        "challenger_brier": chal_outer_mc.get("brier_score"),
        "benchmark_status": (
            chal_outer_bt["benchmark_status"]
            if promoted
            else champ_outer_bt["benchmark_status"]
        ),
        "trials_completed": len(study.trials),
        "best_params": best_params,
    }
    evo_log.append(evo_entry)
    save_evolution_log(evo_log, evolution_log_path)

    active_params = best_params if promoted else champ_params
    full_bt = _bt_with_params(df, active_params, min_train, step_size)
    baseline = {
        "updated_at": now_iso,
        "league": cfg["code"],
        "champion_version": new_version,
        "history_matches": int(len(df)),
        "seasons": sorted(df["season"].astype(str).unique().tolist()),
        "best_params": active_params,
        "nested_cv": nested_info,
        "outer_holdout_metrics": {
            "champion_outer": champ_outer_mc,
            "challenger_outer": chal_outer_mc,
            "market_outer": outer_mkt,
        },
        **full_bt,
    }
    baseline_path.parent.mkdir(parents=True, exist_ok=True)
    baseline_path.write_text(
        json.dumps(baseline, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    merge_mode3_into_dashboard(
        baseline_data=baseline,
        dashboard_path=dashboard_path,
        baseline_path=baseline_path,
        evolution_log_path=evolution_log_path,
    )
    if baseline_path == BASELINE_PATH:
        export_mode3_report(baseline, evolution_log=evo_log)
    return {
        "decision": decision,
        "champion_version": new_version,
        "benchmark_status": baseline.get("benchmark_status"),
        "nested_cv": nested_info,
        "champion_outer": champ_outer_mc,
        "challenger_outer": chal_outer_mc,
        "market_outer": outer_mkt,
        "trials_completed": len(study.trials),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Run Mode 3 Nested CV Optuna self-optimization.")
    parser.add_argument("--league", default="EPL")
    parser.add_argument("--trials", type=int, default=25)
    parser.add_argument("--timeout", type=int, default=60)
    parser.add_argument("--holdout", type=int, default=300)
    parser.add_argument("--mock", action="store_true")
    args = parser.parse_args()

    res = run_self_optimize(
        league_code=args.league,
        n_trials=args.trials,
        timeout_sec=args.timeout,
        holdout_matches=args.holdout,
        use_mock=args.mock,
    )
    ncv = res["nested_cv"]
    print(
        f"Mode 3 Nested Self-Optimize ({res['decision']}): "
        f"version={res['champion_version']}, "
        f"benchmark={res['benchmark_status']}, "
        f"inner<={ncv['inner_max_date']} ({ncv['inner_matches']}), "
        f"outer>={ncv['outer_start_date']} ({ncv['outer_matches']}), "
        f"champ_outer_LL={res['champion_outer'].get('log_loss')}, "
        f"chal_outer_LL={res['challenger_outer'].get('log_loss')}, "
        f"mkt_outer_LL={res['market_outer'].get('log_loss')}"
    )


if __name__ == "__main__":
    main()
