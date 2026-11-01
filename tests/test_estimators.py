"""The estimators must recover known answers from simulated prices."""

import numpy as np
import pytest

from pmmm.vol.estimators import bipower_variation, jump_share, realized_variance


def test_rv_and_bv_recover_known_volatility() -> None:
    rng = np.random.default_rng(0)
    sigma, dt, n = 0.8, 1 / 12, 200_000  # vol 0.8 per sqrt(hour), 5-minute steps
    r = sigma * np.sqrt(dt) * rng.standard_normal(n)
    total_time = n * dt
    assert realized_variance(r) / total_time == pytest.approx(sigma**2, rel=0.01)
    assert bipower_variation(r) / total_time == pytest.approx(sigma**2, rel=0.02)


def test_bipower_ignores_jumps() -> None:
    rng = np.random.default_rng(1)
    sigma, dt, n = 0.5, 1 / 12, 200_000
    r = sigma * np.sqrt(dt) * rng.standard_normal(n)
    jumps = np.zeros(n)
    idx = rng.choice(n, size=200, replace=False)
    jumps[idx] = rng.choice([-1.0, 1.0], size=200) * 1.5
    total = r + jumps
    diffusive_var = sigma**2 * n * dt
    jump_var = float(np.sum(jumps**2))
    rv, bv = realized_variance(total), bipower_variation(total)
    assert rv == pytest.approx(diffusive_var + jump_var, rel=0.02)
    assert bv == pytest.approx(diffusive_var, rel=0.05)
    assert jump_share(rv, bv) == pytest.approx(jump_var / (diffusive_var + jump_var), abs=0.03)


def test_jump_share_edge_cases() -> None:
    assert jump_share(0.0, 0.0) == 0.0
    assert jump_share(1.0, 2.0) == 0.0  # BV can exceed RV by noise; floor at 0
    assert jump_share(1.0, 0.0) == 1.0
    assert bipower_variation([0.3]) == 0.0


def test_archak_prediction_shape() -> None:
    from scipy.stats import norm

    from pmmm.vol.theory import archak_variance_rate

    # At p = 0.5: phi(0)^2 / tau = 1/(2 pi) / tau
    assert archak_variance_rate(0.5, 2.0)[()] == pytest.approx(1 / (2 * np.pi) / 2.0)
    # Symmetric in p, and halving tau doubles the variance.
    assert archak_variance_rate(0.2, 1.0)[()] == pytest.approx(archak_variance_rate(0.8, 1.0)[()])
    assert archak_variance_rate(0.3, 0.5)[()] == pytest.approx(
        2 * archak_variance_rate(0.3, 1.0)[()]
    )
    assert archak_variance_rate(0.9, 1.0)[()] == pytest.approx(norm.pdf(norm.ppf(0.9)) ** 2)


def test_archak_matches_simulation() -> None:
    """Simulate the Archak model and check our formula predicts the realised variance."""
    from scipy.stats import norm

    from pmmm.vol.theory import archak_variance_rate

    rng = np.random.default_rng(3)
    big_t, steps, paths = 10.0, 2000, 4000
    dt = big_t / steps
    x = np.zeros(paths)
    obs, pred = 0.0, 0.0
    for i in range(steps - 200):  # stop before the very end where the formula blows up
        tau = big_t - i * dt
        p0 = norm.cdf(x / np.sqrt(tau))
        x = x + np.sqrt(dt) * rng.standard_normal(paths)
        p1 = norm.cdf(x / np.sqrt(tau - dt))
        obs += float(np.sum((p1 - p0) ** 2))
        pred += float(np.sum(archak_variance_rate(p0, tau) * dt))
    assert obs / pred == pytest.approx(1.0, rel=0.03)
