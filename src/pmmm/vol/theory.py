"""What theory predicts the volatility should be.

How this file works (plain English):
Archak & Ipeirotis (2008) imagine a hidden "score" X that wanders randomly
(Brownian motion) until the deadline T. The event happens if X ends above 0.
The fair price is then p_t = Phi( X_t / (s * sqrt(T - t)) ), where Phi is the
normal cumulative distribution. Working out how p moves (Ito's lemma) gives

    variance of price changes per hour  =  phi( Phi^-1(p) )^2 / tau

where phi is the normal bell curve, Phi^-1 is its inverse, and tau is the hours left.
The striking part is that the speed s of the hidden score cancels out, so the
prediction has **no free parameters**. Two clear, testable claims:
  (1) volatility is highest at p = 0.5 and falls towards 0 and 1, in the exact shape phi^2;
  (2) at a fixed price, variance grows like 1 / tau as the deadline approaches.
"""

from __future__ import annotations

import numpy as np
from numpy.typing import ArrayLike, NDArray
from scipy.stats import norm


def archak_variance_rate(p: ArrayLike, tau_h: ArrayLike) -> NDArray[np.float64]:
    """Predicted variance of probability changes per hour."""
    p_arr = np.clip(np.asarray(p, dtype=np.float64), 1e-6, 1 - 1e-6)
    tau = np.asarray(tau_h, dtype=np.float64)
    return np.asarray(norm.pdf(norm.ppf(p_arr)) ** 2 / tau, dtype=np.float64)
