"""Milestone 6: live paper trading on Polymarket's real order book.

No orders are sent and no account or keys are used. This only reads public
market data and simulates what the strategies would have done.

What it does:
  * every 20 minutes, picks liquid yes/no markets resolving within 3 days
    (plus busy short crypto up/down markets), and keeps markets it already follows;
  * runs 4 strategies x 2 fill rules on every market, with settings frozen from milestone 4;
  * records every raw feed message (data/live/<session>/) so the session can be replayed;
  * settles markets at $1/$0 once Polymarket reports them resolved;
  * writes P&L snapshots every 5 minutes to results/m6_live/<session>/.

Usage:
  uv run python scripts/run_m6_live.py --hours 24          # live session
  uv run python scripts/run_m6_live.py --replay <session>  # rerun a recorded session offline
"""

from __future__ import annotations

import argparse
import asyncio
import csv
import json
import re
import ssl
import time
import urllib.parse
import urllib.request
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import certifi
import numpy as np

from pmmm.live.book import book_from_pmbook
from pmmm.live.feed import PolymarketFeed, Recorder, replay
from pmmm.live.paper import MarketState, make_traders, on_book, on_trade
from pmmm.mm.backtest import Params

GAMMA = "https://gamma-api.polymarket.com/markets"
SURFACE_FILE = Path("results/m6_surface_tables.json")
SEGMENT_S = 20 * 60
SNAPSHOT_S = 5 * 60
MAX_MARKETS = 30
QUOTA = {"updown": 8, "deadline": 8, "other": 14}  # keep the market mix varied
MIN_VOLUME = {"updown": 50.0, "deadline": 2000.0, "other": 2000.0}  # 24h volume, USD
CTX = ssl.create_default_context(cafile=certifi.where())
EXCLUDE = re.compile(r"(-vs-|spread|total|exact-score|game\d|-ou-|o-u|handicap|map-\d)")
# Match markets like "ucl-por-nap-2026-11-04-por" (league-team-team-date-team): Yes/No,
# so they passed EXCLUDE in the 4 Nov session, but they're games. Added after milestone 6.
SPORTS = re.compile(r"^[a-z0-9]{2,5}-[a-z0-9]{2,4}-[a-z0-9]{2,4}-\d{4}-\d{2}-\d{2}")


# ------------------------------------------------------------------ inputs
def export_surface() -> dict[str, Any]:
    """Freeze the milestone 4 surface (fit on Jan-Jun 2025) into a small JSON file."""
    if SURFACE_FILE.exists():
        return json.loads(SURFACE_FILE.read_text())
    import run_m4_backtest as m4

    from pmmm.data.polymarket_v1 import scan_trades

    study = m4.universe()
    tables, consts = m4.fit_surface(scan_trades(m4.GLOB), study.filter(study["split"] == "fit"))
    out = {"tables": {k: v.tolist() for k, v in tables.items()}, "consts": consts}
    SURFACE_FILE.write_text(json.dumps(out))
    return out


def frozen() -> dict[str, dict[int, Params]]:
    import run_m5_holdout as m5

    return {tag: m5.frozen_params(tag) for tag in ("through", "touch")}


def gamma(params: dict[str, Any]) -> list[dict[str, Any]]:
    url = GAMMA + "?" + urllib.parse.urlencode(params)
    with urllib.request.urlopen(url, context=CTX, timeout=20) as r:  # noqa: S310 (fixed https host)
        data: list[dict[str, Any]] = json.loads(r.read())
    return data


def kind_of(slug: str, outcomes: list[str]) -> str | None:
    """Same market kinds as the research; None = skip (games and sports props)."""
    if "up-or-down" in slug or "-updown-" in slug:
        return "updown"
    if outcomes != ["Yes", "No"] or EXCLUDE.search(slug) or SPORTS.match(slug):
        return None
    if re.search(r"(^|-)(by|before)-", slug):
        return "deadline"
    return "other"


def select_markets(now: datetime) -> list[dict[str, Any]]:
    iso = lambda d: d.strftime("%Y-%m-%dT%H:%M:%SZ")  # noqa: E731
    base = {"active": "true", "closed": "false", "limit": 100}
    pool: list[dict[str, Any]] = []
    for off in (0, 100, 200):
        pool += gamma(
            {
                **base,
                "offset": off,
                "order": "volume24hr",
                "ascending": "false",
                "end_date_min": iso(now + timedelta(minutes=30)),
                "end_date_max": iso(now + timedelta(days=3)),
            }
        )
    pool += gamma(
        {
            **base,
            "order": "endDate",
            "ascending": "true",
            "end_date_min": iso(now + timedelta(minutes=10)),
            "end_date_max": iso(now + timedelta(hours=2)),
        }
    )
    picked: dict[str, dict[str, Any]] = {}
    for m in sorted(pool, key=lambda m: -float(m.get("volume24hr") or 0)):
        if not (m.get("enableOrderBook") and m.get("acceptingOrders")) or not m.get("clobTokenIds"):
            continue
        outcomes = json.loads(m.get("outcomes") or "[]")
        kind = kind_of(m["slug"], outcomes)
        if kind is None or float(m.get("volume24hr") or 0) < MIN_VOLUME[kind]:
            continue
        token = json.loads(m["clobTokenIds"])[0]
        picked.setdefault(
            token,
            {
                "asset_id": token,
                "slug": m["slug"],
                "kind": kind,
                "end_ts": datetime.fromisoformat(m["endDate"].replace("Z", "+00:00")).timestamp(),
                "tick": float(m.get("orderPriceMinTickSize") or 0.01),
                "volume24hr": float(m.get("volume24hr") or 0),
            },
        )
    return list(picked.values())


def resolution(slug: str) -> float | None:
    """Payout of the first outcome ($1 or $0) once resolved, else None."""
    try:
        d = gamma({"slug": slug, "closed": "true"})
    except Exception:  # noqa: BLE001 (network hiccup: try again next segment)
        return None
    if not d or d[0].get("umaResolutionStatus") != "resolved":
        return None
    return float(json.loads(d[0]["outcomePrices"])[0])


# ------------------------------------------------------------------ state
class Session:
    def __init__(self, sid: str, surface: dict[str, Any], params: dict[str, dict[int, Params]]):
        self.sid = sid
        self.surface = surface
        self.params = params
        self.markets: dict[str, MarketState] = {}
        self.meta: dict[str, dict[str, Any]] = {}
        self.out = Path("results/m6_live") / sid
        self.out.mkdir(parents=True, exist_ok=True)
        self.last_snap = 0.0
        self.counts = {"book": 0, "trade": 0, "reconnects": 0}

    def add(self, info: dict[str, Any]) -> None:
        a = info["asset_id"]
        if a in self.markets:
            return
        self.meta[a] = info
        self.markets[a] = MarketState(
            asset_id=a,
            slug=info["slug"],
            kind=info["kind"],
            end_ts=info["end_ts"],
            rates=np.array(self.surface["tables"][info["kind"]]),
            var_const=float(self.surface["consts"][info["kind"]]),
            traders=make_traders(self.params),
            tick=info["tick"],
        )

    def handle(self, msg: dict[str, Any], now: float) -> None:
        m = self.markets.get(msg.get("asset_id", ""))
        if msg["type"] == "status":
            if msg["state"] == "reconnecting":
                self.counts["reconnects"] += 1
            return
        if m is None or m.settled is not None:
            return
        if msg["type"] == "book":
            self.counts["book"] += 1
            ob = book_from_pmbook(msg)
            on_book(m, ob.best_bid(), ob.best_ask(), ob.microprice(), ob.mid(), ob.tick, now)
        elif msg["type"] == "trade":
            self.counts["trade"] += 1
            on_trade(m, float(msg["price"]), float(msg["size"]), msg["side"], now)

    def settle_due(self, now: float, offline: bool = False) -> None:
        for m in self.markets.values():
            if m.settled is None and now > m.end_ts and not offline:
                m.settled = resolution(m.slug)

    def active_assets(self, now: float) -> list[str]:
        return [a for a, m in self.markets.items() if m.settled is None and m.end_ts > now - 3600]

    def snapshot(self, now: float, final: bool = False) -> list[dict[str, Any]]:
        rows: dict[str, dict[str, Any]] = {}
        for m in self.markets.values():
            mark = m.settled if m.settled is not None else m.mid
            for key, tr in m.traders.items():
                r = rows.setdefault(
                    key,
                    {
                        "time": datetime.fromtimestamp(now, UTC).isoformat(),
                        "trader": key,
                        "pnl_usd": 0.0,
                        "fills": 0,
                        "notional_usd": 0.0,
                        "spread_capture_usd": 0.0,
                        "open_inventory_shares": 0.0,
                        "markets_settled": 0,
                    },
                )
                if mark is None and tr.q != 0:
                    continue  # no price to mark this position yet
                r["pnl_usd"] += tr.value(mark if mark is not None else 0.0)
                r["fills"] += tr.fills
                r["notional_usd"] += tr.notional
                r["spread_capture_usd"] += tr.spread_capture
                r["open_inventory_shares"] += abs(tr.q) if m.settled is None else 0.0
                r["markets_settled"] += int(m.settled is not None)
        out = list(rows.values())
        path = self.out / ("final.csv" if final else "snapshots.csv")
        new = not path.exists() or final
        with path.open("w" if final else "a", newline="") as fh:
            w = csv.DictWriter(fh, fieldnames=list(out[0]) if out else ["time"])
            if new:
                w.writeheader()
            w.writerows(out)
        self.last_snap = now
        return out

    def write_meta(self, started: float, now: float) -> None:
        settled = {m.slug: m.settled for m in self.markets.values() if m.settled is not None}
        (self.out / "session.json").write_text(
            json.dumps(
                {
                    "session": self.sid,
                    "started_utc": datetime.fromtimestamp(started, UTC).isoformat(),
                    "updated_utc": datetime.fromtimestamp(now, UTC).isoformat(),
                    "markets_followed": len(self.markets),
                    "markets_settled": len(settled),
                    "messages": self.counts,
                    "markets": list(self.meta.values()),
                    "settlements": settled,
                },
                indent=1,
            )
        )


# ------------------------------------------------------------------ runs
async def live(hours: float) -> None:
    started = time.time()
    sid = datetime.fromtimestamp(started, UTC).strftime("%Y%m%d_%H%M%S")
    s = Session(sid, export_surface(), frozen())
    rec = Recorder(Path("data/live") / sid)
    stop = started + hours * 3600
    print(f"session {sid}: running until {datetime.fromtimestamp(stop, UTC).isoformat()}")
    try:
        while time.time() < stop:
            now = time.time()
            s.settle_due(now)
            try:
                for info in select_markets(datetime.fromtimestamp(now, UTC)):
                    active = [s.markets[a].kind for a in s.active_assets(now)]
                    if (
                        len(active) < MAX_MARKETS
                        and active.count(info["kind"]) < QUOTA[info["kind"]]
                    ):
                        s.add(info)
            except Exception as exc:  # noqa: BLE001 (API down: keep current markets)
                print("market selection failed:", repr(exc)[:200])
            assets = s.active_assets(now)
            (Path("data/live") / sid / "markets.json").write_text(
                json.dumps([s.meta[a] for a in s.markets], indent=1)
            )
            print(f"{datetime.now(UTC):%H:%M} following {len(assets)} markets")
            if not assets:
                await asyncio.sleep(60)
                continue
            ticks = {a: s.markets[a].tick for a in assets}
            feed = PolymarketFeed(assets, rec, ticks)
            async for msg in feed.run(stop_at=min(now + SEGMENT_S, stop)):
                t = time.time()
                s.handle(msg, t)
                if t - s.last_snap > SNAPSHOT_S:
                    s.snapshot(t)
                    s.write_meta(started, t)
        # Give recently ended markets a chance to resolve before the final tally.
        s.settle_due(time.time())
    finally:
        rec.close()
        t = time.time()
        final = s.snapshot(t, final=True)
        s.write_meta(started, t)
        for r in sorted(final, key=lambda r: r["trader"]):
            print(f"{r['trader']:<28} pnl ${r['pnl_usd']:>9.2f}  fills {r['fills']:>6}")


def offline(sid: str) -> None:
    """Replay a recorded session through the same paper traders (no network)."""
    folder = Path("data/live") / sid
    infos = json.loads((folder / "markets.json").read_text())
    s = Session(f"{sid}_replay", export_surface(), frozen())
    for info in infos:
        s.add(info)
    last_t = 0.0
    for msg in replay(folder.glob("pm_*.jsonl.gz"), [i["asset_id"] for i in infos]):
        last_t = msg.get("ts_recv_ns", 0) / 1e9 or last_t
        s.handle(msg, last_t)
    final = s.snapshot(last_t, final=True)
    for r in sorted(final, key=lambda r: r["trader"]):
        print(f"{r['trader']:<28} pnl ${r['pnl_usd']:>9.2f}  fills {r['fills']:>6}")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--hours", type=float, default=24.0)
    ap.add_argument("--replay", type=str, default=None)
    a = ap.parse_args()
    if a.replay:
        offline(a.replay)
    else:
        asyncio.run(live(a.hours))


if __name__ == "__main__":
    main()
