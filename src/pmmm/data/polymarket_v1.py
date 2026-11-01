"""Loading the public Polymarket-v1 trade dataset.

How this file works (plain English):
Qin & Yang (2026) published every Polymarket v1 trade from Nov 2022 to Apr 2026
on Hugging Face (dataset "TimeSeventeen/Polymarket-v1", licence CC-BY-4.0).
We use the cleaned `daily_aligned/` layer: one Parquet file per day, standard
yes/no markets only, with bot "relayer" records already removed.

Two columns matter most:
  * `p_event`: the trade price expressed as the probability of the market's
    reference outcome (so trades of the "Yes" and "No" tokens line up on one axis).
  * `D`: who was aggressive. +1 = the taker bought the event, -1 = sold it.
    This comes from the blockchain itself, so it is the true answer, not a guess.

Files are downloaded once and cached under data/hf_cache/.
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import date, timedelta
from pathlib import Path

import polars as pl

REPO_ID = "TimeSeventeen/Polymarket-v1"
CACHE_DIR = Path("data/hf_cache")

# The columns we actually use; loading fewer columns is faster and lighter.
COLUMNS = [
    "condition_id",
    "asset_id",
    "block_timestamp",
    "p_event",
    "D",
    "usdc_amount",
    "fee_usdc",
    "category_refined",
    "outcome_seq",
    "outcome_label",
    "winning_outcome_label",
    "resolution_status",
    "opens_at",
    "close_at",
    "resolved_at",
    "market_slug",
]


STUDY_GLOB = (
    "data/hf_cache/datasets--TimeSeventeen--Polymarket-v1/snapshots/*/daily_aligned/2025_0*.parquet"
)


def scan_trades(glob: str = STUDY_GLOB) -> pl.LazyFrame:
    """Lazily scan trade files, numbering rows in file order as `row`.

    Many trades share the same block timestamp (one block every ~2 s). Sorting by
    time alone would put those ties in a random order, so results could change
    between runs. `row` keeps the original on-chain order as a tie-breaker.
    """
    return pl.scan_parquet(glob).select(COLUMNS).with_row_index("row")


def time_order(frame: pl.LazyFrame | pl.DataFrame) -> list[str]:
    """Columns to sort trades by: time, then file order when available."""
    names = frame.collect_schema().names()
    return ["block_timestamp", "row"] if "row" in names else ["block_timestamp"]


def day_filename(d: date) -> str:
    return f"daily_aligned/{d:%Y_%m_%d}.parquet"


def download_day(d: date, cache_dir: Path = CACHE_DIR) -> Path | None:
    """Download one day's file (cached). Returns None if that day has no file."""
    from huggingface_hub import hf_hub_download
    from huggingface_hub.errors import EntryNotFoundError

    try:
        path = hf_hub_download(
            REPO_ID, day_filename(d), repo_type="dataset", cache_dir=str(cache_dir)
        )
    except EntryNotFoundError:
        return None
    return Path(path)


def date_range(start: date, end: date) -> Iterable[date]:
    d = start
    while d <= end:
        yield d
        d += timedelta(days=1)


def load_files(paths: Iterable[Path]) -> pl.DataFrame:
    """Read and stack day files, keeping only the columns we need."""
    frames = [pl.read_parquet(p, columns=COLUMNS) for p in paths]
    if not frames:
        raise ValueError("no files to load")
    return pl.concat(frames, how="vertical_relaxed")


def load_days(start: date, end: date, cache_dir: Path = CACHE_DIR) -> pl.DataFrame:
    """Download (if needed) and load every available day in [start, end]."""
    paths = [p for d in date_range(start, end) if (p := download_day(d, cache_dir))]
    return load_files(paths)


def clean_trades(df: pl.DataFrame) -> pl.DataFrame:
    """Basic hygiene: valid prices, valid direction, sorted by market then time."""
    return (
        df.filter(
            pl.col("p_event").is_between(0.0, 1.0, closed="none")
            & pl.col("D").is_in([1, -1])
            & (pl.col("usdc_amount") > 0)
        )
        .with_columns(pl.col("block_timestamp").alias("ts"))
        .sort(["condition_id", "ts"])
    )
