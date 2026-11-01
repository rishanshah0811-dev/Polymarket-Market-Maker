import math

import pytest

from pmmm.mm.quoting import fixed_quotes, logit_quotes, snap_quotes


def test_snap_rounds_outwards() -> None:
    assert snap_quotes(0.4949, 0.5051) == (0.49, 0.51)
    assert snap_quotes(0.50, 0.50) == (0.50, 0.51)  # at least one tick apart
    assert snap_quotes(-0.2, 0.003) == (0.01, 0.02)  # clamped inside (0, 1)
    assert snap_quotes(0.995, 1.4) == (0.98, 0.99)


def test_flat_inventory_is_symmetric_around_mid() -> None:
    b, a = logit_quotes(0.0, var_rate=1.0, hold_h=1 / 12, q=0, q_max=100, c=1.0, kappa=1.0)
    assert b < 0.5 < a
    assert pytest.approx(0.5 - b, abs=0.011) == a - 0.5


def test_more_volatility_means_wider_quotes() -> None:
    calm = logit_quotes(0.0, 0.1, 1 / 12, 0, 100, 1.0, 1.0)
    wild = logit_quotes(0.0, 10.0, 1 / 12, 0, 100, 1.0, 1.0)
    assert (wild[1] - wild[0]) > (calm[1] - calm[0])


def test_long_inventory_lowers_quotes() -> None:
    flat = logit_quotes(0.0, 1.0, 1 / 12, 0, 100, 1.0, 2.0)
    long_ = logit_quotes(0.0, 1.0, 1 / 12, 80, 100, 1.0, 2.0)
    short = logit_quotes(0.0, 1.0, 1 / 12, -80, 100, 1.0, 2.0)
    assert long_[0] < flat[0] and long_[1] < flat[1]
    assert short[0] > flat[0] and short[1] > flat[1]


def test_floor_applies_when_volatility_is_zero() -> None:
    b, a = logit_quotes(0.0, 0.0, 1 / 12, 0, 100, c=1.0, kappa=0.0, d_floor=0.2)
    assert b == pytest.approx(math.floor(100 / (1 + math.exp(0.2))) / 100)
    assert a > 0.5


def test_fixed_quotes() -> None:
    assert fixed_quotes(0.50, 0.02, 0, 100, 1.0) == (0.48, 0.52)
    b, a = fixed_quotes(0.50, 0.02, 100, 100, 1.0)  # fully long: lean down one half-spread
    assert (b, a) == (0.46, 0.50)
