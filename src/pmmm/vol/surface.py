"""The volatility surface: how jumpy prices are, by price level and time left.

How this file works (plain English):
We drop every 5-minute price change into a "cell" of a table. Rows are the
price at the start of the slot (0.03-0.10, 0.10-0.20, ...), columns are the
time left until resolution (5-15 min, 15-30 min, ..., 10-30 days). In each cell we compute:

  * rv_rate  - total variance per hour (log-odds units)
  * bv_rate  - smooth (non-jump) variance per hour
    Bipower needs two *real* neighbouring moves. When nobody trades, a slot's
    change is exactly 0 (the price is carried forward), which would wrongly
    zero out the products and make everything look like jumps. So bipower uses
    "refresh" moves only: the change from one traded slot to the next, scaled by
    the time between them:  bv = (pi/2) * sum(|r_i||r_i-1|) / sum(sqrt(gap_i * gap_i-1)).
  * jump_share = 1 - bv/rv
  * the same in probability units (rv_p_rate, bv_p_rate)
  * a 95% confidence interval for rv_rate from a *cluster bootstrap*: we
    resample whole markets (not single slots), because slots in the same market
    are related. That gives honest error bars.
"""

from __future__ import annotations

import numpy as np
import polars as pl

from pmmm.vol.estimators import MU1_SQ_INV

P_EDGES = [0.03, 0.10, 0.20, 0.30, 0.40, 0.50, 0.60, 0.70, 0.80, 0.90, 0.97]
TAU_EDGES_H = [5 / 60, 0.25, 0.5, 1, 3, 12, 24, 72, 240, 720]
TAU_LABELS = ["5-15m", "15-30m", "30-60m", "1-3h", "3-12h", "12-24h", "1-3d", "3-10d", "10-30d"]


def _bucket(col: str, edges: list[float]) -> pl.Expr:
    """Index of the bucket [edges[i], edges[i+1]) or null if outside."""
    expr = pl.lit(None, dtype=pl.Int32)
    for i in range(len(edges) - 1, 0, -1):
        expr = (
            pl.when((pl.col(col) >= edges[i - 1]) & (pl.col(col) < edges[i]))
            .then(pl.lit(i - 1, dtype=pl.Int32))
            .otherwise(expr)
        )
    return expr


def add_buckets(grid: pl.DataFrame) -> pl.DataFrame:
    """Add bipower terms from refresh moves (traded slots only), then bucket."""
    grid = grid.sort("condition_id", "slot_ts")
    refresh = (
        grid.filter(pl.col("traded"))
        .with_columns((pl.col("slot_ts").diff().over("condition_id") / 3600).alias("gap_h"))
        .with_columns(
            (pl.col("r_logit").abs() * pl.col("r_logit").abs().shift(1).over("condition_id")).alias(
                "bp_logit"
            ),
            (pl.col("r_p").abs() * pl.col("r_p").abs().shift(1).over("condition_id")).alias("bp_p"),
            (pl.col("gap_h") * pl.col("gap_h").shift(1).over("condition_id"))
            .sqrt()
            .alias("bp_time_h"),
        )
        .filter(pl.col("bp_time_h").is_not_null())
        .select("condition_id", "slot_ts", "bp_logit", "bp_p", "bp_time_h")
    )
    return (
        grid.join(refresh, on=["condition_id", "slot_ts"], how="left", maintain_order="left")
        .with_columns(pl.col("bp_logit", "bp_p", "bp_time_h").fill_null(0.0))
        .with_columns(
            _bucket("p0", P_EDGES).alias("p_bin"),
            _bucket("tau_h", TAU_EDGES_H).alias("tau_bin"),
        )
        .filter(pl.col("p_bin").is_not_null() & pl.col("tau_bin").is_not_null())
    )


def per_market_cell_sums(bucketed: pl.DataFrame, keys: list[str]) -> pl.DataFrame:
    """Sums per (cell, market): the building blocks for rates and the bootstrap."""
    return (
        bucketed.group_by([*keys, "condition_id"])
        .agg(
            pl.len().alias("n"),
            (pl.col("r_logit") ** 2).sum().alias("ss_logit"),
            pl.col("bp_logit").sum().alias("bp_logit"),
            (pl.col("r_p") ** 2).sum().alias("ss_p"),
            pl.col("bp_p").sum().alias("bp_p"),
            pl.col("bp_time_h").sum().alias("bp_time_h"),
            pl.col("traded").mean().alias("traded_share"),
        )
        .sort([*keys, "condition_id"])
    )  # fixed order -> identical results on every run


def _bootstrap_ratio_ci(
    num: np.ndarray, den: np.ndarray, rng: np.random.Generator, b: int = 300
) -> tuple[float, float]:
    """95% CI of sum(num)/sum(den), resampling markets with replacement."""
    k = num.size
    if k < 2:
        return (float("nan"), float("nan"))
    w = rng.multinomial(k, np.full(k, 1.0 / k), size=b)
    ratios = (w @ num) / (w @ den)
    lo, hi = np.percentile(ratios, [2.5, 97.5])
    return (float(lo), float(hi))


def surface(
    sums: pl.DataFrame, keys: list[str], dt_h: float, seed: int = 0, n_boot: int = 300
) -> pl.DataFrame:
    """Turn per-market sums into one row per cell, with rates and a bootstrap CI."""
    rng = np.random.default_rng(seed)
    rows = []
    for key_vals, g in sums.group_by(keys, maintain_order=True):
        n = g["n"].to_numpy().astype(np.float64)
        ss = g["ss_logit"].to_numpy()
        total_h = n.sum() * dt_h
        rv = ss.sum() / total_h
        bp_time = float(g["bp_time_h"].to_numpy().sum())
        bv = (
            MU1_SQ_INV * float(g["bp_logit"].to_numpy().sum()) / bp_time
            if bp_time > 0
            else float("nan")
        )
        lo, hi = _bootstrap_ratio_ci(ss, n * dt_h, rng, n_boot)
        rows.append(
            {
                **dict(zip(keys, key_vals, strict=True)),
                "markets": g.height,
                "slots": int(n.sum()),
                "rv_rate": rv,
                "rv_lo": lo,
                "rv_hi": hi,
                "bv_rate": bv,
                "jump_share": float(min(1.0, max(0.0, 1 - bv / rv)))
                if rv > 0 and bp_time > 0
                else float("nan"),
                "rv_p_rate": float(g["ss_p"].to_numpy().sum()) / total_h,
                "bv_p_rate": MU1_SQ_INV * float(g["bp_p"].to_numpy().sum()) / bp_time
                if bp_time > 0
                else float("nan"),
                "traded_share": float((g["traded_share"].to_numpy() * n).sum() / n.sum()),
            }
        )
    return pl.DataFrame(rows).sort(keys)
