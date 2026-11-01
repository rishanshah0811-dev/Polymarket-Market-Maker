from pathlib import Path

import polars as pl

from pmmm.data.markets import MARKET_TYPES, build_market_table, classify_market_type
from pmmm.data.polymarket_v1 import load_files

SAMPLE = Path("data/sample/trades_2025_08_21_sample.parquet")


def _classify(slug: str, category: str, label1: str) -> str:
    df = pl.DataFrame({"s": [slug], "c": [category], "l": [label1]})
    return str(df.select(classify_market_type(pl.col("s"), pl.col("c"), pl.col("l"))).item())


def test_classification_rules() -> None:
    assert _classify("bitcoin-up-or-down-august-21-4pm-et", "Crypto", "Up") == "updown"
    assert _classify("btc-updown-15m-1765891800", "Price Action", "Up") == "updown"
    assert _classify("nba-lal-bos-2025-03-01", "Sports", "Lakers") == "game"
    assert _classify("chelsea-vs-arsenal-will-chelsea-win", "Sports", "Yes") == "game"
    assert _classify("will-x-resign-by-december-31", "Politics", "Yes") == "deadline"
    assert _classify("who-will-win-the-election", "Politics", "Yes") == "other"


def test_market_table_on_sample() -> None:
    trades = load_files([SAMPLE])
    m = build_market_table(trades)
    assert m.height == trades["condition_id"].n_unique()
    assert m["n_trades"].sum() == trades.height
    assert set(m["market_type"].unique().to_list()) <= set(MARKET_TYPES)
    assert (m["last_ts"] >= m["first_ts"]).all()
