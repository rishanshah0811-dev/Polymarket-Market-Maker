"""Probability <-> log-odds helpers.

How this file works (plain English):
A Polymarket price like 0.70 is the crowd's probability that something happens.
Probabilities are stuck between 0 and 1, which makes them awkward to model:
a move from 0.50 to 0.55 is small, but a move from 0.97 to 1.02 is impossible.
So we stretch the 0..1 range onto the whole number line using "log-odds"
(also called the logit):

    logit(p) = ln( p / (1 - p) )

p = 0.5 becomes 0, p = 0.9 becomes about +2.2, p = 0.1 becomes about -2.2.
On this stretched scale, up and down moves behave more like ordinary stock
returns, which lets us reuse standard volatility tools.
"""

from __future__ import annotations

import numpy as np
from numpy.typing import ArrayLike, NDArray

# Polymarket's smallest price step (tick) is 0.01 on most markets and 0.001 on some.
# Prices of exactly 0 or 1 would give infinite log-odds, so we clip just inside.
DEFAULT_EPS = 1e-3


def clip_prob(p: ArrayLike, eps: float = DEFAULT_EPS) -> NDArray[np.float64]:
    """Keep probabilities strictly inside (eps, 1 - eps)."""
    if not 0.0 < eps < 0.5:
        raise ValueError("eps must be in (0, 0.5)")
    return np.clip(np.asarray(p, dtype=np.float64), eps, 1.0 - eps)


def logit(p: ArrayLike, eps: float = DEFAULT_EPS) -> NDArray[np.float64]:
    """Probability -> log-odds."""
    q = clip_prob(p, eps)
    return np.log(q / (1.0 - q))


def inv_logit(x: ArrayLike) -> NDArray[np.float64]:
    """Log-odds -> probability (the 'sigmoid' function)."""
    x = np.asarray(x, dtype=np.float64)
    return 1.0 / (1.0 + np.exp(-x))


def dlogit_dp(p: ArrayLike, eps: float = DEFAULT_EPS) -> NDArray[np.float64]:
    """How much log-odds move per unit move in probability: 1 / (p (1 - p)).

    Near 0.5 this is 4; near 0.01 it is about 101. That is why a 1-cent tick
    near the edges is a huge move in log-odds, and why we treat extremes carefully.
    """
    q = clip_prob(p, eps)
    return 1.0 / (q * (1.0 - q))
