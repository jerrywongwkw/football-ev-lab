"""Unit tests for de-vigging, EV, Kelly Criterion, and CLV calculations."""

import pytest

from src.common.devig import (
    calc_clv,
    calc_ev,
    calc_kelly,
    devig_multiplicative,
    devig_power,
)


def test_devig_multiplicative_sums_to_one():
    probs = devig_multiplicative([2.10, 3.40, 3.50])
    assert pytest.approx(sum(probs), abs=1e-12) == 1.0
    assert probs[0] > probs[2] > 0.0


def test_devig_power_sums_to_one_and_adjusts_longshot():
    odds = [1.45, 4.50, 7.00]
    mult_probs = devig_multiplicative(odds)
    power_probs = devig_power(odds)

    assert pytest.approx(sum(power_probs), abs=1e-12) == 1.0
    # Power method penalizes longshots more than multiplicative
    assert power_probs[2] < mult_probs[2]
    assert power_probs[0] > mult_probs[0]


@pytest.mark.parametrize("bad_odds", [[], [1.0, 2.0], [0.95, 2.5]])
def test_devig_invalid_odds_raises(bad_odds):
    with pytest.raises(ValueError):
        devig_multiplicative(bad_odds)
    with pytest.raises(ValueError):
        devig_power(bad_odds)


def test_calc_ev_boundaries():
    assert pytest.approx(calc_ev(0.50, 2.00), abs=1e-12) == 0.0
    assert pytest.approx(calc_ev(0.55, 2.00), abs=1e-12) == 0.10
    assert pytest.approx(calc_ev(0.45, 2.00), abs=1e-12) == -0.10


def test_calc_kelly_quarter_and_cap():
    # Negative or zero EV -> 0 stake
    assert calc_kelly(0.50, 2.00) == 0.0
    assert calc_kelly(0.40, 2.00) == 0.0

    # Positive EV within cap: EV = 0.05, b = 1.0 -> full = 0.05, quarter = 0.0125
    stake = calc_kelly(0.525, 2.00, fraction=0.25, max_stake=0.05)
    assert pytest.approx(stake, abs=1e-12) == 0.0125

    # Huge EV should be capped at max_stake = 0.05
    capped = calc_kelly(0.80, 3.00, fraction=0.25, max_stake=0.05)
    assert capped == 0.05


def test_calc_clv():
    assert pytest.approx(calc_clv(2.20, 2.00), abs=1e-12) == 0.10
    assert pytest.approx(calc_clv(1.90, 2.00), abs=1e-12) == -0.05
    assert pytest.approx(calc_clv(2.00, 2.00), abs=1e-12) == 0.0
