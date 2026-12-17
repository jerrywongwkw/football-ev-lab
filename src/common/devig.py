"""Quantitative de-vigging, Expected Value (EV), Kelly Criterion, and CLV utilities."""

from typing import Sequence
from scipy.optimize import brentq


def _validate_odds(odds_list: Sequence[float]) -> list[float]:
    """Validate and convert an odds sequence to floats (> 1.0)."""
    if not odds_list:
        raise ValueError("odds_list must not be empty.")
    cleaned = [float(o) for o in odds_list]
    if any(o <= 1.0 for o in cleaned):
        raise ValueError("All decimal odds must be strictly greater than 1.0.")
    return cleaned


def devig_multiplicative(odds_list: Sequence[float]) -> list[float]:
    """Remove bookmaker margin proportionally (multiplicative method).

    Args:
        odds_list: Decimal odds for all mutually exclusive outcomes.

    Returns:
        List of fair implied probabilities summing to 1.0.
    """
    cleaned = _validate_odds(odds_list)
    implied = [1.0 / o for o in cleaned]
    total = sum(implied)
    return [p / total for p in implied]


def devig_power(odds_list: Sequence[float]) -> list[float]:
    """Remove bookmaker margin using the Power method (p_fair = p_implied ** k).

    Solves for exponent k such that sum((1 / o_i) ** k) == 1.0 using Brent's method.

    Args:
        odds_list: Decimal odds for all mutually exclusive outcomes.

    Returns:
        List of fair implied probabilities summing to 1.0.
    """
    cleaned = _validate_odds(odds_list)
    if len(cleaned) == 1:
        return [1.0]

    implied = [1.0 / o for o in cleaned]
    overround = sum(implied)
    if abs(overround - 1.0) < 1e-12:
        return implied

    def objective(k: float) -> float:
        return sum(p ** k for p in implied) - 1.0

    low, high = 1e-6, 100.0
    while objective(high) > 0:
        high *= 2.0

    k_star = brentq(objective, low, high, xtol=1e-12)
    fair_probs = [p ** k_star for p in implied]
    total = sum(fair_probs)
    return [p / total for p in fair_probs]


def calc_ev(true_prob: float, offered_odds: float) -> float:
    """Calculate Expected Value (EV) as a decimal return rate.

    Formula: EV = (P_model * Decimal_Odds) - 1.
    """
    if not 0.0 <= true_prob <= 1.0:
        raise ValueError("true_prob must be between 0.0 and 1.0.")
    if offered_odds <= 1.0:
        raise ValueError("offered_odds must be greater than 1.0.")
    return (true_prob * offered_odds) - 1.0


def calc_kelly(
    true_prob: float,
    offered_odds: float,
    fraction: float = 0.25,
    max_stake: float = 0.05,
) -> float:
    """Calculate fractional Kelly stake capped at max_stake.

    Args:
        true_prob: Estimated true probability of the outcome.
        offered_odds: Decimal odds offered by the bookmaker.
        fraction: Kelly multiplier (default 0.25 for quarter-Kelly).
        max_stake: Maximum bankroll fraction allowed per bet (default 0.05).

    Returns:
        Recommended bankroll fraction in [0.0, max_stake].
    """
    ev = calc_ev(true_prob, offered_odds)
    if ev <= 0.0:
        return 0.0
    if fraction <= 0.0 or max_stake <= 0.0:
        return 0.0

    full_kelly = ev / (offered_odds - 1.0)
    return min(full_kelly * fraction, max_stake)


def calc_clv(bet_odds: float, close_devig_odds: float) -> float:
    """Calculate Closing Line Value (CLV) relative to fair closing odds.

    Formula: CLV = (bet_odds / close_devig_odds) - 1.
    """
    if bet_odds <= 1.0 or close_devig_odds <= 1.0:
        raise ValueError("Both bet_odds and close_devig_odds must be greater than 1.0.")
    return (bet_odds / close_devig_odds) - 1.0
