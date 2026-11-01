"""One row per market: what it is, how much it traded, and how it ended.

How this file works (plain English):
The trade file has one row per trade. For most questions we first need a
summary per market ("condition_id"): its category, how many trades, when it
opened and closed, whether "Yes" won, and what *kind* of market it is.

Market kinds matter because they get their news in different ways:
  * updown   - short crypto "Will BTC be up or down at 4pm?" markets. They resolve
               at a known clock time, so information arrives steadily.
               Two name formats: "bitcoin-up-or-down-..." and, from autumn 2025,
               "btc-updown-15m-..." (15-minute markets). The second format was
               missed in the pre-registered hold-out test; see results/m5_findings.md.
  * game     - sports matches ("Lakers vs Celtics"). Also a known end time, but
               news comes in bursts (goals, points), so jumps should be common.
  * deadline - "Will X happen by <date>?" These can resolve early the moment X
               happens, so a sudden jump to 1.00 can come at any time.
  * other    - everything else.
The rules below are simple and readable on purpose; tests pin them down.
"""

from __future__ import annotations

import polars as pl

from pmmm.data.polymarket_v1 import time_order

MARKET_TYPES = ("updown", "game", "deadline", "other")


def classify_market_type(slug: pl.Expr, category: pl.Expr, label1: pl.Expr) -> pl.Expr:
    """Rule-based market kind from the slug, category and outcome-1 label."""
    is_yes_no = label1.is_in(["Yes", "No"])
    return (
        pl.when(slug.str.contains("up-or-down") | slug.str.contains("-updown-"))
        .then(pl.lit("updown"))
        .when((category == "Sports") & (~is_yes_no | slug.str.contains("-vs-")))
        .then(pl.lit("game"))
        .when(is_yes_no & slug.str.contains(r"(^|-)(by|before)-"))
        .then(pl.lit("deadline"))
        .otherwise(pl.lit("other"))
    )


def build_market_table(trades: pl.LazyFrame | pl.DataFrame) -> pl.DataFrame:
    """Summarise trades (Polymarket-v1 columns) into one row per market."""
    lf = trades.lazy()
    order = time_order(lf)
    label1 = (
        lf.filter(pl.col("outcome_seq") == 1)
        .group_by("condition_id")
        .agg(pl.col("outcome_label").first().alias("label1"))
    )
    summary = lf.group_by("condition_id").agg(
        pl.col("category_refined").first().alias("category"),
        pl.col("market_slug").first().alias("slug"),
        pl.len().alias("n_trades"),
        pl.col("usdc_amount").sum().alias("volume_usdc"),
        pl.col("block_timestamp").min().alias("first_ts"),
        pl.col("block_timestamp").max().alias("last_ts"),
        pl.col("close_at").first().dt.epoch("s").alias("close_ts"),
        pl.col("opens_at").first().dt.epoch("s").alias("open_ts"),
        pl.col("winning_outcome_label").drop_nulls().first().alias("winner"),
        pl.col("p_event").sort_by(order).last().alias("last_p"),
    )
    out = summary.join(label1, on="condition_id", how="left").with_columns(
        classify_market_type(pl.col("slug"), pl.col("category"), pl.col("label1")).alias(
            "market_type"
        ),
        pl.when(pl.col("winner").is_null())
        .then(None)
        .otherwise(pl.col("winner") == pl.col("label1"))
        .alias("resolved_yes"),
        ((pl.col("last_ts") - pl.col("first_ts")) / 3600).alias("life_hours"),
    )
    return out.collect().sort("n_trades", descending=True)
