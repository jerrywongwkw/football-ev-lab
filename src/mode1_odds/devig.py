"""Mode 1 de-vigging (Power Method & Multiplicative), fair odds, and margin helpers."""

from __future__ import annotations

from typing import Sequence

from src.common.devig import (
    calc_clv,
    calc_ev,
    calc_kelly,
    devig_multiplicative,
    devig_power,
)

__all__ = [
    "american_to_decimal",
    "calc_clv",
    "calc_ev",
    "calc_fair_odds",
    "calc_kelly",
    "calc_margin_pct",
    "devig_multiplicative",
    "devig_power",
    "devig_power_safe",
]


def devig_power_safe(odds_list: Sequence[float]) -> list[float]:
    """Compute Power-method de-vigged probabilities, falling back to multiplicative on failure."""
    try:
        return devig_power(odds_list)
    except (ValueError, RuntimeError, ZeroDivisionError):
        return devig_multiplicative(odds_list)


def calc_fair_odds(
    odds_list: Sequence[float], method: str = "power"
) -> list[float]:
    """Convert raw bookmaker decimal odds into de-vigged fair decimal odds."""
    probs = (
        devig_power_safe(odds_list)
        if method == "power"
        else devig_multiplicative(odds_list)
    )
    return [round(1.0 / max(float(p), 1e-9), 3) for p in probs]


def calc_margin_pct(odds_list: Sequence[float]) -> float:
    """Calculate bookmaker overround / margin in percentage points."""
    cleaned = [float(o) for o in odds_list if o and float(o) > 1.0]
    if not cleaned:
        return 0.0
    overround = sum(1.0 / o for o in cleaned)
    return round((overround - 1.0) * 100.0, 2)


def american_to_decimal(odds_str: str | int | float | None) -> float | None:
    """Convert American odds (e.g. '-110', '+260', 'EVEN') to decimal odds."""
    if odds_str is None:
        return None
    raw = str(odds_str).strip().upper()
    if not raw:
        return None
    if raw in {"EVEN", "EV", "PK"}:
        return 2.0
    try:
        val = float(raw)
    except ValueError:
        return None
    if val >= 100.0:
        return round(1.0 + val / 100.0, 4)
    if val <= -100.0:
        return round(1.0 + 100.0 / abs(val), 4)
    return None
