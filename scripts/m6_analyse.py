"""Milestone 6 analysis: replay the live session, settle every market, and summarise.

What it does (plain English):
  1. Replays the recorded live session through the same paper traders (no network
     for this step), and checks the replay matches what the live run reported.
  2. Looks up how every followed market actually resolved (some resolved after the
     session stopped), caching the answers so reruns are identical.
  3. Works out each strategy's P&L per market, then totals by market kind, with
     market-level bootstrap error bars, the same method as milestones 4 and 5.

Usage:
  uv run python scripts/m6_analyse.py 20261101_122841          # as run live
  uv run python scripts/m6_analyse.py 20261101_122841 capfix   # post-hoc: both fixes

"capfix" is a post-hoc rerun on the same recording with the two problems found in
milestone 6 fixed: quotes beyond the 0.01/0.99 cap are pulled (Params.pull_capped),
and football match markets are left out. Its files start with "capfix_".
"""

from __future__ import annotations

import json
import sys
from dataclasses import replace
from pathlib import Path

import numpy as np
import polars as pl
import run_m6_live as m6

# Football match markets slipped past the live game filter in session 20261101_122841
# (fixed since: run_m6_live.SPORTS). Flag them so they can be shown apart.
SPORTS = m6.SPORTS


def resolutions(sid: str, slugs: list[str]) -> dict[str, float | None]:
    path = Path("results/m6_live") / sid / "resolutions.json"
    cached: dict[str, float | None] = json.loads(path.read_text()) if path.exists() else {}
    for s in slugs:
        if cached.get(s) is None:
            cached[s] = m6.resolution(s)
    path.write_text(json.dumps(cached, indent=1, sort_keys=True))
    return cached


def coverage(sid: str) -> dict[str, float]:
    snaps = pl.read_csv(Path("results/m6_live") / sid / "snapshots.csv")
    t = snaps["time"].unique().sort().str.to_datetime(time_zone="UTC")
    gaps = t.diff().dt.total_seconds().drop_nulls()
    big = gaps.filter(gaps > 600)
    span = (t[-1] - t[0]).total_seconds() / 3600
    lost = (float(big.sum()) - 300 * len(big)) / 3600
    return {"span_h": span, "captured_h": span - lost, "gaps": len(big)}


def replay_markets(sid: str, capfix: bool) -> m6.Session:
    folder = Path("data/live") / sid
    infos = json.loads((folder / "markets.json").read_text())
    params = m6.frozen()
    if capfix:
        params = {
            tag: {k: replace(p, pull_capped=True) for k, p in by_code.items()}
            for tag, by_code in params.items()
        }
        infos = [i for i in infos if not SPORTS.match(i["slug"])]
    s = m6.Session(f"{sid}_replay", m6.export_surface(), params)
    for info in infos:
        s.add(info)
    last_t = 0.0
    for msg in m6.replay(folder.glob("pm_*.jsonl.gz"), [i["asset_id"] for i in infos]):
        last_t = msg.get("ts_recv_ns", 0) / 1e9 or last_t
        s.handle(msg, last_t)
    return s


def per_market(s: m6.Session, res: dict[str, float | None], live_settled: set[str]) -> pl.DataFrame:
    rows = []
    for m in s.markets.values():
        outcome = res.get(m.slug)
        for key, tr in m.traders.items():
            strategy, rule = key.split("|")
            # P&L as the live run saw it at the end: settled if it knew, else marked to mid.
            live_mark = outcome if m.slug in live_settled else m.mid
            final_mark = outcome if outcome is not None else m.mid
            rows.append(
                {
                    "cid": m.slug,
                    "kind": "sports" if SPORTS.match(m.slug) else m.kind,
                    "strategy": strategy,
                    "rule": rule,
                    "resolved": outcome is not None,
                    "fills": tr.fills,
                    "q_end": tr.q,
                    "spread_capture": tr.spread_capture,
                    "pnl_live_end": tr.value(live_mark) if live_mark is not None else tr.cash,
                    "pnl": tr.value(final_mark) if final_mark is not None else tr.cash,
                }
            )
    return pl.DataFrame(rows)


def boot(d: np.ndarray, n: int = 2000, seed: int = 0) -> tuple[float, float, float]:
    rng = np.random.default_rng(seed)
    w = rng.multinomial(d.size, np.full(d.size, 1 / d.size), size=n)
    tot = w @ d
    return float(d.sum()), float(np.percentile(tot, 2.5)), float(np.percentile(tot, 97.5))


def compare(pm: pl.DataFrame, a: str, b: str, rule: str) -> tuple[float, float, float]:
    x = pm.filter(pl.col("rule") == rule).sort("cid")
    da = x.filter(pl.col("strategy") == a)["pnl"].to_numpy()
    db = x.filter(pl.col("strategy") == b)["pnl"].to_numpy()
    return boot(da - db)


def main() -> None:
    sid = sys.argv[1]
    capfix = len(sys.argv) > 2 and sys.argv[2] == "capfix"
    pre = "capfix_" if capfix else ""
    out = Path("results/m6_live") / sid
    meta = json.loads((out / "session.json").read_text())
    live_settled = set(meta["settlements"])
    print("coverage:", {k: round(v, 1) for k, v in coverage(sid).items()})

    s = replay_markets(sid, capfix)
    res = resolutions(sid, [m.slug for m in s.markets.values()])
    pm = per_market(s, res, live_settled)
    pm.write_csv(out / f"{pre}per_market.csv")

    print("\nreplay vs live final (P&L as the live run saw it at the end):")
    live = pl.read_csv(out / "final.csv").select("trader", pl.col("pnl_usd").alias("live"))
    rep = (
        pm.with_columns(trader=pl.col("strategy") + "|" + pl.col("rule"))
        .group_by("trader")
        .agg(replay=pl.col("pnl_live_end").sum())
    )
    print(live.join(rep, on="trader").sort("trader"))

    n_resolved = pm.filter(pl.col("resolved"))["cid"].n_unique()
    print(f"\nmarkets {pm['cid'].n_unique()}, resolved now {n_resolved}")
    print(pm.unique("cid").group_by("kind").len().sort("kind"))

    totals = (
        pm.group_by("strategy", "rule")
        .agg(
            pnl=pl.col("pnl").sum(),
            pnl_live_end=pl.col("pnl_live_end").sum(),
            fills=pl.col("fills").sum(),
            spread_capture=pl.col("spread_capture").sum(),
        )
        .sort("rule", "pnl")
    )
    by_kind = (
        pm.group_by("rule", "strategy", "kind")
        .agg(pnl=pl.col("pnl").sum(), fills=pl.col("fills").sum())
        .sort("rule", "strategy", "kind")
    )
    totals.write_csv(out / f"{pre}totals.csv")
    by_kind.write_csv(out / f"{pre}by_kind.csv")
    with pl.Config(tbl_rows=60):
        print("\ntotals after settling every market:\n", totals)
        print("\nby kind:\n", by_kind.pivot(on="kind", index=["rule", "strategy"], values="pnl"))

    summary: dict[str, object] = {"coverage": coverage(sid), "tests": {}, "alone": {}}
    for rule in ("through", "touch"):
        for a, b in (
            ("surface", "naive"),
            ("surface", "const_vol"),
            ("surface_pullback", "naive"),
            ("surface_pullback", "surface"),
        ):
            for label, sub in (("all", pm), ("no_sports", pm.filter(pl.col("kind") != "sports"))):
                r = compare(sub, a, b, rule)
                summary["tests"][f"{a}-{b}|{rule}|{label}"] = r  # type: ignore[index]
                lo, hi = r[1], r[2]
                print(f"{rule:8} {label:9} {a:>16} - {b:<10} {r[0]:9.1f}  [{lo:8.1f}, {hi:8.1f}]")
        for strat in ("naive", "const_vol", "surface", "surface_pullback"):
            d = pm.filter((pl.col("rule") == rule) & (pl.col("strategy") == strat)).sort("cid")
            summary["alone"][f"{strat}|{rule}"] = boot(d["pnl"].to_numpy())  # type: ignore[index]

    worst = (
        pm.group_by("cid", "kind")
        .agg(pl.col("pnl").sum().alias("pnl_all_traders"), pl.col("q_end").abs().max())
        .sort("pnl_all_traders")
        .head(8)
    )
    print("\nmarkets that cost the most (summed over all 8 traders):\n", worst)
    (out / f"{pre}summary.json").write_text(json.dumps(summary, indent=1))


if __name__ == "__main__":
    main()
