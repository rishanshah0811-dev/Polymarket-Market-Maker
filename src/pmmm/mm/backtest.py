"""Replaying history to see how a market maker would have done.

How this file works (plain English):
We don't have historical order books, only trades, but we know who was the
aggressive side of each trade (from the blockchain). So we replay every trade
in time order and ask: "if my quotes had been sitting in the book, would this
trade have hit me?"

  * A taker BUY at price P would have hit my ASK only if P was strictly
    *above* my ask. They paid more than I was asking, so my cheaper offer
    would have been taken first.
  * A taker SELL at P would have hit my BID only if P was strictly *below* it.

Requiring "strictly through" my price is deliberately cautious: we never assume
we were first in a queue at the same price. It is also *pessimistic*: we only
get filled when the market is already moving past us. So there is a second,
optimistic rule (`at_touch`): also fill when the trade happens exactly AT my
price. The truth for a real market maker lies between the two.

Other honesty rules built in:
  * **Latency:** my quotes only use trades at least `latency_s` seconds old.
    I can't react to a trade at the same moment it happens.
  * **Fair value** comes from recent buyer-initiated and seller-initiated trade
    prices (rough stand-ins for the ask and bid), and nothing from the future.
  * **Inventory limit:** I stop buying (or selling) once I hold q_max shares.
  * At the end, whatever I still hold **settles** at $1 or $0.
  * Fees: Polymarket charged no fees on these markets in 2025 (checked in the data).
  * `pull_capped` (off by default, so milestones 4-5 reproduce exactly): quotes are
    capped at 0.01-0.99, so once fair value reaches 0.99 our ask would sit at or
    below it and sell the near-certain winner cheap. With the flag on, we simply
    don't quote that side (and likewise the bid at 0.01). Found in milestone 6.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np
from numba import njit
from numpy.typing import NDArray

from pmmm.mm.quoting import P_MAX, P_MIN, fixed_quotes, logit_quotes

STRAT_NAIVE, STRAT_CONST, STRAT_SURFACE, STRAT_SURFACE_PULLBACK = 0, 1, 2, 3
STRATEGY_NAMES = {0: "naive", 1: "const_vol", 2: "surface", 3: "surface_pullback"}


@dataclass(frozen=True)
class Params:
    strategy: int
    c: float = 1.0  # half-spread in units of typical move over the holding time
    kappa: float = 1.0  # inventory lean
    half_spread: float = 0.02  # naive strategy only (probability units)
    hold_h: float = 1 / 12  # holding horizon for the risk calculation (hours)
    d_floor: float = 0.0  # minimum half-spread in log-odds
    var_const: float = 1.0  # const_vol strategy: one variance rate per market kind
    tau_stop_h: float = 0.0  # pullback: stop quoting this close to the end
    var_cap: float = 1e9  # pullback: stop quoting when variance rate exceeds this
    latency_s: int = 5
    size: float = 100.0  # shares per fill (max)
    q_max: float = 500.0  # inventory limit in shares
    fresh_s: int = 1800  # how recent bid/ask stand-ins must be to average them
    at_touch: bool = False  # optimistic fill rule: also fill at exactly our price
    pull_capped: bool = False  # don't quote a side the 0.01/0.99 cap would put past fair value


@njit(cache=True)
def _bucket(v: float, edges: NDArray[np.float64]) -> int:
    if v < edges[0] or v >= edges[-1]:
        return -1
    lo, hi = 0, edges.size - 1
    while hi - lo > 1:
        mid = (lo + hi) // 2
        if v >= edges[mid]:
            lo = mid
        else:
            hi = mid
    return lo


@njit(cache=True)
def _fair_value(lb_p: float, lb_t: int, ls_p: float, ls_t: int, now: int, fresh_s: int) -> float:
    """Fair value clipped to [0.01, 0.99]; -1 if nothing seen yet."""
    m = _raw_fair_value(lb_p, lb_t, ls_p, ls_t, now, fresh_s)
    return m if m < 0 else min(max(m, 0.01), 0.99)


@njit(cache=True)
def _raw_fair_value(
    lb_p: float, lb_t: int, ls_p: float, ls_t: int, now: int, fresh_s: int
) -> float:
    """Average the latest buyer- and seller-initiated prices if both are fresh and
    not crossed; otherwise use whichever is more recent. Returns -1 if nothing seen yet."""
    if lb_t < 0 and ls_t < 0:
        return -1.0
    both_fresh = lb_t >= 0 and ls_t >= 0 and lb_t >= now - fresh_s and ls_t >= now - fresh_s
    if both_fresh and ls_p <= lb_p:
        m = 0.5 * (lb_p + ls_p)
    elif lb_t > ls_t:
        m = lb_p
    else:
        m = ls_p
    return m


@njit(cache=True)
def run_market(
    ts: NDArray[np.int64],
    price: NDArray[np.float64],
    side: NDArray[np.int8],
    shares: NDArray[np.float64],
    t_end: int,
    settle: float,
    rates: NDArray[np.float64],  # variance rate per hour, [p_bin, tau_bin] for this market kind
    p_edges: NDArray[np.float64],
    tau_edges: NDArray[np.float64],
    strategy: int,
    c: float,
    kappa: float,
    half_spread: float,
    hold_h: float,
    d_floor: float,
    var_const: float,
    tau_stop_h: float,
    var_cap: float,
    latency_s: int,
    size: float,
    q_max: float,
    fresh_s: int,
    at_touch: bool = False,
    pull_capped: bool = False,
) -> tuple[
    NDArray[np.int64],
    NDArray[np.int8],
    NDArray[np.float64],
    NDArray[np.float64],
    NDArray[np.float64],
    int,
    float,
    float,
    int,
]:
    """Replay one market. Returns fills (ts, our side +1 buy/-1 sell, price, qty, fair
    value at fill), number of fills, final cash, final inventory, and slots quoted."""
    n = ts.size
    f_ts = np.zeros(n, np.int64)
    f_side = np.zeros(n, np.int8)
    f_px = np.zeros(n)
    f_qty = np.zeros(n)
    f_mid = np.zeros(n)
    nf = 0
    cash, q = 0.0, 0.0
    lb_p, ls_p = 0.0, 0.0
    lb_t, ls_t = -1, -1
    j = 0
    quoted = 0
    slack = -1e-9 if at_touch else 1e-9
    for i in range(n):
        now = ts[i]
        if now >= t_end:
            break
        # Learn only from trades old enough to have reached us.
        while j < n and ts[j] <= now - latency_s:
            if side[j] > 0:
                lb_p, lb_t = price[j], ts[j]
            else:
                ls_p, ls_t = price[j], ts[j]
            j += 1
        m_raw = _raw_fair_value(lb_p, lb_t, ls_p, ls_t, now, fresh_s)
        if m_raw < 0:
            continue
        m = min(max(m_raw, 0.01), 0.99)
        tau_h = (t_end - now) / 3600.0
        x = math.log(m / (1.0 - m))
        if strategy == 0:
            bid, ask = fixed_quotes(m, half_spread, q, q_max, kappa)
        else:
            if strategy == 1:
                var = var_const
            else:
                pb = _bucket(m, p_edges)
                tb = _bucket(tau_h, tau_edges)
                if pb < 0:
                    pb = 0 if m < p_edges[0] else p_edges.size - 2
                if tb < 0:
                    tb = 0 if tau_h < tau_edges[0] else tau_edges.size - 2
                var = rates[pb, tb]
                if strategy == 3 and (tau_h < tau_stop_h or var > var_cap):
                    continue
            bid, ask = logit_quotes(x, var, hold_h, q, q_max, c, kappa, d_floor)
        if pull_capped:
            if m_raw >= P_MAX:
                ask = math.inf  # no ask: a capped ask would sell below fair value
            if m_raw <= P_MIN:
                bid = -math.inf
        quoted += 1
        if side[i] > 0 and price[i] > ask + slack and q > -q_max:
            qty = min(size, shares[i], q + q_max)
            cash += qty * ask
            q -= qty
            f_ts[nf], f_side[nf], f_px[nf], f_qty[nf], f_mid[nf] = now, -1, ask, qty, m
            nf += 1
        elif side[i] < 0 and price[i] < bid - slack and q < q_max:
            qty = min(size, shares[i], q_max - q)
            cash -= qty * bid
            q += qty
            f_ts[nf], f_side[nf], f_px[nf], f_qty[nf], f_mid[nf] = now, 1, bid, qty, m
            nf += 1
    cash += q * settle
    return f_ts, f_side, f_px, f_qty, f_mid, nf, cash, q, quoted


@njit(cache=True)
def fair_value_path(
    ts: NDArray[np.int64], price: NDArray[np.float64], side: NDArray[np.int8], fresh_s: int
) -> NDArray[np.float64]:
    """Fair value right after each trade (no latency): used only to *score* fills
    afterwards (markouts), never to make trading decisions."""
    n = ts.size
    out = np.zeros(n)
    lb_p, ls_p = 0.0, 0.0
    lb_t, ls_t = -1, -1
    for i in range(n):
        if side[i] > 0:
            lb_p, lb_t = price[i], ts[i]
        else:
            ls_p, ls_t = price[i], ts[i]
        out[i] = _fair_value(lb_p, lb_t, ls_p, ls_t, ts[i], fresh_s)
    return out


def markouts(
    fill_ts: NDArray[np.int64],
    fill_side: NDArray[np.int8],
    fill_px: NDArray[np.float64],
    fill_qty: NDArray[np.float64],
    ts: NDArray[np.int64],
    fv: NDArray[np.float64],
    t_end: int,
    settle: float,
    horizon_s: int,
) -> float:
    """Sum over fills of qty * (fair value `horizon_s` later - fill price) * our side.
    Positive = the price moved our way after we traded; negative = we were picked off.
    Past the market's end, the settlement value is used."""
    if fill_ts.size == 0:
        return 0.0
    target = fill_ts + horizon_s
    idx = np.searchsorted(ts, target, side="right") - 1
    later = np.where(target >= t_end, settle, fv[np.clip(idx, 0, fv.size - 1)])
    return float(np.sum(fill_qty * (later - fill_px) * fill_side))
