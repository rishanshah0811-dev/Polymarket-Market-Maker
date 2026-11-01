import numpy as np
import pytest

from pmmm.core.prob import clip_prob, dlogit_dp, inv_logit, logit


def test_half_is_zero() -> None:
    assert logit(0.5)[()] == pytest.approx(0.0)


def test_known_values() -> None:
    # ln(0.9 / 0.1) = ln(9)
    assert logit(0.9)[()] == pytest.approx(np.log(9.0))
    assert logit(0.1)[()] == pytest.approx(-np.log(9.0))


def test_round_trip() -> None:
    p = np.linspace(0.01, 0.99, 99)
    assert np.allclose(inv_logit(logit(p)), p)


def test_extremes_are_clipped_not_infinite() -> None:
    out = logit([0.0, 1.0])
    assert np.all(np.isfinite(out))
    assert out[0] < 0 < out[1]


def test_clip_rejects_bad_eps() -> None:
    with pytest.raises(ValueError):
        clip_prob(0.5, eps=0.6)


def test_slope_is_four_at_half() -> None:
    assert dlogit_dp(0.5)[()] == pytest.approx(4.0)
