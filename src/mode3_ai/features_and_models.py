"""No-leakage differential features, L2-shrunk Model C, and same-timestamp EV evaluation."""

from __future__ import annotations

from collections import defaultdict, deque
from datetime import datetime
from typing import Any

import numpy as np
import pandas as pd
from scipy.optimize import minimize, minimize_scalar

from src.common.devig import calc_clv, calc_ev, devig_power
from src.common.match_db import settle_asian_handicap
from src.mode2_players.match_predictor import dixon_coles_matrix, matrix_to_markets

try:
    from lightgbm import LGBMClassifier
except ImportError:  # pragma: no cover
    LGBMClassifier = None

from sklearn.ensemble import HistGradientBoostingClassifier

OUTCOME_TO_IDX = {"H": 0, "D": 1, "A": 2}
EMA_ALPHA = 0.15
PRIOR_GOALS = 1.35
PRIOR_SHOTS = 11.5
PRIOR_SOT = 4.0
PRIOR_CORNERS = 5.0

# Reduced-overfitting differential/ratio features; closing odds strictly excluded
FEATURE_COLS = [
    "h_gf_5",
    "h_ga_5",
    "h_gf_10",
    "h_ga_10",
    "a_gf_5",
    "a_ga_5",
    "a_gf_10",
    "a_ga_10",
    "h_ema_att",
    "h_ema_def",
    "a_ema_att",
    "a_ema_def",
    "h_home_gd_5",
    "a_away_gd_5",
    "shot_diff_5",
    "sot_diff_5",
    "corner_diff_5",
    "sot_ratio_diff_5",
    "h_rest_days",
    "a_rest_days",
    "proxy_att_diff",
    "proxy_def_diff",
    "mkt_open_pH",
    "mkt_open_pD",
    "mkt_open_pA",
]


def _safe_devig_probs(h: float, d: float, a: float) -> tuple[float, float, float]:
    try:
        probs = devig_power([float(h), float(d), float(a)])
        return float(probs[0]), float(probs[1]), float(probs[2])
    except ValueError:
        return 0.40, 0.27, 0.33


def build_pre_match_features(
    df: pd.DataFrame,
) -> tuple[pd.DataFrame, np.ndarray, pd.DataFrame]:
    """Build strictly pre-match rolling differential features with zero leakage.

    PSCH/PSCD/PSCA closing odds are NEVER included in FEATURE_COLS.
    """
    ordered = df.sort_values(["date", "home_team", "away_team"]).reset_index(drop=True)

    gf_hist: dict[str, deque[int]] = defaultdict(lambda: deque(maxlen=10))
    ga_hist: dict[str, deque[int]] = defaultdict(lambda: deque(maxlen=10))
    shots_hist: dict[str, deque[float]] = defaultdict(lambda: deque(maxlen=5))
    sot_hist: dict[str, deque[float]] = defaultdict(lambda: deque(maxlen=5))
    corners_hist: dict[str, deque[float]] = defaultdict(lambda: deque(maxlen=5))
    home_gd_hist: dict[str, deque[int]] = defaultdict(lambda: deque(maxlen=5))
    away_gd_hist: dict[str, deque[int]] = defaultdict(lambda: deque(maxlen=5))
    ema_att: dict[str, float] = defaultdict(lambda: PRIOR_GOALS)
    ema_def: dict[str, float] = defaultdict(lambda: PRIOR_GOALS)
    last_date: dict[str, datetime] = {}

    feat_rows: list[dict[str, float]] = []
    meta_rows: list[dict[str, Any]] = []
    targets: list[int] = []

    has_shots = {"hs", "as_", "hst", "ast", "hc", "ac"} <= set(ordered.columns)
    has_avg = {"avg_h", "avg_d", "avg_a"} <= set(ordered.columns)

    for row in ordered.itertuples(index=False):
        ht = str(row.home_team)
        at = str(row.away_team)
        dt = datetime.strptime(str(row.date)[:10], "%Y-%m-%d")

        h_gf_list = list(gf_hist[ht])
        h_ga_list = list(ga_hist[ht])
        a_gf_list = list(gf_hist[at])
        a_ga_list = list(ga_hist[at])

        h_shots_5 = float(np.mean(shots_hist[ht])) if shots_hist[ht] else PRIOR_SHOTS
        a_shots_5 = float(np.mean(shots_hist[at])) if shots_hist[at] else PRIOR_SHOTS
        h_sot_5 = float(np.mean(sot_hist[ht])) if sot_hist[ht] else PRIOR_SOT
        a_sot_5 = float(np.mean(sot_hist[at])) if sot_hist[at] else PRIOR_SOT
        h_corners_5 = float(np.mean(corners_hist[ht])) if corners_hist[ht] else PRIOR_CORNERS
        a_corners_5 = float(np.mean(corners_hist[at])) if corners_hist[at] else PRIOR_CORNERS

        h_sot_ratio = h_sot_5 / max(h_shots_5, 1.0)
        a_sot_ratio = a_sot_5 / max(a_shots_5, 1.0)

        h_att = ema_att[ht]
        h_def = ema_def[ht]
        a_att = ema_att[at]
        a_def = ema_def[at]

        h_rest = float(min(21, max(2, (dt - last_date[ht]).days))) if ht in last_date else 7.0
        a_rest = float(min(21, max(2, (dt - last_date[at]).days))) if at in last_date else 7.0

        open_pH, open_pD, open_pA = _safe_devig_probs(row.open_h, row.open_d, row.open_a)
        close_pH, close_pD, close_pA = _safe_devig_probs(row.close_h, row.close_d, row.close_a)

        ref_h = float(row.avg_h) if has_avg else float(row.open_h)
        ref_d = float(row.avg_d) if has_avg else float(row.open_d)
        ref_a = float(row.avg_a) if has_avg else float(row.open_a)

        feat_rows.append(
            {
                "h_gf_5": float(np.mean(h_gf_list[-5:])) if h_gf_list else PRIOR_GOALS,
                "h_ga_5": float(np.mean(h_ga_list[-5:])) if h_ga_list else PRIOR_GOALS,
                "h_gf_10": float(np.mean(h_gf_list)) if h_gf_list else PRIOR_GOALS,
                "h_ga_10": float(np.mean(h_ga_list)) if h_ga_list else PRIOR_GOALS,
                "a_gf_5": float(np.mean(a_gf_list[-5:])) if a_gf_list else PRIOR_GOALS,
                "a_ga_5": float(np.mean(a_ga_list[-5:])) if a_ga_list else PRIOR_GOALS,
                "a_gf_10": float(np.mean(a_gf_list)) if a_gf_list else PRIOR_GOALS,
                "a_ga_10": float(np.mean(a_ga_list)) if a_ga_list else PRIOR_GOALS,
                "h_ema_att": h_att,
                "h_ema_def": h_def,
                "a_ema_att": a_att,
                "a_ema_def": a_def,
                "h_home_gd_5": float(np.mean(home_gd_hist[ht])) if home_gd_hist[ht] else 0.0,
                "a_away_gd_5": float(np.mean(away_gd_hist[at])) if away_gd_hist[at] else 0.0,
                "shot_diff_5": h_shots_5 - a_shots_5,
                "sot_diff_5": h_sot_5 - a_sot_5,
                "corner_diff_5": h_corners_5 - a_corners_5,
                "sot_ratio_diff_5": h_sot_ratio - a_sot_ratio,
                "h_rest_days": h_rest,
                "a_rest_days": a_rest,
                "proxy_att_diff": h_att - a_def,
                "proxy_def_diff": a_att - h_def,
                "mkt_open_pH": open_pH,
                "mkt_open_pD": open_pD,
                "mkt_open_pA": open_pA,
            }
        )
        meta_rows.append(
            {
                "season": str(row.season),
                "date": str(row.date)[:10],
                "home_team": ht,
                "away_team": at,
                "fthg": int(row.fthg),
                "ftag": int(row.ftag),
                "ftr": str(row.ftr),
                "open_h": float(row.open_h),
                "open_d": float(row.open_d),
                "open_a": float(row.open_a),
                "ref_h": ref_h,
                "ref_d": ref_d,
                "ref_a": ref_a,
                "close_h": float(row.close_h),
                "close_d": float(row.close_d),
                "close_a": float(row.close_a),
                "close_pH": close_pH,
                "close_pD": close_pD,
                "close_pA": close_pA,
            }
        )
        targets.append(OUTCOME_TO_IDX[str(row.ftr)])

        # Post-match state update strictly AFTER extracting pre-match features
        hg = int(row.fthg)
        ag = int(row.ftag)
        gf_hist[ht].append(hg)
        ga_hist[ht].append(ag)
        gf_hist[at].append(ag)
        ga_hist[at].append(hg)
        home_gd_hist[ht].append(hg - ag)
        away_gd_hist[at].append(ag - hg)
        if has_shots:
            shots_hist[ht].append(float(row.hs))
            shots_hist[at].append(float(row.as_))
            sot_hist[ht].append(float(row.hst))
            sot_hist[at].append(float(row.ast))
            corners_hist[ht].append(float(row.hc))
            corners_hist[at].append(float(row.ac))
        ema_att[ht] = (1.0 - EMA_ALPHA) * ema_att[ht] + EMA_ALPHA * hg
        ema_def[ht] = (1.0 - EMA_ALPHA) * ema_def[ht] + EMA_ALPHA * ag
        ema_att[at] = (1.0 - EMA_ALPHA) * ema_att[at] + EMA_ALPHA * ag
        ema_def[at] = (1.0 - EMA_ALPHA) * ema_def[at] + EMA_ALPHA * hg
        last_date[ht] = dt
        last_date[at] = dt

    return pd.DataFrame(feat_rows, columns=FEATURE_COLS), np.array(targets, dtype=int), pd.DataFrame(meta_rows)


class DixonColesBaseline:
    """Model A: Dixon-Coles Poisson predictor driven by pre-match EMA strengths."""

    def __init__(self) -> None:
        self.league_avg_goals = PRIOR_GOALS
        self.home_boost = 1.12

    def fit(self, meta_train: pd.DataFrame) -> "DixonColesBaseline":
        if not meta_train.empty:
            avg_h = float(meta_train["fthg"].mean())
            avg_a = float(meta_train["ftag"].mean())
            self.league_avg_goals = max(0.8, (avg_h + avg_a) / 2.0)
            self.home_boost = max(1.0, min(1.30, avg_h / max(avg_a, 0.5)))
        return self

    def predict_matrices(self, X: pd.DataFrame) -> list[np.ndarray]:
        mats: list[np.ndarray] = []
        base = self.league_avg_goals
        for row in X.itertuples(index=False):
            lam_h = max(0.35, min(3.8, self.home_boost * (row.h_ema_att * row.a_ema_def) / base))
            lam_a = max(0.30, min(3.5, (row.a_ema_att * row.h_ema_def) / base))
            mats.append(dixon_coles_matrix(lam_h, lam_a))
        return mats

    def predict_proba(self, X: pd.DataFrame) -> np.ndarray:
        mats = self.predict_matrices(X)
        probs = np.zeros((len(mats), 3), dtype=float)
        for idx, mat in enumerate(mats):
            p1x2 = matrix_to_markets(mat)["probs_1x2"]
            probs[idx] = [p1x2["H"], p1x2["D"], p1x2["A"]]
        probs = np.clip(probs, 1e-6, 1.0)
        return probs / probs.sum(axis=1, keepdims=True)


class TreeProbModel:
    """Model B: LightGBM multiclass classifier with sklearn HistGradientBoosting fallback."""

    def __init__(self, params: dict[str, Any] | None = None) -> None:
        p = params or {}
        self.backend = "lightgbm" if LGBMClassifier is not None else "sklearn_hgb"
        if LGBMClassifier is not None:
            self.model = LGBMClassifier(
                objective="multiclass",
                num_class=3,
                n_estimators=int(p.get("n_estimators", 120)),
                learning_rate=float(p.get("learning_rate", 0.04)),
                max_depth=int(p.get("max_depth", 4)),
                num_leaves=int(p.get("num_leaves", 15)),
                min_child_samples=int(p.get("min_child_samples", 25)),
                subsample=0.8,
                colsample_bytree=0.8,
                random_state=42,
                verbose=-1,
            )
        else:
            self.model = HistGradientBoostingClassifier(
                max_iter=int(p.get("n_estimators", 120)),
                learning_rate=float(p.get("learning_rate", 0.04)),
                max_depth=int(p.get("max_depth", 4)),
                min_samples_leaf=int(p.get("min_child_samples", 25)),
                random_state=42,
            )

    def fit(
        self, X: pd.DataFrame, y: np.ndarray, sample_weight: np.ndarray | None = None
    ) -> "TreeProbModel":
        if sample_weight is not None:
            self.model.fit(X, y, sample_weight=sample_weight)
        else:
            self.model.fit(X, y)
        return self

    def predict_proba(self, X: pd.DataFrame) -> np.ndarray:
        probs = np.asarray(self.model.predict_proba(X), dtype=float)
        probs = np.clip(probs, 1e-6, 1.0)
        return probs / probs.sum(axis=1, keepdims=True)


class TemperatureScaler:
    """Scalar Temperature Scaling calibration for standalone ensemble."""

    def __init__(self, temperature: float = 1.0) -> None:
        self.temperature = float(temperature)

    @staticmethod
    def _apply_temp(probs: np.ndarray, temp: float) -> np.ndarray:
        logits = np.log(np.clip(probs, 1e-12, 1.0)) / max(temp, 1e-3)
        logits -= np.max(logits, axis=1, keepdims=True)
        exp_l = np.exp(logits)
        calibrated = exp_l / exp_l.sum(axis=1, keepdims=True)
        calibrated = np.clip(calibrated, 1e-9, 1.0 - 1e-9)
        return calibrated / calibrated.sum(axis=1, keepdims=True)

    def fit(self, val_probs: np.ndarray, y_val: np.ndarray) -> "TemperatureScaler":
        if len(y_val) < 10:
            self.temperature = 1.0
            return self

        def _loss(t: float) -> float:
            return multiclass_log_loss(self._apply_temp(val_probs, t), y_val)

        res = minimize_scalar(_loss, bounds=(0.3, 4.0), method="bounded")
        self.temperature = float(res.x) if res.success else 1.0
        return self

    def transform(self, probs: np.ndarray) -> np.ndarray:
        return self._apply_temp(probs, self.temperature)


class MarketAnchoredModel:
    """Model C: L2-shrunk & bounded logit residual blending anchored to Power-devigged opening prior.

    Avoids global T > 1.3 flattening that inflates extreme longshot probabilities.
    """

    def __init__(
        self,
        alpha_a: float = 0.06,
        alpha_b: float = 0.08,
        max_logit_shift: float = 0.25,
        l2_reg: float = 0.05,
    ) -> None:
        self.alpha_a = float(alpha_a)
        self.alpha_b = float(alpha_b)
        self.max_logit_shift = float(max_logit_shift)
        self.l2_reg = float(l2_reg)

    @staticmethod
    def _blend_bounded(
        p_ref: np.ndarray,
        p_a: np.ndarray,
        p_b: np.ndarray,
        alpha_a: float,
        alpha_b: float,
        max_logit_shift: float,
    ) -> np.ndarray:
        log_ref = np.log(np.clip(p_ref, 1e-12, 1.0))
        log_a = np.log(np.clip(p_a, 1e-12, 1.0))
        log_b = np.log(np.clip(p_b, 1e-12, 1.0))

        delta = alpha_a * (log_a - log_ref) + alpha_b * (log_b - log_ref)
        delta_clipped = np.clip(delta, -max_logit_shift, max_logit_shift)
        logits = log_ref + delta_clipped
        logits -= np.max(logits, axis=1, keepdims=True)
        exp_l = np.exp(logits)
        probs = exp_l / exp_l.sum(axis=1, keepdims=True)
        probs = np.clip(probs, 1e-9, 1.0 - 1e-9)
        return probs / probs.sum(axis=1, keepdims=True)

    def fit(
        self,
        p_ref: np.ndarray,
        p_a: np.ndarray,
        p_b: np.ndarray,
        y_val: np.ndarray,
    ) -> "MarketAnchoredModel":
        if len(y_val) < 20:
            return self

        def _obj(params: np.ndarray) -> float:
            aa, ab = float(params[0]), float(params[1])
            if aa < 0.0 or ab < 0.0 or (aa + ab) > 0.50:
                return 10.0
            probs = self._blend_bounded(p_ref, p_a, p_b, aa, ab, self.max_logit_shift)
            return multiclass_log_loss(probs, y_val) + self.l2_reg * (aa * aa + ab * ab)

        res = minimize(
            _obj,
            x0=np.array([0.06, 0.08]),
            method="Nelder-Mead",
            options={"maxiter": 120},
        )
        if res.success:
            aa, ab = float(res.x[0]), float(res.x[1])
            if aa >= 0.0 and ab >= 0.0 and (aa + ab) <= 0.50:
                self.alpha_a, self.alpha_b = aa, ab
        return self

    def predict_proba(
        self, p_ref: np.ndarray, p_a: np.ndarray, p_b: np.ndarray
    ) -> np.ndarray:
        return self._blend_bounded(
            p_ref, p_a, p_b, self.alpha_a, self.alpha_b, self.max_logit_shift
        )


def multiclass_log_loss(probs: np.ndarray, y_true: np.ndarray) -> float:
    p = np.clip(probs, 1e-12, 1.0)
    idx = np.arange(len(y_true))
    return float(-np.mean(np.log(p[idx, y_true])))


def multiclass_brier_score(probs: np.ndarray, y_true: np.ndarray) -> float:
    one_hot = np.zeros_like(probs, dtype=float)
    one_hot[np.arange(len(y_true)), y_true] = 1.0
    return float(np.mean(np.sum((probs - one_hot) ** 2, axis=1)))


def evaluate_predictions(
    probs: np.ndarray,
    y_true: np.ndarray,
    eval_odds: np.ndarray,
    ev_threshold: float = 0.025,
) -> dict[str, Any]:
    """Compute Log Loss, Brier Score, and same-timestamp max-1-bet-per-match ROI."""
    if len(y_true) == 0:
        return {"log_loss": None, "brier_score": None, "sim_bets": 0, "sim_roi_pct": 0.0}
    ll = multiclass_log_loss(probs, y_true)
    bs = multiclass_brier_score(probs, y_true)

    bets = 0
    pnl = 0.0
    for i in range(len(y_true)):
        best_ev = -1.0
        best_sel = -1
        for k in range(3):
            odds = float(eval_odds[i, k])
            if odds <= 1.0:
                continue
            ev = calc_ev(float(probs[i, k]), odds)
            if ev >= ev_threshold and ev > best_ev:
                best_ev = ev
                best_sel = k
        if best_sel >= 0:
            bets += 1
            pnl += (float(eval_odds[i, best_sel]) - 1.0) if int(y_true[i]) == best_sel else -1.0

    roi = (pnl / bets * 100.0) if bets > 0 else 0.0
    return {
        "log_loss": round(ll, 4),
        "brier_score": round(bs, 4),
        "sim_bets": bets,
        "sim_roi_pct": round(roi, 2),
    }


def evaluate_same_timestamp_ev(
    probs: np.ndarray,
    y_true: np.ndarray,
    open_odds: np.ndarray,
    open_devig_probs: np.ndarray,
    close_probs: np.ndarray,
    thresholds: tuple[float, ...] = (0.0, 0.03, 0.05, 0.08),
    max_odds_filter: float = 5.0,
    min_delta_p_filter: float = 0.015,
    max_ev_cap_filter: float = 0.15,
) -> dict[str, dict[str, Any]]:
    """Evaluate opening-anchored model strictly against same-timestamp opening odds.

    Compares unfiltered bets vs noise-filtered bets (odds <= 5.0, delta_p >= 1.5%, EV <= 15%).
    Closing probs are used ONLY for CLV diagnostics, never for EV triggering or PnL.
    """
    out: dict[str, dict[str, Any]] = {}
    for th in thresholds:
        key = f"ev_{int(round(th * 100))}"
        un_bets = un_pnl = 0.0
        fl_bets = fl_pnl = 0.0
        un_clvs: list[float] = []
        fl_clvs: list[float] = []
        anomaly_skipped = 0

        for i in range(len(y_true)):
            # Pick highest-EV direction against opening odds (max 1 bet/match)
            best_ev = -1.0
            best_sel = -1
            for k in range(3):
                odds = float(open_odds[i, k])
                if odds <= 1.0:
                    continue
                ev = calc_ev(float(probs[i, k]), odds)
                if ev >= th and ev > best_ev:
                    best_ev = ev
                    best_sel = k

            if best_sel < 0:
                continue

            odds_taken = float(open_odds[i, best_sel])
            won = int(y_true[i]) == best_sel
            pnl_i = (odds_taken - 1.0) if won else -1.0
            close_fair_odds = 1.0 / max(float(close_probs[i, best_sel]), 1e-6)
            clv_i = calc_clv(odds_taken, close_fair_odds) * 100.0

            un_bets += 1
            un_pnl += pnl_i
            un_clvs.append(clv_i)

            delta_p = float(probs[i, best_sel]) - float(open_devig_probs[i, best_sel])
            if best_ev > max_ev_cap_filter:
                anomaly_skipped += 1
                continue
            if odds_taken <= max_odds_filter and delta_p >= min_delta_p_filter:
                fl_bets += 1
                fl_pnl += pnl_i
                fl_clvs.append(clv_i)

        un_n = int(un_bets)
        fl_n = int(fl_bets)
        un_roi = round((un_pnl / un_n * 100.0), 2) if un_n > 0 else 0.0
        fl_roi = round((fl_pnl / fl_n * 100.0), 2) if fl_n > 0 else 0.0
        un_clv = round(float(np.mean(un_clvs)), 2) if un_clvs else 0.0
        fl_clv = round(float(np.mean(fl_clvs)), 2) if fl_clvs else 0.0

        out[key] = {
            "threshold_pct": int(round(th * 100)),
            "unfiltered": {"bets": un_n, "roi_pct": un_roi, "avg_clv_pct": un_clv},
            "filtered": {
                "bets": fl_n,
                "roi_pct": fl_roi,
                "avg_clv_pct": fl_clv,
                "anomaly_skipped": anomaly_skipped,
            },
            # Backward-compatible keys for frontend Mode 3 table
            "vs_ref_bets": un_n,
            "vs_ref_roi_pct": un_roi,
            "vs_close_bets": fl_n,
            "vs_close_roi_pct": fl_roi,
        }
    return out


def generate_walk_forward_splits(
    dates: pd.Series,
    min_train_matches: int = 380,
    step_size: int = 190,
) -> list[tuple[np.ndarray, np.ndarray]]:
    """Generate expanding-window date-grouped splits with strict max(train_date) < min(test_date)."""
    unique_dates = sorted(dates.unique())
    splits: list[tuple[np.ndarray, np.ndarray]] = []
    date_arr = dates.to_numpy()

    train_end_pos = 0
    cum_count = 0
    for i, d in enumerate(unique_dates):
        cum_count += int(np.sum(date_arr == d))
        if cum_count >= min_train_matches:
            train_end_pos = i + 1
            break

    if train_end_pos == 0 or train_end_pos >= len(unique_dates):
        return splits

    cursor = train_end_pos
    while cursor < len(unique_dates):
        train_dates = set(unique_dates[:cursor])
        test_dates_list: list[str] = []
        test_count = 0
        while cursor < len(unique_dates) and test_count < step_size:
            d = unique_dates[cursor]
            test_dates_list.append(d)
            test_count += int(np.sum(date_arr == d))
            cursor += 1
        test_dates = set(test_dates_list)

        train_idx = np.where(np.isin(date_arr, list(train_dates)))[0]
        test_idx = np.where(np.isin(date_arr, list(test_dates)))[0]
        if len(train_idx) > 0 and len(test_idx) > 0:
            splits.append((train_idx, test_idx))

    return splits


def _exp_decay_weights(n: int, halflife: float | None) -> np.ndarray | None:
    if halflife is None or halflife <= 0 or n <= 1:
        return None
    ages = np.arange(n - 1, -1, -1, dtype=float)
    return np.power(0.5, ages / halflife)


def _evaluate_subset(
    mask: np.ndarray,
    p_a: np.ndarray,
    p_b: np.ndarray,
    p_ens: np.ndarray,
    p_cal: np.ndarray,
    p_c: np.ndarray,
    p_mkt: np.ndarray,
    y_all: np.ndarray,
    open_all: np.ndarray,
    open_p_all: np.ndarray,
) -> dict[str, Any]:
    if not np.any(mask):
        return {"matches": 0, "metrics": {}, "stratified_ev": {}}

    y_sub = y_all[mask]
    open_sub = open_all[mask]
    open_p_sub = open_p_all[mask]
    close_p_sub = p_mkt[mask]

    mkt_accuracy = evaluate_predictions(close_p_sub, y_sub, open_sub)
    mkt_same_ts = evaluate_predictions(open_p_sub, y_sub, open_sub)
    metrics = {
        "model_a_dc": evaluate_predictions(p_a[mask], y_sub, open_sub),
        "model_b_tree": evaluate_predictions(p_b[mask], y_sub, open_sub),
        "ensemble_raw": evaluate_predictions(p_ens[mask], y_sub, open_sub),
        "ensemble_calibrated": evaluate_predictions(p_cal[mask], y_sub, open_sub),
        "model_c_market_anchored": evaluate_predictions(p_c[mask], y_sub, open_sub),
        # Closing probs benchmark accuracy only; betting sim strictly uses same-timestamp open probs
        "market_baseline": {
            "log_loss": mkt_accuracy["log_loss"],
            "brier_score": mkt_accuracy["brier_score"],
            "sim_bets": mkt_same_ts["sim_bets"],
            "sim_roi_pct": mkt_same_ts["sim_roi_pct"],
        },
    }
    strat = evaluate_same_timestamp_ev(
        p_c[mask], y_sub, open_sub, open_p_sub, close_p_sub
    )
    return {
        "matches": int(np.sum(mask)),
        "metrics": metrics,
        "stratified_ev": strat,
    }


def run_walk_forward_backtest(
    df: pd.DataFrame,
    min_train_matches: int = 380,
    step_size: int = 190,
    dc_weight: float = 0.35,
    lgbm_params: dict[str, Any] | None = None,
    exp_decay_halflife: float | None = None,
    eval_start_date: str | None = None,
    l2_reg: float = 0.05,
    max_logit_shift: float = 0.25,
) -> dict[str, Any]:
    """Execute strict Walk-Forward OOS backtest with same-timestamp EV and subset isolation."""
    X, y, meta = build_pre_match_features(df)
    splits = generate_walk_forward_splits(
        meta["date"], min_train_matches=min_train_matches, step_size=step_size
    )
    if not splits:
        raise ValueError("Insufficient historical matches to generate Walk-Forward splits.")

    oos_a, oos_b, oos_ens, oos_cal, oos_c, oos_mkt = [], [], [], [], [], []
    oos_y, oos_open_odds, oos_open_p, oos_seasons, oos_dates = [], [], [], [], []
    temps: list[float] = []
    alphas_a, alphas_b = [], []
    tree_backend = "unknown"

    for train_idx, test_idx in splits:
        assert meta.loc[train_idx, "date"].max() < meta.loc[test_idx, "date"].min()
        if eval_start_date is not None:
            test_mask = meta.loc[test_idx, "date"].to_numpy() >= eval_start_date
            if not np.any(test_mask):
                continue
            eval_test_idx = test_idx[test_mask]
        else:
            eval_test_idx = test_idx

        val_cut = max(20, int(len(train_idx) * 0.8))
        sub_tr = train_idx[:val_cut]
        sub_va = train_idx[val_cut:]

        if len(sub_va) >= 20:
            w_sub = _exp_decay_weights(len(sub_tr), exp_decay_halflife)
            dc_sub = DixonColesBaseline().fit(meta.iloc[sub_tr])
            tr_sub = TreeProbModel(lgbm_params).fit(X.iloc[sub_tr], y[sub_tr], sample_weight=w_sub)
            p_va_a = dc_sub.predict_proba(X.iloc[sub_va])
            p_va_b = tr_sub.predict_proba(X.iloc[sub_va])
            p_va_ens = dc_weight * p_va_a + (1.0 - dc_weight) * p_va_b
            scaler = TemperatureScaler().fit(p_va_ens, y[sub_va])
            p_va_ref = X.iloc[sub_va][["mkt_open_pH", "mkt_open_pD", "mkt_open_pA"]].to_numpy(dtype=float)
            mc_model = MarketAnchoredModel(
                max_logit_shift=max_logit_shift, l2_reg=l2_reg
            ).fit(p_va_ref, p_va_a, p_va_b, y[sub_va])
        else:
            scaler = TemperatureScaler(1.0)
            mc_model = MarketAnchoredModel(
                max_logit_shift=max_logit_shift, l2_reg=l2_reg
            )

        temps.append(round(scaler.temperature, 4))
        alphas_a.append(round(mc_model.alpha_a, 4))
        alphas_b.append(round(mc_model.alpha_b, 4))

        w_full = _exp_decay_weights(len(train_idx), exp_decay_halflife)
        dc_model = DixonColesBaseline().fit(meta.iloc[train_idx])
        tree_model = TreeProbModel(lgbm_params).fit(X.iloc[train_idx], y[train_idx], sample_weight=w_full)
        tree_backend = tree_model.backend

        p_a = dc_model.predict_proba(X.iloc[eval_test_idx])
        p_b = tree_model.predict_proba(X.iloc[eval_test_idx])
        p_ens = dc_weight * p_a + (1.0 - dc_weight) * p_b
        p_cal = scaler.transform(p_ens)
        p_ref_test = X.iloc[eval_test_idx][["mkt_open_pH", "mkt_open_pD", "mkt_open_pA"]].to_numpy(dtype=float)
        p_c = mc_model.predict_proba(p_ref_test, p_a, p_b)
        p_mkt = meta.iloc[eval_test_idx][["close_pH", "close_pD", "close_pA"]].to_numpy(dtype=float)

        oos_a.append(p_a)
        oos_b.append(p_b)
        oos_ens.append(p_ens)
        oos_cal.append(p_cal)
        oos_c.append(p_c)
        oos_mkt.append(p_mkt)
        oos_y.append(y[eval_test_idx])
        oos_open_odds.append(meta.iloc[eval_test_idx][["open_h", "open_d", "open_a"]].to_numpy(dtype=float))
        oos_open_p.append(p_ref_test)
        oos_seasons.append(meta.iloc[eval_test_idx]["season"].astype(str).to_numpy())
        oos_dates.append(meta.iloc[eval_test_idx]["date"].astype(str).to_numpy())

    if not oos_y:
        raise ValueError("No OOS matches matched eval_start_date.")

    p_a_all = np.concatenate(oos_a)
    p_b_all = np.concatenate(oos_b)
    p_ens_all = np.concatenate(oos_ens)
    p_cal_all = np.concatenate(oos_cal)
    p_c_all = np.concatenate(oos_c)
    p_mkt_all = np.concatenate(oos_mkt)
    y_all = np.concatenate(oos_y)
    open_all = np.concatenate(oos_open_odds)
    open_p_all = np.concatenate(oos_open_p)
    seasons_all = np.concatenate(oos_seasons)
    dates_all = np.concatenate(oos_dates)

    pin_mask = seasons_all != "2627"
    avg_mask = seasons_all == "2627"
    all_mask = np.ones(len(y_all), dtype=bool)

    overall_res = _evaluate_subset(
        all_mask, p_a_all, p_b_all, p_ens_all, p_cal_all, p_c_all, p_mkt_all, y_all, open_all, open_p_all
    )
    pin_res = _evaluate_subset(
        pin_mask, p_a_all, p_b_all, p_ens_all, p_cal_all, p_c_all, p_mkt_all, y_all, open_all, open_p_all
    )
    avg_res = _evaluate_subset(
        avg_mask, p_a_all, p_b_all, p_ens_all, p_cal_all, p_c_all, p_mkt_all, y_all, open_all, open_p_all
    )

    primary = pin_res if pin_res["matches"] > 0 else overall_res
    mc_m = primary["metrics"]["model_c_market_anchored"]
    mkt_m = primary["metrics"]["market_baseline"]
    beating = (
        mc_m["log_loss"] is not None
        and mkt_m["log_loss"] is not None
        and mc_m["log_loss"] < mkt_m["log_loss"]
        and mc_m["brier_score"] < mkt_m["brier_score"]
    )

    return {
        "tree_backend": tree_backend,
        "dc_weight": dc_weight,
        "avg_temperature": round(float(np.mean(temps)), 4),
        "avg_alpha_dc": round(float(np.mean(alphas_a)), 4),
        "avg_alpha_tree": round(float(np.mean(alphas_b)), 4),
        "folds_count": len(oos_y),
        "oos_matches": int(len(y_all)),
        "oos_start_date": str(dates_all[0]),
        "oos_end_date": str(dates_all[-1]),
        "benchmark_status": "BEATING_MARKET" if beating else "BELOW_MARKET_CALIBRATING",
        "metrics": primary["metrics"],
        "stratified_ev": primary["stratified_ev"],
        "subsets": {
            "pinnacle_subset": pin_res,
            "avg_fallback_subset": avg_res,
            "overall": overall_res,
        },
    }


def ah_fair_prob_from_matrix(matrix: np.ndarray, ah_line: float) -> float:
    """Compute exact conditional zero-EV Home AH win probability from score matrix."""
    rows, cols = matrix.shape
    w = 0.0
    l = 0.0
    for i in range(rows):
        for j in range(cols):
            p = float(matrix[i, j])
            if p <= 0:
                continue
            out, _ = settle_asian_handicap(i, j, float(ah_line), "H", 2.0, stake=1.0)
            if out == "WIN":
                w += p
            elif out == "HALF_WIN":
                w += 0.5 * p
            elif out == "HALF_LOSS":
                l += 0.5 * p
            elif out == "LOSS":
                l += p
    return float(np.clip(w / max(w + l, 1e-9), 1e-5, 1.0 - 1e-5))


def _safe_two_way_devig(o1: float, o2: float) -> tuple[float, float] | None:
    try:
        if o1 > 1.01 and o2 > 1.01:
            p = devig_power([float(o1), float(o2)])
            return float(p[0]), float(p[1])
    except ValueError:
        pass
    return None


def _binary_metrics(p_pos: np.ndarray, y: np.ndarray) -> dict[str, Any]:
    if len(y) == 0:
        return {"log_loss": None, "brier_score": None, "matches": 0}
    p = np.clip(p_pos, 1e-6, 1.0 - 1e-6)
    ll = float(-np.mean(y * np.log(p) + (1.0 - y) * np.log(1.0 - p)))
    bs = float(np.mean((p - y) ** 2))
    return {"log_loss": round(ll, 4), "brier_score": round(bs, 4), "matches": int(len(y))}


class BinaryMarketAnchoredModel:
    """L2-shrunk 2-way Market-Anchored logit residual blend on top of opening devigged prior."""

    def __init__(self, l2_reg: float = 0.05, max_logit_shift: float = 0.25) -> None:
        self.alpha = 0.0
        self.l2_reg = l2_reg
        self.max_logit_shift = max_logit_shift

    @staticmethod
    def _logit(p: np.ndarray) -> np.ndarray:
        c = np.clip(p, 1e-5, 1.0 - 1e-5)
        return np.log(c / (1.0 - c))

    @staticmethod
    def _sigmoid(z: np.ndarray) -> np.ndarray:
        zc = np.clip(z, -20.0, 20.0)
        return 1.0 / (1.0 + np.exp(-zc))

    def _blend(self, p_open: np.ndarray, p_dc: np.ndarray, alpha: float) -> np.ndarray:
        l_ref = self._logit(p_open)
        delta = self._logit(p_dc) - l_ref
        shift = np.clip(alpha * delta, -self.max_logit_shift, self.max_logit_shift)
        return np.clip(self._sigmoid(l_ref + shift), 1e-6, 1.0 - 1e-6)

    def fit(self, p_open: np.ndarray, p_dc: np.ndarray, y: np.ndarray) -> "BinaryMarketAnchoredModel":
        if len(y) < 20:
            self.alpha = 0.0
            return self

        def _obj(a: float) -> float:
            p = self._blend(p_open, p_dc, a)
            ce = float(-np.mean(y * np.log(p) + (1.0 - y) * np.log(1.0 - p)))
            return ce + self.l2_reg * (a ** 2)

        res = minimize_scalar(_obj, bounds=(0.0, 1.0), method="bounded")
        self.alpha = float(res.x) if res.success else 0.0
        return self

    def predict(self, p_open: np.ndarray, p_dc: np.ndarray) -> np.ndarray:
        return self._blend(p_open, p_dc, self.alpha)


def _eval_binary_ev_tiers(
    records: list[dict[str, Any]],
    *,
    is_ah: bool,
    thresholds: tuple[float, ...] = (0.0, 0.02, 0.03, 0.05),
    min_delta_p_filter: float = 0.015,
    max_ev_cap_filter: float = 0.15,
) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for th in thresholds:
        uf_pnls, uf_wins, uf_pushes, uf_clvs = [], [], 0, []
        fl_pnls, fl_wins, fl_pushes, fl_clvs = [], [], 0, []
        anom_skipped = 0

        for r in records:
            ev = r["best_ev"]
            if ev < th:
                continue
            uf_pnls.append(r["pnl"])
            uf_wins.append(r["won"])
            uf_pushes += r.get("push", 0)
            if r.get("clv_pct") is not None:
                uf_clvs.append(r["clv_pct"])

            if ev > max_ev_cap_filter:
                anom_skipped += 1
                continue
            if r["delta_p"] < min_delta_p_filter:
                continue
            fl_pnls.append(r["pnl"])
            fl_wins.append(r["won"])
            fl_pushes += r.get("push", 0)
            if r.get("clv_pct") is not None:
                fl_clvs.append(r["clv_pct"])

        def _pack(pnls: list[float], wins: list[int], pushes: int, clvs: list[float]) -> dict[str, Any]:
            n = len(pnls)
            d: dict[str, Any] = {
                "bets": n,
                "roi_pct": round(sum(pnls) / n * 100.0, 2) if n else 0.0,
                "avg_clv_pct": round(sum(clvs) / len(clvs), 2) if clvs else None,
            }
            if is_ah:
                d["win_or_half_rate_pct"] = round(sum(wins) / n * 100.0, 2) if n else 0.0
                d["pushes"] = pushes
            else:
                d["win_rate_pct"] = round(sum(wins) / n * 100.0, 2) if n else 0.0
            return d

        fl_dict = _pack(fl_pnls, fl_wins, fl_pushes, fl_clvs)
        fl_dict["anomaly_skipped"] = anom_skipped
        key = f"ev_{int(round(th * 100))}"
        out[key] = {
            "threshold_pct": int(round(th * 100)),
            "unfiltered": _pack(uf_pnls, uf_wins, uf_pushes, uf_clvs),
            "filtered": fl_dict,
        }
    return out


def run_walk_forward_ah_ou_backtest(
    df: pd.DataFrame,
    min_train_matches: int = 380,
    step_size: int = 190,
) -> dict[str, Any]:
    """Run strict Walk-Forward OOS backtest for EPL O/U 2.5 and Asian Handicap (AH)."""
    ordered = df.sort_values(["date", "home_team", "away_team"]).reset_index(drop=True)
    X, _, meta = build_pre_match_features(ordered)
    splits = generate_walk_forward_splits(
        meta["date"], min_train_matches=min_train_matches, step_size=step_size
    )
    if not splits:
        raise ValueError("Insufficient matches for Walk-Forward AH/O/U backtest.")

    ou_records: list[dict[str, Any]] = []
    ah_records: list[dict[str, Any]] = []

    for train_idx, test_idx in splits:
        assert meta.loc[train_idx, "date"].max() < meta.loc[test_idx, "date"].min()
        val_cut = max(20, int(len(train_idx) * 0.8))
        sub_tr = train_idx[:val_cut]
        sub_va = train_idx[val_cut:]

        dc_sub = DixonColesBaseline().fit(meta.iloc[sub_tr])
        mats_va = dc_sub.predict_matrices(X.iloc[sub_va])

        # Fit O/U 2.5 & AH residuals strictly on sub_va (training fold only)
        va_ou_open, va_ou_dc, va_ou_y = [], [], []
        va_ah_open, va_ah_dc, va_ah_y = [], [], []
        for pos, row_i in enumerate(sub_va):
            r = ordered.iloc[row_i]
            mat = mats_va[pos]
            p_dc_o25 = float(np.clip(matrix_to_markets(mat)["prob_over25"], 1e-5, 1.0 - 1e-5))
            if {"open_o25", "open_u25"} <= set(ordered.columns):
                dev_ou = _safe_two_way_devig(r.get("open_o25"), r.get("open_u25"))
                if dev_ou:
                    va_ou_open.append(dev_ou[0])
                    va_ou_dc.append(p_dc_o25)
                    va_ou_y.append(1.0 if int(r["fthg"]) + int(r["ftag"]) >= 3 else 0.0)
            if {"ah_line", "open_ahh", "open_aha"} <= set(ordered.columns) and pd.notna(r.get("ah_line")):
                dev_ah = _safe_two_way_devig(r.get("open_ahh"), r.get("open_aha"))
                if dev_ah:
                    ah_ln = float(r["ah_line"])
                    p_dc_ah = ah_fair_prob_from_matrix(mat, ah_ln)
                    _, pnl2 = settle_asian_handicap(int(r["fthg"]), int(r["ftag"]), ah_ln, "H", 2.0, 1.0)
                    va_ah_open.append(dev_ah[0])
                    va_ah_dc.append(p_dc_ah)
                    va_ah_y.append((pnl2 + 1.0) / 2.0)

        mc_ou = BinaryMarketAnchoredModel().fit(
            np.array(va_ou_open), np.array(va_ou_dc), np.array(va_ou_y)
        )
        mc_ah = BinaryMarketAnchoredModel().fit(
            np.array(va_ah_open), np.array(va_ah_dc), np.array(va_ah_y)
        )

        dc_full = DixonColesBaseline().fit(meta.iloc[train_idx])
        mats_te = dc_full.predict_matrices(X.iloc[test_idx])

        for pos, row_i in enumerate(test_idx):
            r = ordered.iloc[row_i]
            mat = mats_te[pos]
            season = str(r["season"])
            hg, ag = int(r["fthg"]), int(r["ftag"])

            # O/U 2.5 OOS
            if {"open_o25", "open_u25"} <= set(ordered.columns):
                oo, ou = r.get("open_o25"), r.get("open_u25")
                dev_ou = _safe_two_way_devig(oo, ou)
                if dev_ou:
                    p_dc_o = float(np.clip(matrix_to_markets(mat)["prob_over25"], 1e-5, 1.0 - 1e-5))
                    p_c_o = float(mc_ou.predict(np.array([dev_ou[0]]), np.array([p_dc_o]))[0])
                    dev_close = _safe_two_way_devig(r.get("close_o25"), r.get("close_u25"))
                    p_mkt_o = dev_close[0] if dev_close else dev_ou[0]
                    y_o = 1 if (hg + ag) >= 3 else 0

                    ev_o = calc_ev(p_c_o, float(oo))
                    ev_u = calc_ev(1.0 - p_c_o, float(ou))
                    idx = 0 if ev_o >= ev_u else 1
                    best_ev = max(ev_o, ev_u)
                    bet_odds = float(oo) if idx == 0 else float(ou)
                    p_model_side = p_c_o if idx == 0 else (1.0 - p_c_o)
                    p_open_side = dev_ou[idx]
                    clv_pct = (
                        calc_clv(bet_odds, 1.0 / max(dev_close[idx], 1e-9)) * 100.0
                        if dev_close
                        else None
                    )
                    ou_records.append(
                        {
                            "season": season,
                            "date": str(r["date"])[:10],
                            "p_dc": p_dc_o,
                            "p_c": p_c_o,
                            "p_mkt": p_mkt_o,
                            "y": float(y_o),
                            "best_ev": best_ev,
                            "delta_p": p_model_side - p_open_side,
                            "won": int(idx == (0 if y_o == 1 else 1)),
                            "pnl": (bet_odds - 1.0) if idx == (0 if y_o == 1 else 1) else -1.0,
                            "clv_pct": clv_pct,
                        }
                    )

            # AH OOS
            if {"ah_line", "open_ahh", "open_aha"} <= set(ordered.columns) and pd.notna(r.get("ah_line")):
                ah_ln = float(r["ah_line"])
                oh, oa = r.get("open_ahh"), r.get("open_aha")
                dev_ah = _safe_two_way_devig(oh, oa)
                if dev_ah:
                    p_dc_h = ah_fair_prob_from_matrix(mat, ah_ln)
                    p_c_h = float(mc_ah.predict(np.array([dev_ah[0]]), np.array([p_dc_h]))[0])
                    close_ln = r.get("close_ah_line")
                    dev_close_ah = (
                        _safe_two_way_devig(r.get("close_ahh"), r.get("close_aha"))
                        if close_ln is not None and pd.notna(close_ln) and abs(float(close_ln) - ah_ln) < 1e-6
                        else None
                    )
                    p_mkt_h = dev_close_ah[0] if dev_close_ah else dev_ah[0]
                    out_h, pnl2_h = settle_asian_handicap(hg, ag, ah_ln, "H", 2.0, 1.0)
                    y_soft = (pnl2_h + 1.0) / 2.0

                    ev_h = calc_ev(p_c_h, float(oh))
                    ev_a = calc_ev(1.0 - p_c_h, float(oa))
                    idx = 0 if ev_h >= ev_a else 1
                    sel = "H" if idx == 0 else "A"
                    best_ev = max(ev_h, ev_a)
                    bet_odds = float(oh) if idx == 0 else float(oa)
                    out_bet, pnl_bet = settle_asian_handicap(hg, ag, ah_ln, sel, bet_odds, 1.0)
                    p_model_side = p_c_h if idx == 0 else (1.0 - p_c_h)
                    p_open_side = dev_ah[idx]
                    clv_pct = (
                        calc_clv(bet_odds, 1.0 / max(dev_close_ah[idx], 1e-9)) * 100.0
                        if dev_close_ah
                        else None
                    )
                    ah_records.append(
                        {
                            "season": season,
                            "date": str(r["date"])[:10],
                            "p_dc": p_dc_h,
                            "p_c": p_c_h,
                            "p_mkt": p_mkt_h,
                            "y": float(y_soft),
                            "is_push_match": out_h == "PUSH",
                            "best_ev": best_ev,
                            "delta_p": p_model_side - p_open_side,
                            "won": int(out_bet in {"WIN", "HALF_WIN"}),
                            "push": int(out_bet == "PUSH"),
                            "pnl": pnl_bet,
                            "clv_pct": clv_pct,
                        }
                    )

    def _summarize_market(recs: list[dict[str, Any]], is_ah: bool) -> dict[str, Any]:
        c_key = "model_c_ah" if is_ah else "model_c_ou"

        def _pack_sub(sub_recs: list[dict[str, Any]]) -> dict[str, Any]:
            if not sub_recs:
                return {"matches": 0, "metrics": {}, "stratified_ev": {}}
            p_dc = np.array([x["p_dc"] for x in sub_recs], dtype=float)
            p_c = np.array([x["p_c"] for x in sub_recs], dtype=float)
            p_m = np.array([x["p_mkt"] for x in sub_recs], dtype=float)
            y_v = np.array([x["y"] for x in sub_recs], dtype=float)
            return {
                "matches": len(sub_recs),
                "metrics": {
                    "model_a_dc": _binary_metrics(p_dc, y_v),
                    c_key: _binary_metrics(p_c, y_v),
                    "market_baseline": _binary_metrics(p_m, y_v),
                },
                "stratified_ev": _eval_binary_ev_tiers(sub_recs, is_ah=is_ah),
            }

        pin = [x for x in recs if x["season"] != "2627"]
        avg = [x for x in recs if x["season"] == "2627"]
        return {
            "subsets": {
                "pinnacle_subset": _pack_sub(pin),
                "avg_fallback_subset": _pack_sub(avg),
                "overall": _pack_sub(recs),
            }
        }

    all_dates = sorted({x["date"] for x in (ou_records or ah_records)})
    return {
        "oos_matches": max(len(ou_records), len(ah_records)),
        "oos_start_date": all_dates[0] if all_dates else None,
        "oos_end_date": all_dates[-1] if all_dates else None,
        "folds_count": len(splits),
        "ou25": _summarize_market(ou_records, is_ah=False),
        "ah": _summarize_market(ah_records, is_ah=True),
    }
