"""Dixon-Coles corrected Poisson match predictor and HKJC EV evaluator."""

from __future__ import annotations

import math
from typing import Any

import numpy as np

from src.common.devig import calc_ev, calc_kelly
from src.mode1_odds.team_matcher import teams_match
from src.mode2_players.rating_engine import compute_team_ratings

BASE_GOALS = 1.35
HOME_ADVANTAGE = 1.12
RATING_BETA = 0.015
DIXON_COLES_RHO = -0.10
MAX_GOALS = 6


def ratings_to_lambdas(
    home_attack: float,
    home_defense: float,
    away_attack: float,
    away_defense: float,
) -> tuple[float, float]:
    """Convert team attack/defense ratings (0-100) into expected goals (lambda_h, lambda_a)."""
    lam_h = BASE_GOALS * HOME_ADVANTAGE * math.exp(RATING_BETA * (home_attack - away_defense))
    lam_a = BASE_GOALS * math.exp(RATING_BETA * (away_attack - home_defense))
    return (
        max(0.35, min(3.80, lam_h)),
        max(0.30, min(3.50, lam_a)),
    )


def _poisson_pmf(k: int, lam: float) -> float:
    return math.exp(-lam) * (lam ** k) / math.factorial(k)


def _tau(i: int, j: int, lam_h: float, lam_a: float, rho: float) -> float:
    if i == 0 and j == 0:
        return max(0.0, 1.0 - lam_h * lam_a * rho)
    if i == 1 and j == 0:
        return max(0.0, 1.0 + lam_a * rho)
    if i == 0 and j == 1:
        return max(0.0, 1.0 + lam_h * rho)
    if i == 1 and j == 1:
        return max(0.0, 1.0 - rho)
    return 1.0


def dixon_coles_matrix(
    lambda_h: float,
    lambda_a: float,
    max_goals: int = MAX_GOALS,
    rho: float = DIXON_COLES_RHO,
) -> np.ndarray:
    """Build normalized (max_goals+1)x(max_goals+1) Dixon-Coles score probability matrix."""
    size = max_goals + 1
    mat = np.zeros((size, size), dtype=float)
    for i in range(size):
        p_i = _poisson_pmf(i, lambda_h)
        for j in range(size):
            p_j = _poisson_pmf(j, lambda_a)
            mat[i, j] = p_i * p_j * _tau(i, j, lambda_h, lambda_a, rho)

    total = float(mat.sum())
    if total > 0:
        mat /= total
    return mat


def matrix_to_markets(matrix: np.ndarray) -> dict[str, Any]:
    """Derive 1X2 and Over/Under 2.5 probabilities from a score matrix."""
    rows, cols = matrix.shape
    p_home = 0.0
    p_draw = 0.0
    p_away = 0.0
    p_over25 = 0.0

    for i in range(rows):
        for j in range(cols):
            p = float(matrix[i, j])
            if i > j:
                p_home += p
            elif i == j:
                p_draw += p
            else:
                p_away += p
            if i + j >= 3:
                p_over25 += p

    return {
        "probs_1x2": {
            "H": round(p_home, 4),
            "D": round(p_draw, 4),
            "A": round(p_away, 4),
        },
        "prob_over25": round(p_over25, 4),
        "prob_under25": round(max(0.0, 1.0 - p_over25), 4),
    }


def _find_hkjc_match(
    fixture: dict[str, Any], hkjc_matches: list[dict[str, Any]]
) -> dict[str, Any] | None:
    for m in hkjc_matches:
        if teams_match(fixture["home_team"], m.get("home_team", "")) and teams_match(
            fixture["away_team"], m.get("away_team", "")
        ):
            return m
    return None


def predict_fixtures(
    fixtures: list[dict[str, Any]],
    rated_players: list[dict[str, Any]],
    hkjc_matches: list[dict[str, Any]],
    ev_threshold: float = 0.025,
) -> list[dict[str, Any]]:
    """Predict upcoming fixtures using Dixon-Coles and evaluate EV against HKJC."""
    predictions: list[dict[str, Any]] = []

    for fx in fixtures:
        home_r = compute_team_ratings(
            rated_players, fx["home_team"], fx.get("home_starters") or None
        )
        away_r = compute_team_ratings(
            rated_players, fx["away_team"], fx.get("away_starters") or None
        )
        lam_h, lam_a = ratings_to_lambdas(
            home_r["attack"], home_r["defense"], away_r["attack"], away_r["defense"]
        )
        mat = dixon_coles_matrix(lam_h, lam_a)
        mkts = matrix_to_markets(mat)

        hkjc_m = _find_hkjc_match(fx, hkjc_matches)
        ev_candidates: list[dict[str, Any]] = []

        if hkjc_m:
            had = hkjc_m.get("had") or {}
            for sel in ("H", "D", "A"):
                odds = had.get(sel)
                if odds and odds > 1.0:
                    p = mkts["probs_1x2"][sel]
                    ev = calc_ev(p, float(odds))
                    if ev >= ev_threshold:
                        ev_candidates.append(
                            {
                                "market": "HAD",
                                "selection": sel,
                                "hkjc_odds": round(float(odds), 3),
                                "model_prob_pct": round(p * 100.0, 2),
                                "ev_pct": round(ev * 100.0, 2),
                                "kelly_stake_pct": round(
                                    calc_kelly(p, float(odds)) * 100.0, 2
                                ),
                            }
                        )

            hilo = hkjc_m.get("hilo") or {}
            if hilo.get("line") == 2.5:
                for sel, p in (("O", mkts["prob_over25"]), ("U", mkts["prob_under25"])):
                    odds = hilo.get(sel)
                    if odds and odds > 1.0:
                        ev = calc_ev(p, float(odds))
                        if ev >= ev_threshold:
                            ev_candidates.append(
                                {
                                    "market": "HILO",
                                    "selection": sel,
                                    "hkjc_odds": round(float(odds), 3),
                                    "model_prob_pct": round(p * 100.0, 2),
                                    "ev_pct": round(ev * 100.0, 2),
                                    "kelly_stake_pct": round(
                                        calc_kelly(p, float(odds)) * 100.0, 2
                                    ),
                                }
                            )

        ev_candidates.sort(key=lambda x: x["ev_pct"], reverse=True)
        best_ev_pct = ev_candidates[0]["ev_pct"] if ev_candidates else 0.0

        predictions.append(
            {
                "match_id": hkjc_m["match_id"] if hkjc_m else fx["event_id"],
                "home_team": fx["home_team"],
                "away_team": fx["away_team"],
                "kickoff_utc": fx["kickoff_utc"],
                "lineup_confirmed": bool(fx.get("lineup_confirmed")),
                "home_rating": home_r,
                "away_rating": away_r,
                "expected_goals": {"home": round(lam_h, 3), "away": round(lam_a, 3)},
                "probs_1x2": mkts["probs_1x2"],
                "prob_over25": mkts["prob_over25"],
                "best_ev_pct": best_ev_pct,
                "value_bets": ev_candidates,
            }
        )

    return predictions
