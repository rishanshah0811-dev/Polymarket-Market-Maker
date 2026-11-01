"""Measuring volatility from a series of price changes.

How this file works (plain English):
"Volatility" is how much a price wiggles. If we chop time into equal slices
of length dt and record each slice's change r_i, then

  * realized variance (RV)  = sum of r_i^2
        -> counts ALL wiggling: smooth drifting AND sudden jumps.
  * bipower variation (BV)  = (pi/2) * sum of |r_i| * |r_{i-1}|
        -> multiplies NEIGHBOURING moves. A single jump is big in one slice
           but its neighbours are small, so the product stays small. BV
           therefore counts only the smooth part (Barndorff-Nielsen & Shephard 2004).

So  jump share = 1 - BV / RV  (floored at 0) tells us how much of the
total wiggling came from jumps. Dividing by total time gives a *rate*
(variance per hour), which lets us compare windows of different lengths.
"""

from __future__ import annotations

import numpy as np
from numpy.typing import ArrayLike

MU1_SQ_INV = np.pi / 2.0  # 1 / E|Z|^2 for a standard normal Z


def realized_variance(r: ArrayLike) -> float:
    x = np.asarray(r, dtype=np.float64)
    return float(np.sum(x * x))


def bipower_variation(r: ArrayLike) -> float:
    x = np.abs(np.asarray(r, dtype=np.float64))
    if x.size < 2:
        return 0.0
    n = x.size
    # Scale by n/(n-1) because there is one fewer neighbour pair than returns.
    return float(MU1_SQ_INV * np.sum(x[1:] * x[:-1]) * n / (n - 1))


def jump_share(rv: float, bv: float) -> float:
    """Share of total variance attributed to jumps, in [0, 1]."""
    if rv <= 0:
        return 0.0
    return float(min(1.0, max(0.0, 1.0 - bv / rv)))
