from pathlib import Path

import polars as pl

from pmmm.data.polymarket_v1 import COLUMNS, clean_trades, load_files

SAMPLE = Path("data/sample/trades_2025_08_21_sample.parquet")


def test_sample_loads_with_expected_columns() -> None:
    df = load_files([SAMPLE])
    assert df.columns == COLUMNS
    assert df.height > 1000


def test_clean_trades_is_valid_and_sorted() -> None:
    df = clean_trades(load_files([SAMPLE]))
    assert df["p_event"].min() > 0  # type: ignore[operator]
    assert df["p_event"].max() < 1  # type: ignore[operator]
    assert set(df["D"].unique().to_list()) <= {1, -1}
    # Within each market, timestamps never go backwards.
    backwards = df.with_columns(
        (pl.col("ts").diff().over("condition_id") < 0).alias("bad")
    )["bad"].sum()
    assert backwards == 0
