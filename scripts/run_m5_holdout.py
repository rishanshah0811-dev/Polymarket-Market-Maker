"""Milestone 5: the one-time hold-out test (Oct-Dec 2025).

Follows results/m5_preregistration.md exactly: frozen surface, frozen settings,
no tuning, run once.

Run:  uv run python scripts/run_m5_holdout.py            (writes results/m5_*)
      uv run python scripts/run_m5_holdout.py posthoc    (writes results/m5_posthoc_*)
      uv run python scripts/run_m5_holdout.py capfix     (writes results/m5_capfix_*)

The pre-registered results (m5_*) came from git commit 1ba9012, before the market
classifier learned Polymarket's new "btc-updown-15m-..." name format. Rerunning
today with the fixed classifier is a post-hoc check, so it is written under a
different name and never overwrites the pre-registered files.

"capfix" is a second post-hoc check, added after milestone 6: same as posthoc, plus
quotes are pulled when fair value is beyond the 0.01/0.99 cap (Params.pull_capped).
It measures how much that cap cost.
"""

from __future__ import annotations

import json
import sys
from datetime import UTC, datetime
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import polars as pl
import run_m4_backtest as m4

from pmmm.data.markets import build_market_table
from pmmm.data.polymarket_v1 import scan_trades
from pmmm.mm.backtest import STRATEGY_NAMES, Params
from pmmm.vol.grid import effective_resolution

HOLD_GLOB = (
    "data/hf_cache/datasets--TimeSeventeen--Polymarket-v1/snapshots/*/daily_aligned/2025_1*.parquet"
)
HOLD_END = int(datetime(2026, 1, 1, tzinfo=UTC).timestamp())
RES = Path("results")
MODE = sys.argv[1] if len(sys.argv) > 1 and sys.argv[1] in ("posthoc", "capfix") else ""
PREFIX = f"m5_{MODE}" if MODE else "m5"
DERIVED = Path("data/derived")
NAME_TO_CODE = {v: k for k, v in STRATEGY_NAMES.items()}


def frozen_params(tag: str, pull_capped: bool = False) -> dict[int, Params]:
    """Best variant per strategy from the milestone 4 tuning log (as pre-registered)."""
    t = pl.read_csv(RES / f"m4_{tag}_tuning_log.csv")
    best = t.sort("pnl_usd", descending=True).group_by("strategy", maintain_order=True).first()
    out = {}
    for r in best.iter_rows(named=True):
        code = NAME_TO_CODE[r["strategy"]]
        out[code] = Params(
            strategy=code,
            c=r["c"],
            kappa=r["kappa"],
            half_spread=r["half_spread"],
            hold_h=r["hold_h"],
            d_floor=r["d_floor"],
            tau_stop_h=r["tau_stop_h"],
            var_cap=r["var_cap"],
            latency_s=int(r["latency_s"]),
            size=r["size"],
            q_max=r["q_max"],
            fresh_s=int(r["fresh_s"]),
            at_touch=bool(r["at_touch"]),
            pull_capped=pull_capped,
        )
    return out


def holdout_universe(lf: pl.LazyFrame) -> pl.DataFrame:
    study_ids = pl.read_parquet(DERIVED / "markets_study.parquet").select("condition_id")
    mk = build_market_table(lf).join(study_ids, on="condition_id", how="anti")  # new markets only
    busy = mk.filter(pl.col("n_trades") >= 200)
    er = effective_resolution(lf.join(busy.lazy().select("condition_id"), on="condition_id"))
    settle = (
        pl.when(pl.col("resolved_yes").is_not_null())
        .then(pl.col("resolved_yes").cast(pl.Float64))
        .when(pl.col("winner_side").is_not_null())
        .then((pl.col("winner_side") == 1).cast(pl.Float64))
        .otherwise(None)
    )
    u = (
        busy.join(er.select("condition_id", "winner_side"), on="condition_id", how="left")
        .with_columns(settle.alias("settle"))
        .filter(
            pl.col("market_type").is_in(m4.TYPES)
            & pl.col("close_ts").is_not_null()
            & (pl.col("close_ts") > pl.col("first_ts"))
            & (pl.col("close_ts") <= HOLD_END)
            & pl.col("settle").is_not_null()
        )
    )
    u.write_parquet(DERIVED / f"markets_holdout_{PREFIX}.parquet")
    return u


def bootstrap_total(pm: pl.DataFrame, n: int = 2000, seed: int = 0) -> tuple[float, float, float]:
    d = pm.sort("cid")["pnl"].to_numpy()
    rng = np.random.default_rng(seed)
    w = rng.multinomial(d.size, np.full(d.size, 1 / d.size), size=n)
    tot = w @ d
    return float(d.sum()), float(np.percentile(tot, 2.5)), float(np.percentile(tot, 97.5))


def main() -> None:
    study = m4.universe()
    tables, consts = m4.fit_surface(scan_trades(m4.GLOB), study.filter(pl.col("split") == "fit"))
    print(
        "const variance rate per kind (should match milestone 4):",
        {k: round(v, 3) for k, v in consts.items()},
    )

    lf = scan_trades(HOLD_GLOB)
    raw_fees = (
        pl.scan_parquet(HOLD_GLOB)
        .select((pl.col("fee_usdc").sum() / pl.col("usdc_amount").sum()).alias("fee_rate"))
        .collect()
        .item()
    )
    print(f"fee rate in hold-out trades: {raw_fees:.6f}")

    u = holdout_universe(lf)
    counts = u.group_by("market_type").len().sort("market_type")
    print(counts)
    markets = m4.load_arrays(lf, u)

    report: dict = {"fee_rate": raw_fees, "markets": dict(counts.iter_rows())}
    for tag in ("through", "touch"):
        params = frozen_params(tag, pull_capped=MODE == "capfix")
        per_market, rows = {}, []
        for code, p in sorted(params.items()):
            pm = m4.run_strategy(markets, p, tables, consts)
            per_market[code] = pm
            pm.write_csv(RES / f"{PREFIX}_{tag}_per_market_{STRATEGY_NAMES[code]}.csv")
            rows.append({"strategy": STRATEGY_NAMES[code], **m4.summarise(pm)})
            for t in m4.TYPES:
                rows.append(
                    {
                        "strategy": f"{STRATEGY_NAMES[code]}:{t}",
                        **m4.summarise(pm.filter(pl.col("type") == t)),
                    }
                )
        summary = pl.DataFrame(rows)
        summary.write_csv(RES / f"{PREFIX}_{tag}_summary.csv")

        tests = {}
        for name, (a, b) in {
            "H1 surface > naive": (2, 0),
            "H2 surface > const_vol": (2, 1),
            "H4 pullback > surface": (3, 2),
        }.items():
            tot, lo, hi, p_le0 = m4.paired_bootstrap(per_market[a], per_market[b])
            tests[name] = {
                "diff_usd": tot,
                "ci95_lo": lo,
                "ci95_hi": hi,
                "bootstrap_p_le_0": p_le0,
                "supported": lo > 0,
            }
        tot, lo, hi = bootstrap_total(per_market[2])
        tests["H3 surface > 0"] = {
            "pnl_usd": tot,
            "ci95_lo": lo,
            "ci95_hi": hi,
            "supported": lo > 0,
        }
        report[tag] = tests
        with pl.Config(
            tbl_cols=-1, tbl_width_chars=220, float_precision=2, tbl_rows=20, fmt_str_lengths=28
        ):
            print(f"\n===== fill rule: {tag}")
            print(
                summary.select(
                    "strategy",
                    "markets",
                    "fills",
                    "notional_usd",
                    "pnl_usd",
                    "pnl_per_100usd_traded",
                    "spread_capture_usd",
                    "markout_60s_usd",
                )
            )
        print(json.dumps(tests, indent=2))

        fig, ax = plt.subplots(figsize=(8, 4))
        for code, pm in per_market.items():
            c = pm.sort("t_end", "cid").with_columns(pl.col("pnl").cum_sum().alias("cum"))
            ax.plot(pl.from_epoch(c["t_end"]).to_numpy(), c["cum"], label=STRATEGY_NAMES[code])
        ax.axhline(0, color="grey", linewidth=0.8)
        ax.set_title(f"Hold-out Oct-Dec 2025, {PREFIX} (fill rule: {tag}): cumulative paper P&L")
        ax.set_ylabel("USD")
        ax.legend()
        fig.autofmt_xdate()
        fig.tight_layout()
        fig.savefig(RES / f"{PREFIX}_{tag}_cum_pnl.png", dpi=150)
        plt.close(fig)

    (RES / f"{PREFIX}_holdout_tests.json").write_text(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
