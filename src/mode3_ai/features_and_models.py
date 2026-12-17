"""No-leakage rolling features (with shots/corners), Model C Market-Anchored, and stratified EV."""

from __future__ import annotations

from collections import defaultdict, deque
from datetime import datetime
from typing import Any

import numpy as np
import pandas as pd
from scipy.optimize import minimize, minimize_scalar

from src.common.devig import calc_ev, devig_power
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
    "h_shots_5",
    "a_shots_5",
    "h_sot_5",
    "a_sot_5",
    "h_corners_5",
    "a_corners_5",
    "shot_diff_5",
    "sot_diff_5",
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
    """Build strictly pre-match rolling features with zero future data leakage.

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
                "h_shots_5": h_shots_5,
                "a_shots_5": a_shots_5,
                "h_sot_5": h_sot_5,
                "a_sot_5": a_sot_5,
                "h_corners_5": h_corners_5,
                "a_corners_5": a_corners_5,
                "shot_diff_5": h_shots_5 - a_shots_5,
                "sot_diff_5": h_sot_5 - a_sot_5,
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

        # Post-match rolling state update strictly AFTER extracting pre-match features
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

    def predict_proba(self, X: pd.DataFrame) -> np.ndarray:
        probs = np.zeros((len(X), 3), dtype=float)
        base = self.league_avg_goals
        for idx, row in enumerate(X.itertuples(index=False)):
            lam_h = max(0.35, min(3.8, self.home_boost * (row.h_ema_att * row.a_ema_def) / base))
            lam_a = max(0.30, min(3.5, (row.a_ema_att * row.h_ema_def) / base))
            mat = dixon_coles_matrix(lam_h, lam_a)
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
    """Scalar Temperature Scaling calibration for multiclass probability vectors."""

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
    """Model C: Market-Anchored Logit Residual Blending (pre-match ref prior + DC + Tree)."""

    def __init__(
        self, alpha_a: float = 0.10, alpha_b: float = 0.15, temperature: float = 1.0
    ) -> None:
        self.alpha_a = float(alpha_a)
        self.alpha_b = float(alpha_b)
        self.temperature = float(temperature)

    @staticmethod
    def _blend_logits(
        p_ref: np.ndarray,
        p_a: np.ndarray,
        p_b: np.ndarray,
        alpha_a: float,
        alpha_b: float,
        temp: float,
    ) -> np.ndarray:
        w_ref = max(0.0, 1.0 - alpha_a - alpha_b)
        logits = (
            w_ref * np.log(np.clip(p_ref, 1e-12, 1.0))
            + alpha_a * np.log(np.clip(p_a, 1e-12, 1.0))
            + alpha_b * np.log(np.clip(p_b, 1e-12, 1.0))
        ) / max(temp, 1e-3)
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
            aa, ab, temp = float(params[0]), float(params[1]), float(params[2])
            if aa < 0.0 or ab < 0.0 or (aa + ab) > 0.60 or temp < 0.5 or temp > 3.0:
                return 10.0
            probs = self._blend_logits(p_ref, p_a, p_b, aa, ab, temp)
            return multiclass_log_loss(probs, y_val)

        res = minimize(
            _obj,
            x0=np.array([0.10, 0.15, 1.0]),
            method="Nelder-Mead",
            options={"maxiter": 120},
        )
        if res.success:
            aa, ab, temp = float(res.x[0]), float(res.x[1]), float(res.x[2])
            if aa >= 0.0 and ab >= 0.0 and (aa + ab) <= 0.60 and 0.5 <= temp <= 3.0:
                self.alpha_a, self.alpha_b, self.temperature = aa, ab, temp
        return self

    def predict_proba(
        self, p_ref: np.ndarray, p_a: np.ndarray, p_b: np.ndarray
    ) -> np.ndarray:
        return self._blend_logits(
            p_ref, p_a, p_b, self.alpha_a, self.alpha_b, self.temperature
        )


def multiclass_log_loss(probs: np.ndarray, y_true: np.ndarray) -> float:
    p = np.clip(probs, 1e-12, 1.0)
    idx = np.arange(len(y_true))
    return float(-np.mean(np.log(p[idx, y_true])))


def multiclass_brier_score(probs: np.ndarray, y_true: np.ndarray) -> float:
    one_hot = np.zeros_like(probs, dtype=float)
    one_hot[np.arange(len(y_true)), y_true] = 1.0
    return float(np.mean(np.sum((probs - one_hot) ** 2, axis=1)))


def _simulate_ev_tier(
    probs: np.ndarray, y_true: np.ndarray, odds_mat: np.ndarray, threshold: float
) -> tuple[int, float]:
    """Max 1 bet per match (highest EV outcome >= threshold)."""
    bets = 0
    pnl = 0.0
    for i in range(len(y_true)):
        best_ev = -1.0
        best_sel = -1
        for k in range(3):
            odds = float(odds_mat[i, k])
            if odds <= 1.0:
                continue
            ev = calc_ev(float(probs[i, k]), odds)
            if ev >= threshold and ev > best_ev:
                best_ev = ev
                best_sel = k
        if best_sel >= 0:
            bets += 1
            pnl += (float(odds_mat[i, best_sel]) - 1.0) if int(y_true[i]) == best_sel else -1.0
    roi = (pnl / bets * 100.0) if bets > 0 else 0.0
    return bets, round(roi, 2)


def evaluate_predictions(
    probs: np.ndarray,
    y_true: np.ndarray,
    close_odds: np.ndarray,
    ev_threshold: float = 0.025,
) -> dict[str, Any]:
    """Compute Log Loss, Brier Score, and max-1-bet-per-match ROI."""
    ll = multiclass_log_loss(probs, y_true)
    bs = multiclass_brier_score(probs, y_true)
    bets, roi = _simulate_ev_tier(probs, y_true, close_odds, ev_threshold)
    return {
        "log_loss": round(ll, 4),
        "brier_score": round(bs, 4),
        "sim_bets": bets,
        "sim_roi_pct": roi,
    }


def evaluate_stratified_ev(
    probs: np.ndarray,
    y_true: np.ndarray,
    ref_odds: np.ndarray,
    close_odds: np.ndarray,
    thresholds: tuple[float, ...] = (0.0, 0.03, 0.05, 0.08),
) -> dict[str, dict[str, Any]]:
    """Stratified EV report (0%/3%/5%/8%) comparing ref/avg odds vs Pinnacle closing."""
    out: dict[str, dict[str, Any]] = {}
    for th in thresholds:
        key = f"ev_{int(round(th * 100))}"
        ref_bets, ref_roi = _simulate_ev_tier(probs, y_true, ref_odds, th)
        cls_bets, cls_roi = _simulate_ev_tier(probs, y_true, close_odds, th)
        out[key] = {
            "threshold_pct": int(round(th * 100)),
            "vs_ref_bets": ref_bets,
            "vs_ref_roi_pct": ref_roi,
            "vs_close_bets": cls_bets,
            "vs_close_roi_pct": cls_roi,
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


def run_walk_forward_backtest(
    df: pd.DataFrame,
    min_train_matches: int = 380,
    step_size: int = 190,
    dc_weight: float = 0.35,
    lgbm_params: dict[str, Any] | None = None,
    exp_decay_halflife: float | None = None,
) -> dict[str, Any]:
    """Execute strict Walk-Forward OOS backtest including Market-Anchored Model C."""
    X, y, meta = build_pre_match_features(df)
    splits = generate_walk_forward_splits(
        meta["date"], min_train_matches=min_train_matches, step_size=step_size
    )
    if not splits:
        raise ValueError("Insufficient historical matches to generate Walk-Forward splits.")

    oos_a, oos_b, oos_ens, oos_cal, oos_c, oos_mkt = [], [], [], [], [], []
    oos_y, oos_close_odds, oos_ref_odds = [], [], []
    temps: list[float] = []
    alphas_a, alphas_b = [], []
    tree_backend = "unknown"

    for train_idx, test_idx in splits:
        assert meta.loc[train_idx, "date"].max() < meta.loc[test_idx, "date"].min()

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
            mc_model = MarketAnchoredModel().fit(p_va_ref, p_va_a, p_va_b, y[sub_va])
        else:
            scaler = TemperatureScaler(1.0)
            mc_model = MarketAnchoredModel()

        temps.append(round(scaler.temperature, 4))
        alphas_a.append(round(mc_model.alpha_a, 4))
        alphas_b.append(round(mc_model.alpha_b, 4))

        w_full = _exp_decay_weights(len(train_idx), exp_decay_halflife)
        dc_model = DixonColesBaseline().fit(meta.iloc[train_idx])
        tree_model = TreeProbModel(lgbm_params).fit(X.iloc[train_idx], y[train_idx], sample_weight=w_full)
        tree_backend = tree_model.backend

        p_a = dc_model.predict_proba(X.iloc[test_idx])
        p_b = tree_model.predict_proba(X.iloc[test_idx])
        p_ens = dc_weight * p_a + (1.0 - dc_weight) * p_b
        p_cal = scaler.transform(p_ens)
        p_ref_test = X.iloc[test_idx][["mkt_open_pH", "mkt_open_pD", "mkt_open_pA"]].to_numpy(dtype=float)
        p_c = mc_model.predict_proba(p_ref_test, p_a, p_b)
        p_mkt = meta.iloc[test_idx][["close_pH", "close_pD", "close_pA"]].to_numpy(dtype=float)

        oos_a.append(p_a)
        oos_b.append(p_b)
        oos_ens.append(p_ens)
        oos_cal.append(p_cal)
        oos_c.append(p_c)
        oos_mkt.append(p_mkt)
        oos_y.append(y[test_idx])
        oos_close_odds.append(meta.iloc[test_idx][["close_h", "close_d", "close_a"]].to_numpy(dtype=float))
        oos_ref_odds.append(meta.iloc[test_idx][["ref_h", "ref_d", "ref_a"]].to_numpy(dtype=float))

    y_all = np.concatenate(oos_y)
    close_all = np.concatenate(oos_close_odds)
    ref_all = np.concatenate(oos_ref_odds)
    p_c_all = np.concatenate(oos_c)

    metrics = {
        "model_a_dc": evaluate_predictions(np.concatenate(oos_a), y_all, close_all),
        "model_b_tree": evaluate_predictions(np.concatenate(oos_b), y_all, close_all),
        "ensemble_raw": evaluate_predictions(np.concatenate(oos_ens), y_all, close_all),
        "ensemble_calibrated": evaluate_predictions(np.concatenate(oos_cal), y_all, close_all),
        "model_c_market_anchored": evaluate_predictions(p_c_all, y_all, close_all),
        "market_baseline": evaluate_predictions(np.concatenate(oos_mkt), y_all, close_all),
    }

    mc_m = metrics["model_c_market_anchored"]
    mkt_m = metrics["market_baseline"]
    beating = mc_m["log_loss"] < mkt_m["log_loss"] and mc_m["brier_score"] < mkt_m["brier_score"]
    benchmark_status = "BEATING_MARKET" if beating else "BELOW_MARKET_CALIBRATING"

    return {
        "tree_backend": tree_backend,
        "dc_weight": dc_weight,
        "avg_temperature": round(float(np.mean(temps)), 4),
        "avg_alpha_dc": round(float(np.mean(alphas_a)), 4),
        "avg_alpha_tree": round(float(np.mean(alphas_b)), 4),
        "folds_count": len(splits),
        "oos_matches": int(len(y_all)),
        "oos_start_date": str(meta.iloc[splits[0][1][0]]["date"]),
        "oos_end_date": str(meta.iloc[splits[-1][1][-1]]["date"]),
        "benchmark_status": benchmark_status,
        "metrics": metrics,
        "stratified_ev": evaluate_stratified_ev(p_c_all, y_all, ref_all, close_all),
    }
