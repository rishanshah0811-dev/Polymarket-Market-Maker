"""A live order book, and conversion to the PMBook v1 message format.

How this file works (plain English):
An order book is two lists: everyone's bids (buy prices, with sizes) and
asks (sell prices). Polymarket sends:
  * a full snapshot ("book") when we subscribe, and
  * small updates ("price_change"): "the size at price P on side S is now X"
    (X = 0 means that price level is now empty).
We keep a dictionary price -> size for each side, so each update is one
dictionary write. From it we read the best bid, best ask, the mid price, and
the "microprice": a mid tilted towards the side with *less* size, because
that side is more likely to be eaten through next.

`to_pmbook` turns the book into the PMBook v1 format from CONTRACT.md, which
is the same format the C++ engine outputs. That way the paper trader can't
tell which feed it's reading.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class OrderBook:
    asset_id: str
    tick: float = 0.01
    bids: dict[float, float] = field(default_factory=dict)
    asks: dict[float, float] = field(default_factory=dict)
    seq: int = 0
    ts_exchange_ms: int = 0

    def apply_snapshot(
        self, bids: list[dict[str, str]], asks: list[dict[str, str]], ts_ms: int
    ) -> None:
        self.bids = {float(x["price"]): float(x["size"]) for x in bids if float(x["size"]) > 0}
        self.asks = {float(x["price"]): float(x["size"]) for x in asks if float(x["size"]) > 0}
        self.ts_exchange_ms = ts_ms
        self.seq += 1

    def apply_change(self, side: str, price: float, size: float, ts_ms: int) -> None:
        book = self.bids if side == "BUY" else self.asks
        if size <= 0:
            book.pop(price, None)
        else:
            book[price] = size
        self.ts_exchange_ms = ts_ms
        self.seq += 1

    def best_bid(self) -> float | None:
        return max(self.bids) if self.bids else None

    def best_ask(self) -> float | None:
        return min(self.asks) if self.asks else None

    def mid(self) -> float | None:
        b, a = self.best_bid(), self.best_ask()
        if b is None or a is None or b >= a:
            return None
        return 0.5 * (b + a)

    def microprice(self) -> float | None:
        b, a = self.best_bid(), self.best_ask()
        if b is None or a is None or b >= a:
            return None
        qb, qa = self.bids[b], self.asks[a]
        return (a * qb + b * qa) / (qb + qa)

    def to_pmbook(self, ts_recv_ns: int, ts_pub_ns: int, depth: int = 10) -> dict[str, Any]:
        bids = sorted(self.bids.items(), key=lambda kv: -kv[0])[:depth]
        asks = sorted(self.asks.items(), key=lambda kv: kv[0])[:depth]
        return {
            "v": 1,
            "type": "book",
            "asset_id": self.asset_id,
            "seq": self.seq,
            "ts_exchange_ms": self.ts_exchange_ms,
            "ts_recv_ns": ts_recv_ns,
            "ts_pub_ns": ts_pub_ns,
            "tick": self.tick,
            "bids": [[p, s] for p, s in bids],
            "asks": [[p, s] for p, s in asks],
        }


def book_from_pmbook(msg: dict[str, Any]) -> OrderBook:
    """Rebuild a (top-of-book) OrderBook from a PMBook v1 'book' message."""
    ob = OrderBook(asset_id=msg["asset_id"], tick=float(msg.get("tick", 0.01)))
    ob.bids = {float(p): float(s) for p, s in msg["bids"]}
    ob.asks = {float(p): float(s) for p, s in msg["asks"]}
    ob.seq = int(msg["seq"])
    ob.ts_exchange_ms = int(msg["ts_exchange_ms"])
    return ob
