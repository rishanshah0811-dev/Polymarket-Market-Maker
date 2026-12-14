"""The two charts at the top of the README, drawn from saved results (no raw data needed).

  results/readme_volatility.png  how fast prices move vs time left (milestone 3)
  results/readme_holdout.png     hold-out P&L per strategy, 95% market-bootstrap CIs (milestone 5)

Usage: uv run python scripts/make_readme_figures.py
"""

from __future__ import annotations

from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import polars as pl
from run_m3_surface import TAU_MID

RES = Path("results")
LABELS = {
    "updown": "crypto up/down",
    "game": "sports games",
    "deadline": 'deadline ("by date X?")',
    "other": "news / elections / other",
}
STRATS = [
    ("naive", "fixed spread"),
    ("const_vol", "constant volatility"),
    ("surface", "volatility surface"),
    ("surface_pullback", "surface + pull back near close"),
]


def volatility() -> None:
    by_tau = pl.read_csv(RES / "m3_lockin_by_tau.csv")
    fig, ax = plt.subplots(figsize=(7, 4.2))
    for t, label in LABELS.items():
        s = by_tau.filter((pl.col("market_type") == t) & (pl.col("slots") >= 500)).sort("tau_bin")
        x = TAU_MID[s["tau_bin"].to_numpy()]
        ax.plot(x, s["rv_rate"], marker="o", label=label)
        ax.fill_between(x, s["rv_lo"], s["rv_hi"], alpha=0.2)
    ax.set_xscale("log")
    ax.set_yscale("log")
    ax.invert_xaxis()
    ax.set_xlabel("hours left until the market resolves (log scale)")
    ax.set_ylabel("variance per hour in log-odds (log scale)")
    ax.set_title(
        "Prices move far faster as resolution nears\n19,043 markets, Jan–Sep 2025, 95% CIs"
    )
    ax.legend(frameon=False)
    ax.grid(alpha=0.3, which="major")
    fig.tight_layout()
    fig.savefig(RES / "readme_volatility.png", dpi=150)
    plt.close(fig)


def boot_total(pnl: np.ndarray, n: int = 2000, seed: int = 0) -> tuple[float, float, float]:
    rng = np.random.default_rng(seed)
    w = rng.multinomial(pnl.size, np.full(pnl.size, 1 / pnl.size), size=n)
    tot = w @ pnl
    return float(pnl.sum()), float(np.percentile(tot, 2.5)), float(np.percentile(tot, 97.5))


def holdout() -> None:
    runs = [("m5", "pre-registered run"), ("m5_capfix", "after post-hoc fixes")]
    fig, ax = plt.subplots(figsize=(7.5, 4.2))
    y = np.arange(len(STRATS))
    h = 0.38
    for k, (prefix, label) in enumerate(runs):
        vals = [
            boot_total(pl.read_csv(RES / f"{prefix}_through_per_market_{s}.csv")["pnl"].to_numpy())
            for s, _ in STRATS
        ]
        tot = np.array([v[0] for v in vals]) / 1e3
        err = np.array([[v[0] - v[1], v[2] - v[0]] for v in vals]).T / 1e3
        pos = y + (k - 0.5) * h
        ax.barh(pos, tot, h, xerr=err, capsize=3, label=label, color=["#c44e52", "#4c72b0"][k])
        for p, t, lo in zip(pos, tot, tot - err[0], strict=True):
            ax.text(lo - 10, p, f"{t:,.0f}k", va="center", ha="right", fontsize=8)
    ax.set_yticks(y, [name for _, name in STRATS])
    ax.invert_yaxis()
    ax.axvline(0, color="black", lw=0.8)
    ax.set_xlim(-820, 60)
    ax.set_xlabel("total paper P&L, $ thousands (pessimistic fills)")
    ax.set_title(
        "Out-of-sample test: 36,921 markets, Oct–Dec 2025\n"
        "settings frozen before the data was opened"
    )
    ax.legend(frameon=False, loc="lower left")
    fig.tight_layout()
    fig.savefig(RES / "readme_holdout.png", dpi=150)
    plt.close(fig)


if __name__ == "__main__":
    volatility()
    holdout()
