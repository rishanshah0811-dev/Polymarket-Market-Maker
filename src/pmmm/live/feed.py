"""Polymarket's live market feed: connect, record, replay, and emit PMBook v1.

How this file works (plain English):
  * `PolymarketFeed.run()` opens Polymarket's public market WebSocket (no login
    or keys: market data only), subscribes to chosen tokens, sends "PING" every
    10 seconds as the docs require, and reconnects with growing waits if the
    connection drops.
  * Every raw message is **recorded** to gzip files (format in CONTRACT.md) so
    a session can be replayed later exactly as it happened.
  * `Normalizer` turns Polymarket's messages into PMBook v1 messages ("book"
    and "trade"), keeping one OrderBook per token.
  * `replay()` reads recorded files and produces the same PMBook messages,
    which is how the tests run with no internet.

We only use the "Yes" token of each market, so every price is the probability
of the event.
"""

from __future__ import annotations

import asyncio
import gzip
import json
import ssl
import time
from collections.abc import AsyncIterator, Iterable, Iterator
from pathlib import Path
from typing import Any

import certifi

from pmmm.live.book import OrderBook

WS_URL = "wss://ws-subscriptions-clob.polymarket.com/ws/market"


class Recorder:
    """Append raw frames to hourly gzip JSONL files: {"ts_recv_ns", "raw"}."""

    def __init__(self, folder: Path) -> None:
        self.folder = folder
        folder.mkdir(parents=True, exist_ok=True)
        self._hour = ""
        self._fh: Any = None

    def write(self, ts_recv_ns: int, raw: str) -> None:
        hour = time.strftime("%Y%m%d_%H", time.gmtime(ts_recv_ns / 1e9))
        if hour != self._hour:
            self.close()
            path = self.folder / f"pm_{hour}.jsonl.gz"
            self._fh = gzip.open(path, "at", encoding="utf-8")  # noqa: SIM115 (kept open across writes)
            self._hour = hour
        self._fh.write(json.dumps({"ts_recv_ns": ts_recv_ns, "raw": raw}) + "\n")

    def flush(self) -> None:
        if self._fh:
            self._fh.flush()

    def close(self) -> None:
        if self._fh:
            self._fh.close()
            self._fh = None


class Normalizer:
    """Polymarket frames -> PMBook v1 messages, for a fixed set of tokens."""

    def __init__(self, asset_ids: Iterable[str], ticks: dict[str, float] | None = None) -> None:
        ticks = ticks or {}
        self.books = {a: OrderBook(a, tick=ticks.get(a, 0.01)) for a in asset_ids}
        self.trade_seq: dict[str, int] = dict.fromkeys(self.books, 0)

    def handle(self, raw: str, ts_recv_ns: int) -> list[dict[str, Any]]:
        if raw in ("PONG", "PING", ""):
            return []
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            return []
        out: list[dict[str, Any]] = []
        for m in data if isinstance(data, list) else [data]:
            kind = m.get("event_type")
            ts_ms = int(m.get("timestamp") or 0)
            if kind == "book" and m.get("asset_id") in self.books:
                ob = self.books[m["asset_id"]]
                ob.apply_snapshot(m.get("bids", []), m.get("asks", []), ts_ms)
                out.append(ob.to_pmbook(ts_recv_ns, time.time_ns()))
            elif kind == "price_change":
                touched = set()
                for ch in m.get("price_changes", []):
                    a = ch.get("asset_id")
                    if a in self.books:
                        self.books[a].apply_change(
                            ch["side"], float(ch["price"]), float(ch["size"]), ts_ms
                        )
                        touched.add(a)
                for a in touched:
                    out.append(self.books[a].to_pmbook(ts_recv_ns, time.time_ns()))
            elif kind == "tick_size_change" and m.get("asset_id") in self.books:
                self.books[m["asset_id"]].tick = float(m["new_tick_size"])
            elif kind == "last_trade_price" and m.get("asset_id") in self.books:
                a = m["asset_id"]
                self.trade_seq[a] += 1
                out.append(
                    {
                        "v": 1,
                        "type": "trade",
                        "asset_id": a,
                        "seq": self.trade_seq[a],
                        "ts_exchange_ms": ts_ms,
                        "ts_recv_ns": ts_recv_ns,
                        "price": float(m["price"]),
                        "size": float(m["size"]),
                        "side": m["side"],
                    }
                )
        return out


def replay(files: Iterable[Path], asset_ids: Iterable[str]) -> Iterator[dict[str, Any]]:
    """Recorded raw frames -> the same PMBook messages the live run produced."""
    norm = Normalizer(asset_ids)
    for f in sorted(files):
        with gzip.open(f, "rt", encoding="utf-8") as fh:
            for line in fh:
                rec = json.loads(line)
                yield from norm.handle(rec["raw"], int(rec["ts_recv_ns"]))


class PolymarketFeed:
    def __init__(
        self,
        asset_ids: list[str],
        recorder: Recorder | None = None,
        ticks: dict[str, float] | None = None,
    ) -> None:
        self.asset_ids = asset_ids
        self.recorder = recorder
        self.norm = Normalizer(asset_ids, ticks)
        self.reconnects = 0

    async def run(self, stop_at: float) -> AsyncIterator[dict[str, Any]]:
        import websockets

        ctx = ssl.create_default_context(cafile=certifi.where())
        backoff = 1.0
        while time.time() < stop_at:
            try:
                async with websockets.connect(
                    WS_URL, ssl=ctx, ping_interval=None, max_size=None
                ) as ws:
                    await ws.send(json.dumps({"assets_ids": self.asset_ids, "type": "market"}))
                    yield {
                        "v": 1,
                        "type": "status",
                        "state": "connected",
                        "detail": "",
                        "ts_pub_ns": time.time_ns(),
                    }
                    backoff = 1.0
                    last_ping = time.time()
                    while time.time() < stop_at:
                        if time.time() - last_ping > 10:
                            await ws.send("PING")
                            last_ping = time.time()
                        try:
                            raw = await asyncio.wait_for(ws.recv(), timeout=5)
                        except TimeoutError:
                            continue
                        now = time.time_ns()
                        text = raw if isinstance(raw, str) else raw.decode()
                        if self.recorder:
                            self.recorder.write(now, text)
                        for msg in self.norm.handle(text, now):
                            yield msg
            except Exception as exc:  # any network error: wait, then reconnect
                self.reconnects += 1
                yield {
                    "v": 1,
                    "type": "status",
                    "state": "reconnecting",
                    "detail": repr(exc)[:200],
                    "ts_pub_ns": time.time_ns(),
                }
                await asyncio.sleep(backoff)
                backoff = min(backoff * 2, 60.0)
        if self.recorder:
            self.recorder.flush()  # the caller closes it; one recorder can span many runs
