"""Where to place our bid and ask.

How this file works (plain English):
A market maker needs three ingredients:
  1. a fair value (our best guess of the true price), from recent trades;
  2. how risky the next few minutes are, i.e. volatility;
  3. how much we already own (inventory).

Avellaneda & Stoikov (2008) showed the optimal quotes look like this:
  * Start from a **reservation price**: fair value, nudged *away* from what we
    already hold. If we own a lot, we lower both quotes so we're more likely to
    sell and less likely to buy more.
  * Put the bid and ask a **half-spread** either side of it. The half-spread
    grows with volatility, because riskier periods need a bigger cushion.

We work in log-odds, so "fair value +/- half-spread" behaves sensibly
near 0 and 1. With x = log-odds of fair value, s = sqrt(variance per hour * h)
(the typical move over our holding time h), q = inventory and Q = max inventory:

    reservation  x_r = x - kappa * (q / Q) * s
    half-spread  d   = max(d_floor, c * s)
    bid = inv_logit(x_r - d),  ask = inv_logit(x_r + d),  rounded *outwards* to the tick.

c (how wide) and kappa (how hard we lean against inventory) are tuned on training data.

The functions are compiled with numba (@njit) so the backtest can call them
millions of times quickly. They still work like normal Python functions.
"""

from __future__ import annotations

import math

from numba import njit

TICK = 0.01
P_MIN, P_MAX = 0.01, 0.99


@njit(cache=True)
def _inv_logit(x: float) -> float:
    if x >= 0:
        return 1.0 / (1.0 + math.exp(-x))
    e = math.exp(x)
    return e / (1.0 + e)


@njit(cache=True)
def snap_quotes(bid: float, ask: float, tick: float = TICK) -> tuple[float, float]:
    """Round the bid down and the ask up to the tick grid, keeping them inside (0, 1)
    and at least one tick apart. Rounding outwards never makes our quote more generous."""
    b = math.floor(bid / tick + 1e-9) * tick
    a = math.ceil(ask / tick - 1e-9) * tick
    b = min(max(b, P_MIN), P_MAX - tick)
    a = max(min(a, P_MAX), b + tick)
    return round(b, 10), round(a, 10)


@njit(cache=True)
def logit_quotes(
    x_mid: float,
    var_rate: float,
    hold_h: float,
    q: float,
    q_max: float,
    c: float,
    kappa: float,
    d_floor: float = 0.0,
) -> tuple[float, float]:
    """Avellaneda-Stoikov-style quotes in log-odds; returns (bid, ask) as prices."""
    s = math.sqrt(max(var_rate, 0.0) * hold_h)
    x_r = x_mid - kappa * (q / q_max) * s
    d = max(d_floor, c * s)
    return snap_quotes(_inv_logit(x_r - d), _inv_logit(x_r + d))


@njit(cache=True)
def fixed_quotes(
    p_mid: float, half_spread: float, q: float, q_max: float, kappa: float
) -> tuple[float, float]:
    """Naive baseline: constant spread in cents, a simple inventory lean, no volatility."""
    r = p_mid - kappa * (q / q_max) * half_spread
    return snap_quotes(r - half_spread, r + half_spread)
