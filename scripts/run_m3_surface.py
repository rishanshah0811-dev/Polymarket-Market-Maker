"""Milestone 3: the belief-volatility surface, jumps, and a test of Archak's theory.

Two ways to say when a market "ends" (T):
  lockin - effective resolution time T* (first moment the price locks beyond 0.98/0.02).
           Works for every market, but is defined using future prices.
  clock  - the scheduled close time. Only trusted for up/down markets, where milestone 2
           showed T* sits a median of 3 minutes before it. No look-ahead.

Outputs go to results/m3_*.csv and results/m3_*.png.
Run:  uv run python scripts/run_m3_surface.py
"""

from __future__ import annotations

from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import polars as pl

from pmmm.data.polymarket_v1 import COLUMNS
from pmmm.vol.grid import build_grid, effective_resolution
from pmmm.vol.surface import (
    P_EDGES,
    TAU_EDGES_H,
    TAU_LABELS,
    add_buckets,
    per_market_cell_sums,
    surface,
)
from pmmm.vol.theory import archak_variance_rate

GLOB = (
    "data/hf_cache/datasets--TimeSeventeen--Polymarket-v1/snapshots/*/daily_aligned/2025_0*.parquet"
)
RES = Path("results")
DERIVED = Path("data/derived")
MIN_TRADES = 200
TYPES = ["updown", "game", "deadline", "other"]

P_MID = np.array([(a + b) / 2 for a, b in zip(P_EDGES[:-1], P_EDGES[1:], strict=True)])
TAU_MID = np.sqrt(np.array(TAU_EDGES_H[:-1]) * np.array(TAU_EDGES_H[1:]))  # geometric midpoint


def make_surfaces(grid: pl.DataFrame, dt_h: float, tag: str) -> dict[str, pl.DataFrame]:
    b = add_buckets(grid)
    out = {}
    for name, keys in {
        "cells": ["market_type", "p_bin", "tau_bin"],
        "by_tau": ["market_type", "tau_bin"],
        "by_p": ["market_type", "p_bin"],
    }.items():
        s = surface(per_market_cell_sums(b, keys), keys, dt_h=dt_h)
        s.write_csv(RES / f"m3_{tag}_{name}.csv")
        out[name] = s
    return out


def archak_test(cells: pl.DataFrame, min_slots: int = 2000, col: str = "bv_p_rate") -> pl.DataFrame:
    """Weighted regression per market type:
    log(<col>) = a + b1 * log(phi(Phi^-1(p))^2) + b2 * log(tau).
    Archak predicts a = 0, b1 = 1, b2 = -1 (rates per hour, tau in hours)."""
    rows = []
    for t in cells["market_type"].unique().sort().to_list():
        c = cells.filter(
            (pl.col("market_type") == t) & (pl.col("slots") >= min_slots) & (pl.col(col) > 0)
        )
        if c.height < 6:
            continue
        p = P_MID[c["p_bin"].to_numpy()]
        tau = TAU_MID[c["tau_bin"].to_numpy()]
        y = np.log(c[col].to_numpy())
        x1 = np.log(archak_variance_rate(p, 1.0))
        x2 = np.log(tau)
        w = np.sqrt(c["slots"].to_numpy().astype(float))
        design = np.column_stack([np.ones_like(y), x1, x2])
        coef, *_ = np.linalg.lstsq(design * w[:, None], y * w, rcond=None)
        resid = y - design @ coef
        # Ratio of observed to predicted variance, slot-weighted, in log terms.
        log_ratio = np.average(
            y - np.log(archak_variance_rate(p, tau)), weights=c["slots"].to_numpy()
        )
        rows.append(
            {
                "market_type": t,
                "measure": col,
                "cells": c.height,
                "a_intercept": coef[0],
                "b1_price_shape": coef[1],
                "b2_tau": coef[2],
                "r2": 1 - np.var(resid) / np.var(y),
                "obs_over_pred": float(np.exp(log_ratio)),
            }
        )
    return pl.DataFrame(rows)


def plot_heatmaps(cells: pl.DataFrame, tag: str) -> None:
    types = [t for t in TYPES if t in cells["market_type"].to_list()]
    fig, axes = plt.subplots(1, len(types), figsize=(4.2 * len(types), 4.2), squeeze=False)
    for ax, t in zip(axes[0], types, strict=True):
        z = np.full((len(P_MID), len(TAU_LABELS)), np.nan)
        for r in cells.filter((pl.col("market_type") == t) & (pl.col("slots") >= 500)).iter_rows(
            named=True
        ):
            z[r["p_bin"], r["tau_bin"]] = np.log10(r["rv_rate"])
        im = ax.imshow(z, origin="lower", aspect="auto", cmap="magma", vmin=-2.5, vmax=1.5)
        ax.set_xticks(range(len(TAU_LABELS)), TAU_LABELS, rotation=60, fontsize=7)
        ax.set_yticks(range(len(P_MID)), [f"{p:.2f}" for p in P_MID], fontsize=7)
        ax.set_title(t)
        ax.set_xlabel("time left until resolution")
    axes[0][0].set_ylabel("price at start of slot")
    fig.colorbar(im, ax=axes[0].tolist(), label="log10 variance per hour (log-odds)")
    fig.suptitle(f"Belief-volatility surface ({tag})")
    fig.savefig(RES / f"m3_{tag}_heatmaps.png", dpi=150, bbox_inches="tight")
    plt.close(fig)


def plot_term_structure(by_tau: pl.DataFrame, tag: str) -> None:
    fig, axes = plt.subplots(1, 2, figsize=(11, 4))
    for t in TYPES:
        s = by_tau.filter((pl.col("market_type") == t) & (pl.col("slots") >= 500)).sort("tau_bin")
        if s.height == 0:
            continue
        x = TAU_MID[s["tau_bin"].to_numpy()]
        axes[0].plot(x, s["rv_rate"], marker="o", label=t)
        axes[0].fill_between(x, s["rv_lo"], s["rv_hi"], alpha=0.2)
        axes[1].plot(x, s["jump_share"], marker="o", label=t)
    for ax in axes:
        ax.set_xscale("log")
        ax.set_xlabel("hours left until resolution (log scale)")
        ax.legend()
    axes[0].set_yscale("log")
    axes[0].set_ylabel("variance per hour (log-odds), 95% CI")
    axes[0].set_title("Volatility rises as resolution approaches")
    axes[1].set_ylabel("share of variance from jumps")
    axes[1].set_title("How much of the movement is jumps")
    fig.tight_layout()
    fig.savefig(RES / f"m3_{tag}_term_structure.png", dpi=150)
    plt.close(fig)


def plot_archak(cells: pl.DataFrame, tag: str) -> None:
    fig, ax = plt.subplots(figsize=(5.5, 5))
    lo, hi = 1e-5, 1e0
    for t in TYPES:
        c = cells.filter((pl.col("market_type") == t) & (pl.col("slots") >= 2000))
        if c.height == 0:
            continue
        pred = archak_variance_rate(P_MID[c["p_bin"].to_numpy()], TAU_MID[c["tau_bin"].to_numpy()])
        ax.scatter(pred, c["bv_p_rate"], s=12, alpha=0.7, label=t)
    ax.plot([lo, hi], [lo, hi], color="black", linewidth=1, label="theory = data")
    ax.set_xlim(lo, hi)
    ax.set_ylim(lo, hi)
    ax.set_xscale("log")
    ax.set_yscale("log")
    ax.set_xlabel("Archak prediction (variance per hour, probability units)")
    ax.set_ylabel("measured smooth variance per hour")
    ax.set_title("Does the parameter-free theory fit?")
    ax.legend(fontsize=8)
    fig.tight_layout()
    fig.savefig(RES / f"m3_{tag}_archak.png", dpi=150)
    plt.close(fig)


def main() -> None:
    RES.mkdir(exist_ok=True)
    markets = pl.read_parquet(DERIVED / "markets_study.parquet").filter(
        pl.col("n_trades") >= MIN_TRADES
    )
    lf = (
        pl.scan_parquet(GLOB)
        .select(COLUMNS)
        .join(markets.lazy().select("condition_id"), on="condition_id")
    )
    er = effective_resolution(lf)
    er.write_parquet(DERIVED / "effective_resolution.parquet")
    types = markets.select("condition_id", "market_type", "close_ts")

    specs: dict[str, pl.DataFrame] = {
        "lockin": er.select("condition_id", pl.col("t_star").alias("t_end")),
        "clock": types.filter(pl.col("market_type") == "updown").select(
            "condition_id", pl.col("close_ts").alias("t_end")
        ),
    }
    for tag, ends in specs.items():
        for dt_s in (300, 1800):
            grid = build_grid(lf, ends, dt_s=dt_s).join(
                types.select("condition_id", "market_type"), on="condition_id"
            )
            name = tag if dt_s == 300 else f"{tag}_30m"
            out = make_surfaces(grid, dt_h=dt_s / 3600, tag=name)
            if dt_s == 300:
                plot_heatmaps(out["cells"], name)
                plot_term_structure(out["by_tau"], name)
                plot_archak(out["cells"], name)
                at = pl.concat(
                    [archak_test(out["cells"], col=c) for c in ("rv_p_rate", "bv_p_rate")]
                )
                at.write_csv(RES / f"m3_{name}_archak_test.csv")
                print(
                    f"\n== {name}: {grid.height:,} slots, {grid['condition_id'].n_unique():,} markets"
                )
                with pl.Config(tbl_cols=-1, tbl_width_chars=200, float_precision=3):
                    print(at)
                    print(
                        out["by_tau"].select(
                            "market_type",
                            "tau_bin",
                            "markets",
                            "rv_rate",
                            "rv_lo",
                            "rv_hi",
                            "jump_share",
                        )
                    )
            del grid

    # Sampling check: does measured variance depend on the slot length? (microstructure noise)
    sig = []
    for tag in ("lockin", "clock"):
        a = pl.read_csv(RES / f"m3_{tag}_by_tau.csv")
        b = pl.read_csv(RES / f"m3_{tag}_30m_by_tau.csv")
        j = a.join(b, on=["market_type", "tau_bin"], suffix="_30m").filter(pl.col("tau_bin") >= 2)
        sig.append(
            j.group_by("market_type")
            .agg((pl.col("rv_rate") / pl.col("rv_rate_30m")).median().alias("rv_5m_over_30m"))
            .with_columns(pl.lit(tag).alias("spec"))
        )
    s = pl.concat(sig)
    s.write_csv(RES / "m3_sampling_check.csv")
    print("\n== sampling check (median ratio of 5-minute to 30-minute variance rates)")
    print(s)


if __name__ == "__main__":
    main()
