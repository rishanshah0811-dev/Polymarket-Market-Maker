"""Milestone 2: first look at the study-period data (Jan-Sep 2025).

Produces:
  results/m2_summary_by_type.csv   one row per market kind
  results/m2_*.png                 charts
  data/derived/markets_study.parquet  the market table (not committed; rebuilt by this script)

Run:  uv run python scripts/explore_m2.py
"""

from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import polars as pl

from pmmm.data.markets import MARKET_TYPES, build_market_table
from pmmm.data.polymarket_v1 import COLUMNS

GLOB = (
    "data/hf_cache/datasets--TimeSeventeen--Polymarket-v1/snapshots/*/daily_aligned/2025_0*.parquet"
)
RES = Path("results")
DERIVED = Path("data/derived")
MIN_TRADES = 200  # markets with fewer trades are too thin to measure volatility


def main() -> None:
    RES.mkdir(exist_ok=True)
    DERIVED.mkdir(parents=True, exist_ok=True)
    lf = pl.scan_parquet(GLOB).select(COLUMNS)

    markets = build_market_table(lf)
    markets.write_parquet(DERIVED / "markets_study.parquet")

    summary = (
        markets.group_by("market_type")
        .agg(
            pl.len().alias("markets"),
            pl.col("n_trades").sum().alias("trades"),
            (pl.col("volume_usdc").sum() / 1e6).round(1).alias("volume_musd"),
            pl.col("n_trades").median().alias("median_trades"),
            pl.col("life_hours").median().round(1).alias("median_life_h"),
            (pl.col("n_trades") >= MIN_TRADES).sum().alias(f"markets_ge_{MIN_TRADES}_trades"),
            pl.col("resolved_yes").mean().round(3).alias("share_resolved_yes"),
            (pl.col("last_ts") > pl.col("close_ts"))
            .mean()
            .round(3)
            .alias("share_trading_after_close"),
        )
        .sort("trades", descending=True)
    )
    summary.write_csv(RES / "m2_summary_by_type.csv")
    with pl.Config(tbl_cols=-1, tbl_width_chars=200):
        print(summary)

    # Chart 1: how many trades do markets get?
    fig, ax = plt.subplots(figsize=(7, 4))
    bins = np.logspace(0, 6, 40)
    for t in MARKET_TYPES:
        x = markets.filter(pl.col("market_type") == t)["n_trades"].to_numpy()
        ax.hist(x, bins=bins, histtype="step", linewidth=1.5, label=f"{t} ({len(x):,})")
    ax.set_xscale("log")
    ax.axvline(MIN_TRADES, color="grey", linestyle="--", linewidth=1)
    ax.set_xlabel("trades per market (log scale)")
    ax.set_ylabel("number of markets")
    ax.set_title("Most markets are thin; a few are very busy")
    ax.legend()
    fig.tight_layout()
    fig.savefig(RES / "m2_trades_per_market.png", dpi=150)

    # Chart 2: where do trades happen on the probability scale, and how close to the end?
    busy = markets.filter(pl.col("n_trades") >= MIN_TRADES).select(
        "condition_id", "market_type", "last_ts"
    )
    trades = (
        lf.select("condition_id", "block_timestamp", "p_event")
        .join(busy.lazy(), on="condition_id")
        .with_columns(((pl.col("last_ts") - pl.col("block_timestamp")) / 3600).alias("h_to_end"))
        .collect()
    )
    fig, axes = plt.subplots(1, 2, figsize=(11, 4))
    for t in MARKET_TYPES:
        sub = trades.filter(pl.col("market_type") == t)
        axes[0].hist(sub["p_event"].to_numpy(), bins=50, histtype="step", density=True, label=t)
        h = sub["h_to_end"].to_numpy()
        axes[1].hist(
            np.log10(np.clip(h, 1 / 60, None)), bins=60, histtype="step", density=True, label=t
        )
    axes[0].set_xlabel("trade price (probability of the event)")
    axes[0].set_title("Trade prices")
    axes[1].set_xlabel("hours before the market's last trade (log10; 0 = 1h, 1 = 10h, 2 = 100h)")
    axes[1].set_title("When trades happen")
    for a in axes:
        a.set_ylabel("share of trades (density)")
        a.legend()
    fig.tight_layout()
    fig.savefig(RES / "m2_price_and_timing.png", dpi=150)
    print(
        f"busy markets (>= {MIN_TRADES} trades): {busy.height:,}; their trades: {trades.height:,}"
    )


if __name__ == "__main__":
    main()
