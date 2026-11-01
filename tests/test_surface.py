"""The surface pipeline must recover a known volatility from simulated markets."""

import numpy as np
import polars as pl
import pytest

from pmmm.vol.surface import add_buckets, per_market_cell_sums, surface


def _simulated_grid(sigma: float, n_markets: int, n_slots: int, dt_h: float) -> pl.DataFrame:
    rng = np.random.default_rng(42)
    rows = []
    for m in range(n_markets):
        r = sigma * np.sqrt(dt_h) * rng.standard_normal(n_slots)
        rows.append(
            pl.DataFrame(
                {
                    "condition_id": [f"m{m}"] * n_slots,
                    "slot_ts": np.arange(n_slots) * 300,
                    "p0": np.full(n_slots, 0.55),
                    "tau_h": np.full(n_slots, 2.0),
                    "r_logit": r,
                    "r_p": r * 0.25,
                    "traded": np.ones(n_slots, dtype=bool),
                }
            )
        )
    return pl.concat(rows)


def test_surface_recovers_known_rate() -> None:
    dt_h = 1 / 12
    g = _simulated_grid(sigma=0.6, n_markets=200, n_slots=500, dt_h=dt_h)
    keys = ["p_bin", "tau_bin"]
    s = surface(per_market_cell_sums(add_buckets(g), keys), keys, dt_h=dt_h, n_boot=200)
    assert s.height == 1
    row = s.row(0, named=True)
    assert row["rv_rate"] == pytest.approx(0.36, rel=0.02)
    assert row["bv_rate"] == pytest.approx(0.36, rel=0.03)
    assert row["rv_lo"] < 0.36 < row["rv_hi"]
    assert row["jump_share"] < 0.05
    assert row["p_bin"] == 5  # 0.55 is in [0.5, 0.6)
    assert row["tau_bin"] == 3  # 2h is in [1h, 3h)


def test_bipower_is_not_fooled_by_stale_slots() -> None:
    """Half the slots have no trade (price carried forward). No jumps exist,
    so the jump share must stay near zero."""
    dt_h = 1 / 12
    g = _simulated_grid(sigma=0.6, n_markets=200, n_slots=1000, dt_h=dt_h)
    rng = np.random.default_rng(5)
    traded = rng.random(g.height) < 0.5
    # Carry prices forward through untraded slots: their move is 0 and is added
    # to the next traded slot's move, exactly as forward-filling does.
    r = g["r_logit"].to_numpy().copy()
    ids = g["condition_id"].to_numpy()
    carried = np.zeros_like(r)
    acc = 0.0
    for i in range(r.size):
        if i > 0 and ids[i] != ids[i - 1]:
            acc = 0.0
        acc += r[i]
        if traded[i]:
            carried[i], acc = acc, 0.0
    g = g.with_columns(
        pl.Series("r_logit", carried), pl.Series("r_p", carried * 0.25), pl.Series("traded", traded)
    )
    keys = ["p_bin", "tau_bin"]
    row = surface(per_market_cell_sums(add_buckets(g), keys), keys, dt_h=dt_h, n_boot=50).row(
        0, named=True
    )
    assert row["rv_rate"] == pytest.approx(0.36, rel=0.05)
    assert row["bv_rate"] == pytest.approx(0.36, rel=0.05)
    assert row["jump_share"] < 0.05
