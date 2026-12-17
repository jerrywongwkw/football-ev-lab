"""Weekly Optuna self-optimization & Champion vs. Challenger gatekeeper."""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
from typing import Any

import optuna

from src.common.leagues_config import get_league_config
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


def run_self_optimize(
    league_code: str = "EPL",
    n_trials: int = 25,
    timeout_sec: int = 60,
    use_mock: bool = False,
    baseline_path: Path = BASELINE_PATH,
    evolution_log_path: Path = EVOLUTION_LOG_PATH,
    dashboard_path: Path = DASHBOARD_PATH,
) -> dict[str, Any]:
    """Run Optuna hyperparameter search and Champion/Challenger gatekeeper."""
    cfg = get_league_config(league_code)
    df, err = load_or_fetch_history(cfg["code"], use_mock=use_mock)
    if df.empty:
        raise RuntimeError(f"Empty history for self-optimization ({err})")

    min_train = 120 if use_mock else 380
    step_size = 60 if use_mock else 190

    # Load or initialize Champion baseline
    baseline: dict[str, Any] = {}
    if baseline_path.exists():
        try:
            baseline = json.loads(baseline_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            baseline = {}

    if not baseline or "model_c_market_anchored" not in (baseline.get("metrics") or {}):
        bt_init = run_walk_forward_backtest(
            df, min_train_matches=min_train, step_size=step_size
        )
        baseline = {
            "updated_at": datetime.now(timezone.utc).isoformat(),
            "league": cfg["code"],
            "champion_version": "v1-market-anchored",
            "history_matches": int(len(df)),
            "seasons": sorted(df["season"].astype(str).unique().tolist()),
            **bt_init,
        }
        baseline_path.parent.mkdir(parents=True, exist_ok=True)
        baseline_path.write_text(
            json.dumps(baseline, ensure_ascii=False, indent=2), encoding="utf-8"
        )

    champ_version = str(baseline.get("champion_version") or "v1-market-anchored")
    champ_mc = (baseline.get("metrics") or {}).get("model_c_market_anchored") or {}

    def _objective(trial: optuna.Trial) -> float:
        dc_w = trial.suggest_float("dc_weight", 0.20, 0.55)
        lr = trial.suggest_float("learning_rate", 0.02, 0.08)
        leaves = trial.suggest_int("num_leaves", 7, 31)
        min_child = trial.suggest_int("min_child_samples", 15, 45)
        halflife = trial.suggest_categorical("exp_decay_halflife", [None, 380.0, 760.0])

        res = run_walk_forward_backtest(
            df,
            min_train_matches=min_train,
            step_size=step_size,
            dc_weight=dc_w,
            lgbm_params={
                "learning_rate": lr,
                "num_leaves": leaves,
                "min_child_samples": min_child,
            },
            exp_decay_halflife=halflife,
        )
        return float(res["metrics"]["model_c_market_anchored"]["log_loss"])

    study = optuna.create_study(
        direction="minimize", sampler=optuna.samplers.TPESampler(seed=42)
    )
    study.optimize(_objective, n_trials=n_trials, timeout=timeout_sec)

    best_params = dict(study.best_params)
    chal_bt = run_walk_forward_backtest(
        df,
        min_train_matches=min_train,
        step_size=step_size,
        dc_weight=float(best_params["dc_weight"]),
        lgbm_params={
            "learning_rate": float(best_params["learning_rate"]),
            "num_leaves": int(best_params["num_leaves"]),
            "min_child_samples": int(best_params["min_child_samples"]),
        },
        exp_decay_halflife=best_params["exp_decay_halflife"],
    )
    chal_mc = chal_bt["metrics"]["model_c_market_anchored"]

    promoted, decision = evaluate_champion_vs_challenger(champ_mc, chal_mc)
    now_iso = datetime.now(timezone.utc).isoformat()

    evo_log = load_evolution_log(evolution_log_path)
    next_ver_num = sum(1 for e in evo_log if e.get("decision") == "PROMOTED") + 2
    new_version = f"v{next_ver_num}-optuna" if promoted else champ_version

    evo_entry = {
        "timestamp": now_iso,
        "decision": decision,
        "champion_version": new_version,
        "champion_log_loss": champ_mc.get("log_loss"),
        "champion_brier": champ_mc.get("brier_score"),
        "challenger_log_loss": chal_mc.get("log_loss"),
        "challenger_brier": chal_mc.get("brier_score"),
        "benchmark_status": chal_bt["benchmark_status"] if promoted else baseline.get("benchmark_status"),
        "trials_completed": len(study.trials),
        "best_params": best_params,
    }
    evo_log.append(evo_entry)
    save_evolution_log(evo_log, evolution_log_path)

    if promoted:
        baseline = {
            "updated_at": now_iso,
            "league": cfg["code"],
            "champion_version": new_version,
            "history_matches": int(len(df)),
            "seasons": sorted(df["season"].astype(str).unique().tolist()),
            "best_params": best_params,
            **chal_bt,
        }
        baseline_path.write_text(
            json.dumps(baseline, ensure_ascii=False, indent=2), encoding="utf-8"
        )

    merge_mode3_into_dashboard(
        baseline_data=baseline,
        dashboard_path=dashboard_path,
        baseline_path=baseline_path,
        evolution_log_path=evolution_log_path,
    )
    return {
        "decision": decision,
        "champion_version": new_version,
        "benchmark_status": baseline.get("benchmark_status"),
        "champion_metrics": champ_mc,
        "challenger_metrics": chal_mc,
        "trials_completed": len(study.trials),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Run Mode 3 Optuna self-optimization.")
    parser.add_argument("--league", default="EPL")
    parser.add_argument("--trials", type=int, default=25)
    parser.add_argument("--timeout", type=int, default=60)
    parser.add_argument("--mock", action="store_true")
    args = parser.parse_args()

    res = run_self_optimize(
        league_code=args.league,
        n_trials=args.trials,
        timeout_sec=args.timeout,
        use_mock=args.mock,
    )
    print(
        f"Mode 3 Self-Optimize ({res['decision']}): "
        f"version={res['champion_version']}, "
        f"benchmark={res['benchmark_status']}, "
        f"champ_LL={res['champion_metrics'].get('log_loss')}, "
        f"chal_LL={res['challenger_metrics'].get('log_loss')}, "
        f"trials={res['trials_completed']}"
    )


if __name__ == "__main__":
    main()
