"""Paper trading on the live order book (no real orders, no money).

How this file works (plain English):
For every market we follow, we run the same four strategies as the backtest
(naive, const_vol, surface, surface_pullback) side by side, each with the two
fill rules (through / touch). That's 8 imaginary traders watching the same live data.

Differences from the backtest, all in the direction of realism:
  * **Fair value is the real order-book microprice**, not a guess from past trades.
  * **Post-only:** our quotes are never allowed to cross the real book. A bid at or
    above the best ask would be an aggressive buy, which a market maker
    doesn't do, so we pull it back one tick.
  * **Latency:** a quote only becomes "live" `latency_s` seconds after we compute it.
  * Fees: Polymarket now charges takers only, so a maker pays 0. Maker rebates
    are ignored (conservative).

A live trade fills an imaginary trader using the same rules as the backtest. Its
P&L is marked to the current mid, and replaced by the $1 / $0 payout once the
market resolves.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np

from pmmm.mm.backtest import STRATEGY_NAMES, Params, _bucket
from pmmm.mm.quoting import P_MAX, P_MIN, fixed_quotes, logit_quotes, snap_quotes
from pmmm.vol.surface import P_EDGES, TAU_EDGES_H

PE, TE = np.array(P_EDGES), np.array(TAU_EDGES_H)


@dataclass
class Trader:
    params: Params
    q: float = 0.0
    cash: float = 0.0
    fills: int = 0
    shares: float = 0.0
    notional: float = 0.0
    spread_capture: float = 0.0
    live_bid: float | None = None
    live_ask: float | None = None
    pending: list[tuple[float, float | None, float | None]] = field(default_factory=list)

    def value(self, mark: float) -> float:
        return self.cash + self.q * mark


@dataclass
class MarketState:
    asset_id: str
    slug: str
    kind: str
    end_ts: float
    rates: np.ndarray
    var_const: float
    traders: dict[str, Trader]
    fair: float | None = None
    mid: float | None = None
    best_bid: float | None = None
    best_ask: float | None = None
    tick: float = 0.01
    settled: float | None = None


def make_traders(frozen: dict[str, dict[int, Params]]) -> dict[str, Trader]:
    out = {}
    for tag, by_code in frozen.items():
        for code, p in by_code.items():
            out[f"{STRATEGY_NAMES[code]}|{tag}"] = Trader(p)
    return out


def quote_for(tr: Trader, m: MarketState, now: float) -> tuple[float | None, float | None]:
    """One trader's quotes given the live book and its inventory (None = not quoting)."""
    p = tr.params
    if m.fair is None or m.best_bid is None or m.best_ask is None:
        return None, None
    tau_h = (m.end_ts - now) / 3600.0
    if tau_h <= 0:
        return None, None
    fv = min(max(m.fair, 0.01), 0.99)
    if p.strategy == 0:
        bid, ask = fixed_quotes(fv, p.half_spread, tr.q, p.q_max, p.kappa)
    else:
        if p.strategy == 1:
            var = m.var_const
        else:
            pb = _bucket(fv, PE)
            tb = _bucket(tau_h, TE)
            pb = pb if pb >= 0 else (0 if fv < PE[0] else len(PE) - 2)
            tb = tb if tb >= 0 else (0 if tau_h < TE[0] else len(TE) - 2)
            var = float(m.rates[pb, tb])
            if p.strategy == 3 and tau_h < p.tau_stop_h:
                return None, None
        bid, ask = logit_quotes(
            math.log(fv / (1 - fv)), var, p.hold_h, tr.q, p.q_max, p.c, p.kappa, p.d_floor
        )
    # Post-only: never cross the live book.
    bid = min(bid, m.best_ask - m.tick)
    ask = max(ask, m.best_bid + m.tick)
    bid, ask = snap_quotes(bid, ask, m.tick)
    if tr.q >= p.q_max:
        bid_out: float | None = None
    else:
        bid_out = bid
    ask_out: float | None = None if tr.q <= -p.q_max else ask
    # Quotes are capped at 0.01-0.99. Once the book is beyond the cap, a capped
    # quote would sit on the wrong side of fair value, so don't post it.
    if p.pull_capped and m.fair >= P_MAX:
        ask_out = None
    if p.pull_capped and m.fair <= P_MIN:
        bid_out = None
    return bid_out, ask_out


def on_book(
    m: MarketState,
    best_bid: float | None,
    best_ask: float | None,
    micro: float | None,
    mid: float | None,
    tick: float,
    now: float,
) -> None:
    m.best_bid, m.best_ask, m.fair, m.mid, m.tick = best_bid, best_ask, micro, mid, tick
    for tr in m.traders.values():
        b, a = quote_for(tr, m, now)
        tr.pending.append((now + tr.params.latency_s, b, a))
        activate(tr, now)


def activate(tr: Trader, now: float) -> None:
    """Promote pending quotes whose latency has passed."""
    keep = []
    for t_live, b, a in tr.pending:
        if t_live <= now:
            tr.live_bid, tr.live_ask = b, a
        else:
            keep.append((t_live, b, a))
    tr.pending = keep


def on_trade(m: MarketState, price: float, size: float, side: str, now: float) -> None:
    """A real taker trade: did it hit any imaginary trader's live quote?"""
    for tr in m.traders.values():
        activate(tr, now)
        p = tr.params
        slack = -1e-9 if p.at_touch else 1e-9
        fair = m.fair if m.fair is not None else price
        if side == "BUY" and tr.live_ask is not None and price > tr.live_ask + slack:
            qty = min(p.size, size, tr.q + p.q_max)
            if qty > 0:
                tr.cash += qty * tr.live_ask
                tr.q -= qty
                tr.spread_capture += qty * (tr.live_ask - fair)
                tr.fills += 1
                tr.shares += qty
                tr.notional += qty * tr.live_ask
        elif side == "SELL" and tr.live_bid is not None and price < tr.live_bid - slack:
            qty = min(p.size, size, p.q_max - tr.q)
            if qty > 0:
                tr.cash -= qty * tr.live_bid
                tr.q += qty
                tr.spread_capture += qty * (fair - tr.live_bid)
                tr.fills += 1
                tr.shares += qty
                tr.notional += qty * tr.live_bid
