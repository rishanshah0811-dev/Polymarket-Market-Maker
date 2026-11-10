"""Milestone 4: does knowing the volatility surface make a better market maker?

Honest design (decided before looking at any results):
  * FIT    markets starting Jan-Jun 2025 -> volatility surface (no look-ahead clock)
  * TUNE   markets starting Jul-Aug 2025 -> pick each strategy's best settings
  * VALID  markets starting Sep 2025     -> one run per strategy, reported as-is
  * Oct-Dec 2025 stays untouched for the final test in milestone 5.
Games are excluded: the data has no reliable start or end clock for them.

The clock is the scheduled close time (known in advance). We never use the
look-ahead "lock-in" time here.

Run:  uv run python scripts/run_m4_backtest.py
"""

from __future__ import annotations

import itertools
import json
from datetime import UTC, datetime
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import polars as pl

from pmmm.data.polymarket_v1 import scan_trades
from pmmm.mm.backtest import (
    STRATEGY_NAMES,
    Params,
    fair_value_path,
    markouts,
    run_market,
)
from pmmm.vol.grid import build_grid
from pmmm.vol.surface import P_EDGES, TAU_EDGES_H, add_buckets, per_market_cell_sums, surface

GLOB = (
    "data/hf_cache/datasets--TimeSeventeen--Polymarket-v1/snapshots/*/daily_aligned/2025_0*.parquet"
)
RES = Path("results")
DERIVED = Path("data/derived")
TYPES = ["updown", "deadline", "other"]
DATA_END = int(datetime(2025, 10, 1, tzinfo=UTC).timestamp())
PE, TE = np.array(P_EDGES), np.array(TAU_EDGES_H)
NP, NT = len(P_EDGES) - 1, len(TAU_EDGES_H) - 1
MARKOUT_H = (60, 300, 1800)


# ---------------------------------------------------------------- universe
def universe() -> pl.DataFrame:
    m = pl.read_parquet(DERIVED / "markets_study.parquet")
    er = pl.read_parquet(DERIVED / "effective_resolution.parquet")
    m = m.join(er.select("condition_id", "winner_side"), on="condition_id", how="left")
    settle = (
        pl.when(pl.col("resolved_yes").is_not_null())
        .then(pl.col("resolved_yes").cast(pl.Float64))
        .when(pl.col("winner_side").is_not_null())
        .then((pl.col("winner_side") == 1).cast(pl.Float64))
        .otherwise(None)
    )
    month = pl.from_epoch("first_ts").dt.month()
    return (
        m.with_columns(settle.alias("settle"), month.alias("month"))
        .filter(
            (pl.col("n_trades") >= 200)
            & pl.col("market_type").is_in(TYPES)
            & pl.col("close_ts").is_not_null()
            & (pl.col("close_ts") > pl.col("first_ts"))
            & pl.col("settle").is_not_null()
        )
        .with_columns(
            pl.when(pl.col("month") <= 6)
            .then(pl.lit("fit"))
            .when(pl.col("month") <= 8)
            .then(pl.lit("tune"))
            .otherwise(pl.lit("valid"))
            .alias("split")
        )
        # Tune/valid markets must finish inside our data so their outcome is real.
        .filter((pl.col("split") == "fit") | (pl.col("close_ts") <= DATA_END))
    )


# ---------------------------------------------------------------- surface
def fit_surface(
    lf: pl.LazyFrame, fit: pl.DataFrame
) -> tuple[dict[str, np.ndarray], dict[str, float]]:
    ends = fit.select("condition_id", pl.col("close_ts").alias("t_end"))
    grid = build_grid(lf, ends, dt_s=300).join(
        fit.select("condition_id", "market_type"), on="condition_id"
    )
    b = add_buckets(grid)
    cells = surface(
        per_market_cell_sums(b, ["market_type", "p_bin", "tau_bin"]),
        ["market_type", "p_bin", "tau_bin"],
        dt_h=1 / 12,
        n_boot=50,
    )
    by_tau = surface(
        per_market_cell_sums(b, ["market_type", "tau_bin"]),
        ["market_type", "tau_bin"],
        dt_h=1 / 12,
        n_boot=50,
    )
    cells.write_csv(RES / "m4_fit_surface_cells.csv")
    tables, consts = {}, {}
    for t in TYPES:
        tb = by_tau.filter(pl.col("market_type") == t)
        marg = np.full(NT, np.nan)
        for r in tb.iter_rows(named=True):
            marg[r["tau_bin"]] = r["rv_rate"]
        marg = np.where(np.isnan(marg), np.nanmedian(marg), marg)
        tab = np.tile(marg, (NP, 1))  # fallback: the time-only curve
        for r in cells.filter((pl.col("market_type") == t) & (pl.col("slots") >= 200)).iter_rows(
            named=True
        ):
            tab[r["p_bin"], r["tau_bin"]] = r["rv_rate"]
        tables[t] = tab
        g = b.filter(pl.col("market_type") == t)
        consts[t] = float((g["r_logit"] ** 2).sum() / (g.height / 12))  # one number per kind
    return tables, consts


# ---------------------------------------------------------------- replay
def load_arrays(lf: pl.LazyFrame, mk: pl.DataFrame) -> list[dict]:
    trades = (
        lf.join(mk.lazy().select("condition_id"), on="condition_id")
        .select("condition_id", "block_timestamp", "row", "p_event", "D", "usdc_amount")
        .with_columns((pl.col("usdc_amount") / pl.col("p_event")).alias("shares"))
        .sort("condition_id", "block_timestamp", "row")
        .collect()
    )
    info = {r["condition_id"]: r for r in mk.iter_rows(named=True)}
    out = []
    for (cid,), g in trades.group_by("condition_id", maintain_order=True):
        r = info[cid]
        ts = g["block_timestamp"].to_numpy().astype(np.int64)
        px = g["p_event"].to_numpy().astype(np.float64)
        sd = g["D"].to_numpy().astype(np.int8)
        out.append(
            {
                "cid": cid,
                "type": r["market_type"],
                "t_end": int(r["close_ts"]),
                "settle": float(r["settle"]),
                "ts": ts,
                "px": px,
                "sd": sd,
                "sh": g["shares"].to_numpy().astype(np.float64),
                "fv": fair_value_path(ts, px, sd, 1800),
            }
        )
    return out


def run_strategy(markets: list[dict], p: Params, tables: dict, consts: dict) -> pl.DataFrame:
    rows = []
    for m in markets:
        var_const = consts[m["type"]] if p.strategy == 1 else p.var_const
        f_ts, f_sd, f_px, f_q, f_mid, nf, pnl, q_end, quoted = run_market(
            m["ts"],
            m["px"],
            m["sd"],
            m["sh"],
            m["t_end"],
            m["settle"],
            tables[m["type"]],
            PE,
            TE,
            p.strategy,
            p.c,
            p.kappa,
            p.half_spread,
            p.hold_h,
            p.d_floor,
            var_const,
            p.tau_stop_h,
            p.var_cap,
            p.latency_s,
            p.size,
            p.q_max,
            p.fresh_s,
            p.at_touch,
            p.pull_capped,
        )
        f_ts, f_sd, f_px, f_q, f_mid = f_ts[:nf], f_sd[:nf], f_px[:nf], f_q[:nf], f_mid[:nf]
        row = {
            "cid": m["cid"],
            "type": m["type"],
            "t_end": m["t_end"],
            "fills": nf,
            "shares": float(f_q.sum()),
            "notional": float((f_q * f_px).sum()),
            "pnl": pnl,
            "q_end": q_end,
            "quoted": quoted,
            "spread_capture": float(np.sum(f_q * (f_mid - f_px) * f_sd)),
        }
        for h in MARKOUT_H:
            row[f"markout_{h}s"] = markouts(
                f_ts, f_sd, f_px, f_q, m["ts"], m["fv"], m["t_end"], m["settle"], h
            )
        rows.append(row)
    return pl.DataFrame(rows)


def summarise(per_market: pl.DataFrame) -> dict[str, float]:
    s = per_market
    notional = float(s["notional"].sum())
    daily = (
        s.sort("cid")
        .with_columns(pl.from_epoch("t_end").dt.date().alias("d"))
        .group_by("d", maintain_order=True)
        .agg(pl.col("pnl").sum())
        .sort("d")["pnl"]
        .to_numpy()
    )
    sharpe = float(daily.mean() / daily.std() * np.sqrt(365)) if daily.std() > 0 else 0.0
    return {
        "markets": s.height,
        "fills": int(s["fills"].sum()),
        "notional_usd": notional,
        "pnl_usd": float(s["pnl"].sum()),
        "pnl_per_100usd_traded": 100 * float(s["pnl"].sum()) / notional if notional else 0.0,
        "spread_capture_usd": float(s["spread_capture"].sum()),
        "markout_60s_usd": float(s["markout_60s"].sum()),
        "markout_1800s_usd": float(s["markout_1800s"].sum()),
        "share_markets_profitable": float((s["pnl"] > 0).mean()),
        "worst_market_usd": float(s["pnl"].min()),
        "daily_sharpe_annualised": sharpe,
    }


def paired_bootstrap(a: pl.DataFrame, b: pl.DataFrame, n: int = 2000, seed: int = 0) -> tuple:
    """95% CI for total P&L(a) - P&L(b), resampling markets (same markets in both)."""
    j = a.select("cid", "pnl").join(b.select("cid", pl.col("pnl").alias("pnl_b")), on="cid")
    d = (j["pnl"] - j["pnl_b"]).to_numpy()
    rng = np.random.default_rng(seed)
    w = rng.multinomial(d.size, np.full(d.size, 1 / d.size), size=n)
    tot = w @ d
    return (
        float(d.sum()),
        float(np.percentile(tot, 2.5)),
        float(np.percentile(tot, 97.5)),
        float((tot <= 0).mean()),
    )


# ---------------------------------------------------------------- main
def candidate_grid(at_touch: bool) -> list[Params]:
    # The first run used c up to 3 and half-spread up to 0.05. Both best settings sat on
    # the edge of the grid, so it was widened. Every variant is still logged and counted.
    g: list[Params] = []
    for hs, k in itertools.product([0.01, 0.02, 0.03, 0.05, 0.08, 0.12], [0.0, 1.0]):
        g.append(Params(strategy=0, half_spread=hs, kappa=k, at_touch=at_touch))
    cs = [0.5, 1.0, 2.0, 3.0, 4.0, 6.0, 9.0]
    for strat, c, k in itertools.product([1, 2], cs, [0.0, 1.0, 2.0]):
        g.append(Params(strategy=strat, c=c, kappa=k, at_touch=at_touch))
    return g


def evaluate(
    tune: list[dict], valid: list[dict], tables: dict, consts: dict, at_touch: bool
) -> None:
    tag = "touch" if at_touch else "through"
    print(f"\n================ fill rule: {tag} ================")

    # ---- tuning: every variant is logged so nothing is hidden
    log = []
    best: dict[int, tuple[float, Params]] = {}
    for p in candidate_grid(at_touch):
        s = summarise(run_strategy(tune, p, tables, consts))
        log.append({**p.__dict__, "strategy": STRATEGY_NAMES[p.strategy], **s})
        if p.strategy not in best or s["pnl_usd"] > best[p.strategy][0]:
            best[p.strategy] = (s["pnl_usd"], p)
    # The pullback variant is built on the best surface settings.
    sp = best[2][1]
    for stop in (0.25, 1.0, 3.0):
        p = Params(strategy=3, c=sp.c, kappa=sp.kappa, tau_stop_h=stop, at_touch=at_touch)
        s = summarise(run_strategy(tune, p, tables, consts))
        log.append({**p.__dict__, "strategy": STRATEGY_NAMES[3], **s})
        if 3 not in best or s["pnl_usd"] > best[3][0]:
            best[3] = (s["pnl_usd"], p)
    tune_log = pl.DataFrame(log)
    tune_log.write_csv(RES / f"m4_{tag}_tuning_log.csv")
    print(f"variants tried on TUNE: {tune_log.height}")

    # ---- validation: one run per strategy with its tuned settings
    results, per_market = [], {}
    for strat, (_, p) in sorted(best.items()):
        pm = run_strategy(valid, p, tables, consts)
        per_market[strat] = pm
        pm.write_csv(RES / f"m4_{tag}_valid_per_market_{STRATEGY_NAMES[strat]}.csv")
        results.append(
            {
                "strategy": STRATEGY_NAMES[strat],
                "c": p.c,
                "kappa": p.kappa,
                "half_spread": p.half_spread,
                "tau_stop_h": p.tau_stop_h,
                **summarise(pm),
            }
        )
        for t in TYPES:
            sub = pm.filter(pl.col("type") == t)
            results.append({"strategy": f"{STRATEGY_NAMES[strat]}:{t}", **summarise(sub)})
    res = pl.DataFrame(results, infer_schema_length=None)
    res.write_csv(RES / f"m4_{tag}_valid_summary.csv")
    with pl.Config(
        tbl_cols=-1, tbl_width_chars=250, float_precision=2, tbl_rows=30, fmt_str_lengths=30
    ):
        print(
            res.select(
                "strategy",
                "c",
                "kappa",
                "half_spread",
                "tau_stop_h",
                "fills",
                "notional_usd",
                "pnl_usd",
                "pnl_per_100usd_traded",
                "spread_capture_usd",
                "markout_60s_usd",
                "daily_sharpe_annualised",
            )
        )

    comps = {}
    for a, b in [(2, 1), (2, 0), (3, 2), (3, 1)]:
        tot, lo, hi, p_le0 = paired_bootstrap(per_market[a], per_market[b])
        comps[f"{STRATEGY_NAMES[a]} - {STRATEGY_NAMES[b]}"] = {
            "pnl_diff_usd": tot,
            "ci95_lo": lo,
            "ci95_hi": hi,
            "bootstrap_p_le_0": p_le0,
        }
    (RES / f"m4_{tag}_valid_comparisons.json").write_text(json.dumps(comps, indent=2))
    print(json.dumps(comps, indent=2))

    fig, ax = plt.subplots(figsize=(8, 4))
    for strat, pm in per_market.items():
        c = pm.sort("t_end").with_columns(pl.col("pnl").cum_sum().alias("cum"))
        ax.plot(pl.from_epoch(c["t_end"]).to_numpy(), c["cum"], label=STRATEGY_NAMES[strat])
    ax.axhline(0, color="grey", linewidth=0.8)
    ax.set_title(f"Validation, Sep 2025 (fill rule: {tag}): cumulative paper P&L")
    ax.set_ylabel("USD")
    ax.legend()
    fig.autofmt_xdate()
    fig.tight_layout()
    fig.savefig(RES / f"m4_{tag}_valid_cum_pnl.png", dpi=150)
    plt.close(fig)


def main() -> None:
    RES.mkdir(exist_ok=True)
    u = universe()
    print(u.group_by("split", "market_type").len().sort("split", "market_type"))
    lf = scan_trades(GLOB)
    tables, consts = fit_surface(lf, u.filter(pl.col("split") == "fit"))
    print("const variance rate per kind:", {k: round(v, 3) for k, v in consts.items()})
    tune = load_arrays(lf, u.filter(pl.col("split") == "tune"))
    valid = load_arrays(lf, u.filter(pl.col("split") == "valid"))
    for at_touch in (False, True):
        evaluate(tune, valid, tables, consts, at_touch)


if __name__ == "__main__":
    main()
