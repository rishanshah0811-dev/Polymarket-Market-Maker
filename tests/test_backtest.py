"""The replay engine must follow its rules exactly on hand-built trade streams."""

import numpy as np
import pytest

from pmmm.mm.backtest import Params, fair_value_path, markouts, run_market
from pmmm.vol.surface import P_EDGES, TAU_EDGES_H

PE = np.array(P_EDGES)
TE = np.array(TAU_EDGES_H)
RATES = np.full((len(P_EDGES) - 1, len(TAU_EDGES_H) - 1), 1.0)


def _run(ts, px, sd, sh, t_end=10_000, settle=1.0, rates=RATES, **kw):  # type: ignore[no-untyped-def]
    p = Params(**{"strategy": 0, "latency_s": 5, **kw})
    return run_market(
        np.array(ts, np.int64),
        np.array(px, float),
        np.array(sd, np.int8),
        np.array(sh, float),
        t_end,
        settle,
        rates,
        PE,
        TE,
        p.strategy,
        p.c,
        p.kappa,
        p.half_spread,
        p.hold_h,
        p.d_floor,
        p.var_const,
        p.tau_stop_h,
        p.var_cap,
        p.latency_s,
        p.size,
        p.q_max,
        p.fresh_s,
        p.at_touch,
        p.pull_capped,
    )


def test_fills_only_when_trade_goes_through_our_quote() -> None:
    # Two trades set fair value 0.50 (bid-side 0.49, ask-side 0.51). Naive quotes 0.48/0.52.
    # The probe trades come within 5 s of each other, so latency keeps fair value at 0.50.
    ts = [0, 1, 10, 11, 12]
    px = [0.51, 0.49, 0.52, 0.53, 0.47]  # 0.52 = at our ask (no fill); 0.53 through; 0.47 through
    sd = [1, -1, 1, 1, -1]
    sh = [50, 50, 50, 50, 50]
    f_ts, f_side, f_px, f_qty, _, nf, cash, q, _ = _run(ts, px, sd, sh, kappa=0.0)
    assert nf == 2
    assert list(f_side[:nf]) == [-1, 1]
    assert list(f_px[:nf]) == pytest.approx([0.52, 0.48])
    assert q == 0
    assert cash == pytest.approx(50 * (0.52 - 0.48))  # captured the spread on 50 shares


def test_latency_hides_the_newest_trades() -> None:
    # With 5 s latency, the trade at t=3 can't use the trades at t=0/1 yet, so no quote.
    f = _run([0, 1, 3], [0.51, 0.49, 0.60], [1, -1, 1], [10, 10, 10])
    assert f[5] == 0 and f[8] == 0


def test_inventory_limit_and_settlement() -> None:
    ts = [0, 1] + [100 + i for i in range(10)]
    px = [0.51, 0.49] + [0.30] * 10  # sellers keep dumping far below our bid
    sd = [1, -1] + [-1] * 10
    sh = [100] * 12
    _, f_side, f_px, f_qty, _, nf, cash, q, _ = _run(ts, px, sd, sh, size=100, q_max=300)
    assert q == 300  # stopped at the limit
    assert nf == 3
    assert list(f_side[:nf]) == [1, 1, 1]
    paid = float(np.sum(f_px[:nf] * f_qty[:nf]))
    assert cash == pytest.approx(300 * 1.0 - paid)  # 300 shares settled at $1


def test_no_lookahead_future_trades_do_not_change_past_fills() -> None:
    base_ts = [0, 1, 100, 200]
    base = _run(base_ts, [0.51, 0.49, 0.53, 0.47], [1, -1, 1, -1], [50] * 4)
    extra = _run(base_ts + [500], [0.51, 0.49, 0.53, 0.47, 0.99], [1, -1, 1, -1, 1], [50] * 5)
    nf = base[5]
    assert extra[5] >= nf
    assert list(extra[2][:nf]) == list(base[2][:nf])


def test_surface_strategy_uses_rates_and_pullback_stops_quoting() -> None:
    ts, px, sd, sh = [0, 1, 100], [0.51, 0.49, 0.60], [1, -1, 1], [10, 10, 10]
    calm = np.full_like(RATES, 0.01)
    wild = np.full_like(RATES, 100.0)
    assert _run(ts, px, sd, sh, rates=calm, strategy=2)[5] == 1  # tight quotes get hit
    assert _run(ts, px, sd, sh, rates=wild, strategy=2)[5] == 0  # wide quotes do not
    assert _run(ts, px, sd, sh, rates=calm, strategy=3, tau_stop_h=10.0)[8] == 0


def test_markouts_sign() -> None:
    ts = np.array([0, 10, 20], np.int64)
    fv = np.array([0.5, 0.6, 0.7])
    # We bought at 0.5 at t=0; 10 s later fair value is 0.6 -> +0.1 per share.
    m = markouts(
        np.array([0]),
        np.array([1], np.int8),
        np.array([0.5]),
        np.array([10.0]),
        ts,
        fv,
        1000,
        1.0,
        10,
    )
    assert m == pytest.approx(1.0)
    # Past the end, settlement (0) is used: selling at 0.5 earns 0.5 per share.
    m2 = markouts(
        np.array([15]),
        np.array([-1], np.int8),
        np.array([0.5]),
        np.array([2.0]),
        ts,
        fv,
        20,
        0.0,
        10,
    )
    assert m2 == pytest.approx(1.0)


def test_fair_value_path() -> None:
    fv = fair_value_path(
        np.array([0, 1, 2], np.int64),
        np.array([0.6, 0.4, 0.7]),
        np.array([1, -1, 1], np.int8),
        1800,
    )
    assert list(fv) == pytest.approx([0.6, 0.5, 0.55])


def test_at_touch_rule_also_fills_at_our_price() -> None:
    ts, px, sd, sh = [0, 1, 10], [0.51, 0.49, 0.52], [1, -1, 1], [50, 50, 50]
    assert _run(ts, px, sd, sh, kappa=0.0)[5] == 0  # trade AT our ask: pessimistic rule, no fill
    assert _run(ts, px, sd, sh, kappa=0.0, at_touch=True)[5] == 1  # optimistic rule: fill


def test_capped_ask_sells_below_fair_unless_pulled() -> None:
    # The market has locked in at 0.995 (a 0.001-tick market near the edge). Quotes are
    # capped at 0.99, so the ask sits below fair value and buyers take it.
    ts = [0, 1, 10, 11]
    px = [0.996, 0.994, 0.997, 0.998]
    sd = [1, -1, 1, 1]
    sh = [100, 100, 100, 100]
    *_, nf, cash, q, _ = _run(ts, px, sd, sh, kappa=0.0, settle=1.0)
    assert nf == 2 and q == -200
    assert cash == pytest.approx(200 * (0.99 - 1.0))  # a cent a share lost at settlement
    *_, nf, cash, q, _ = _run(ts, px, sd, sh, kappa=0.0, settle=1.0, pull_capped=True)
    assert nf == 0 and q == 0 and cash == 0
