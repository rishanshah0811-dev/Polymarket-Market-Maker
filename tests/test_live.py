"""Live components: order book maths, message normalisation, replay, paper fills."""

import gzip
import json
from pathlib import Path

import numpy as np
import pytest

from pmmm.live.book import OrderBook, book_from_pmbook
from pmmm.live.feed import Normalizer, Recorder, replay
from pmmm.live.paper import MarketState, Trader, on_book, on_trade
from pmmm.mm.backtest import Params

A = "yes-token"


def _snapshot() -> str:
    return json.dumps(
        {
            "event_type": "book",
            "asset_id": A,
            "timestamp": "1000",
            "bids": [{"price": "0.48", "size": "100"}, {"price": "0.47", "size": "50"}],
            "asks": [{"price": "0.52", "size": "300"}, {"price": "0.53", "size": "10"}],
        }
    )


def test_book_best_prices_mid_and_microprice() -> None:
    ob = OrderBook(A)
    ob.apply_snapshot([{"price": "0.48", "size": "100"}], [{"price": "0.52", "size": "300"}], 1)
    assert ob.best_bid() == 0.48 and ob.best_ask() == 0.52
    assert ob.mid() == pytest.approx(0.50)
    # More size on the ask -> price more likely to fall -> microprice below mid.
    assert ob.microprice() == pytest.approx((0.52 * 100 + 0.48 * 300) / 400)
    ob.apply_change("SELL", 0.52, 0, 2)  # best ask level removed
    assert ob.best_ask() is None and ob.mid() is None


def test_normalizer_and_pmbook_round_trip() -> None:
    n = Normalizer([A])
    msgs = n.handle(_snapshot(), 5)
    assert msgs[0]["type"] == "book" and msgs[0]["bids"][0] == [0.48, 100.0]
    change = json.dumps(
        {
            "event_type": "price_change",
            "timestamp": "1001",
            "price_changes": [
                {"asset_id": A, "price": "0.49", "size": "20", "side": "BUY"},
                {"asset_id": "other-token", "price": "0.10", "size": "5", "side": "BUY"},
            ],
        }
    )
    msgs = n.handle(change, 6)
    assert len(msgs) == 1 and msgs[0]["bids"][0] == [0.49, 20.0]
    ob = book_from_pmbook(msgs[0])
    assert ob.best_bid() == 0.49
    trade = json.dumps(
        {
            "event_type": "last_trade_price",
            "asset_id": A,
            "timestamp": "1002",
            "price": "0.53",
            "size": "7",
            "side": "BUY",
        }
    )
    t = n.handle(trade, 7)[0]
    assert t["type"] == "trade" and t["price"] == 0.53 and t["side"] == "BUY" and t["seq"] == 1
    assert n.handle("PONG", 8) == []


def test_record_and_replay_reproduce_messages(tmp_path: Path) -> None:
    rec = Recorder(tmp_path)
    frames = [
        _snapshot(),
        json.dumps(
            {
                "event_type": "last_trade_price",
                "asset_id": A,
                "timestamp": "2",
                "price": "0.5",
                "size": "1",
                "side": "SELL",
            }
        ),
    ]
    for i, f in enumerate(frames):
        rec.write(1_700_000_000_000_000_000 + i, f)
    rec.close()
    files = list(tmp_path.glob("pm_*.jsonl.gz"))
    assert len(files) == 1
    with gzip.open(files[0], "rt") as fh:
        assert set(json.loads(fh.readline())) == {"ts_recv_ns", "raw"}
    out = list(replay(files, [A]))
    assert [m["type"] for m in out] == ["book", "trade"]


def _market(params: Params) -> MarketState:
    return MarketState(
        asset_id=A,
        slug="x",
        kind="other",
        end_ts=1e12,
        rates=np.full((10, 9), 0.01),
        var_const=0.01,
        traders={"t": Trader(params)},
    )


def test_paper_fill_respects_latency_and_post_only() -> None:
    m = _market(Params(strategy=0, half_spread=0.10, kappa=0.0, latency_s=5))
    on_book(m, 0.48, 0.52, 0.50, 0.50, 0.01, now=0.0)
    tr = m.traders["t"]
    assert tr.live_bid is None  # quote not live until 5 s have passed
    on_trade(m, 0.70, 50, "BUY", now=3.0)
    assert tr.fills == 0
    on_trade(m, 0.70, 50, "BUY", now=6.0)  # quote now live at ask 0.60
    assert tr.fills == 1 and tr.q == -50 and tr.cash == pytest.approx(50 * 0.60)


def test_post_only_never_crosses_the_book() -> None:
    # Huge inventory lean would push the bid above the best ask; it must be clamped.
    m = _market(Params(strategy=0, half_spread=0.01, kappa=50.0, latency_s=0))
    tr = m.traders["t"]
    tr.q = -400.0
    on_book(m, 0.48, 0.52, 0.50, 0.50, 0.01, now=0.0)
    assert tr.live_bid is not None and tr.live_bid <= 0.51


def test_pull_capped_drops_the_ask_when_the_book_is_above_the_cap() -> None:
    for pull, expect_ask in ((False, True), (True, False)):
        m = _market(Params(strategy=0, half_spread=0.02, kappa=0.0, latency_s=0, pull_capped=pull))
        on_book(m, 0.994, 0.996, 0.995, 0.995, 0.001, now=0.0)
        tr = m.traders["t"]
        assert (tr.live_ask is not None) == expect_ask
        on_trade(m, 0.997, 100, "BUY", now=1.0)
        assert tr.fills == (1 if expect_ask else 0)


def test_live_filter_skips_football_matches() -> None:
    import sys

    sys.path.insert(0, "scripts")
    import run_m6_live as m6

    assert m6.kind_of("ucl-por-nap-2026-11-04-por", ["Yes", "No"]) is None
    assert m6.kind_of("will-the-democrats-win-the-texas-senate-race-in-2026", ["Yes", "No"])
    assert m6.kind_of("btc-updown-15m-1793601900", ["Up", "Down"]) == "updown"
