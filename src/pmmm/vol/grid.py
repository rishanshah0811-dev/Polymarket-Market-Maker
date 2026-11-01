"""From irregular trades to evenly spaced price moves.

How this file works (plain English):
Trades arrive at random moments, but volatility estimators want price changes
over equal time slices. So we:

1. Find each market's **effective resolution time** T*: the first moment after
   which every trade is on the winning side beyond 0.98 (or below 0.02). After
   T* the answer is basically known, so we stop measuring there.
2. Lay a clock grid (e.g. every 5 minutes) over each market's life up to T.
3. In each slot, take the last traded price. If nobody traded, carry the
   previous price forward (the "previous-tick" method).
4. Compute each slot's change in log-odds and in probability, and record
   the time left until T (called tau) and the price at the start of the slot.
"""

from __future__ import annotations

import polars as pl

from pmmm.core.prob import DEFAULT_EPS
from pmmm.data.polymarket_v1 import time_order

LOCK = 0.98  # price beyond which we treat the answer as known


def effective_resolution(trades: pl.LazyFrame | pl.DataFrame, lock: float = LOCK) -> pl.DataFrame:
    """One row per market: condition_id, t_star (epoch s), winner_side (+1 Yes / -1 No).

    The winning side is the side of the final trade. Markets whose final trade is not
    beyond the lock level get no T* and are left out.
    """
    order = time_order(trades)
    lf = trades.lazy().select("condition_id", "p_event", *order)
    last = lf.group_by("condition_id").agg(pl.col("p_event").sort_by(order).last().alias("last_p"))
    side = last.with_columns(
        pl.when(pl.col("last_p") >= lock)
        .then(1)
        .when(pl.col("last_p") <= 1 - lock)
        .then(-1)
        .otherwise(None)
        .alias("winner_side")
    ).filter(pl.col("winner_side").is_not_null())
    flagged = lf.join(side.select("condition_id", "winner_side"), on="condition_id").with_columns(
        pl.when(pl.col("winner_side") == 1)
        .then(pl.col("p_event") >= lock)
        .otherwise(pl.col("p_event") <= 1 - lock)
        .alias("locked")
    )
    last_unlocked = (
        flagged.filter(~pl.col("locked"))
        .group_by("condition_id")
        .agg(pl.col("block_timestamp").max().alias("last_unlocked_ts"))
    )
    return (
        flagged.join(last_unlocked, on="condition_id", how="left")
        .filter(
            pl.col("locked")
            & (
                pl.col("last_unlocked_ts").is_null()
                | (pl.col("block_timestamp") > pl.col("last_unlocked_ts"))
            )
        )
        .group_by("condition_id")
        .agg(
            pl.col("block_timestamp").min().alias("t_star"),
            pl.col("winner_side").first(),
        )
        .collect()
    )


def build_grid(
    trades: pl.LazyFrame | pl.DataFrame,
    ends: pl.DataFrame,
    dt_s: int = 300,
    max_tau_s: int = 30 * 86_400,
    eps: float = DEFAULT_EPS,
) -> pl.DataFrame:
    """Evenly spaced moves per market.

    `ends` must have columns condition_id and t_end (epoch s): the resolution time T to
    measure towards. Returns one row per slot with:
      condition_id, slot_ts (start of slot), p0 (price at start), tau_h (hours from
      slot start to T), r_logit, r_p (change over the slot), traded (any trade in slot).
    """
    order = time_order(trades)
    lf = trades.lazy().select("condition_id", "p_event", *order)
    lf = lf.join(ends.lazy().select("condition_id", "t_end"), on="condition_id").filter(
        (pl.col("block_timestamp") < pl.col("t_end"))
        & (pl.col("block_timestamp") >= pl.col("t_end") - max_tau_s)
    )
    per_slot = (
        lf.with_columns((pl.col("block_timestamp") // dt_s).alias("slot"))
        .group_by("condition_id", "slot")
        .agg(pl.col("p_event").sort_by(order).last().alias("p_last"))
    )
    span = (
        per_slot.group_by("condition_id")
        .agg(pl.col("slot").min().alias("s0"))
        .join(ends.lazy().select("condition_id", "t_end"), on="condition_id")
    )
    grid = (
        span.with_columns(
            pl.int_ranges(pl.col("s0"), (pl.col("t_end") - 1) // dt_s + 1).alias("slot")
        )
        .explode("slot")
        .select("condition_id", "slot", "t_end")
        .join(per_slot, on=["condition_id", "slot"], how="left")
        .sort("condition_id", "slot")
        .with_columns(
            pl.col("p_last").is_not_null().alias("traded"),
            pl.col("p_last").forward_fill().over("condition_id").alias("p"),
        )
        .with_columns(pl.col("p").clip(eps, 1 - eps).alias("p"))
        .with_columns((pl.col("p") / (1 - pl.col("p"))).log().alias("x"))
        .with_columns(
            pl.col("p").shift(1).over("condition_id").alias("p0"),
            (pl.col("x") - pl.col("x").shift(1).over("condition_id")).alias("r_logit"),
            (pl.col("p") - pl.col("p").shift(1).over("condition_id")).alias("r_p"),
            ((pl.col("t_end") - (pl.col("slot") - 1) * dt_s) / 3600).alias("tau_h"),
            ((pl.col("slot") - 1) * dt_s).alias("slot_ts"),
        )
        .filter(pl.col("r_logit").is_not_null())
        .select("condition_id", "slot_ts", "p0", "tau_h", "r_logit", "r_p", "traded")
    )
    return grid.collect()
