"""Does our method *create* the 1/tau pattern? A check on simulated markets.

Our "lock-in" end time T* is found using future prices. That could fake a
"volatility rises near the end" result. So we run the exact same pipeline on
two simulated worlds where we know the truth:

  archak - prices follow Archak's model: variance really does grow like 1/tau,
           so the tau slope should come out near -1.
  null   - log-odds take a random walk with CONSTANT volatility: no tau effect
           at all, so an honest method should find a tau slope near 0.

Neither world has jumps, so the measured jump share also shows how much "fake
jumpiness" comes from stale prices (slots where nobody traded).

If the null world also gives a slope near -1, our real-data result is an artefact.
Run:  uv run python scripts/check_m3_lockin_bias.py
"""

from pathlib import Path

import numpy as np
import polars as pl
from scipy.stats import norm

from pmmm.vol.grid import build_grid, effective_resolution
from pmmm.vol.surface import add_buckets, per_market_cell_sums, surface

import run_m3_surface as m3  # reuse the same regression

RES = Path(__file__).resolve().parent.parent / "results"
N_MARKETS, HOURS, STEP_MIN = 2000, 240, 5


def simulate(world: str, seed: int) -> pl.DataFrame:
    rng = np.random.default_rng(seed)
    steps = HOURS * 60 // STEP_MIN
    dt_h = STEP_MIN / 60
    t_s = np.arange(1, steps + 1) * STEP_MIN * 60
    tau = HOURS - np.arange(1, steps + 1) * dt_h
    z = np.cumsum(np.sqrt(dt_h) * rng.standard_normal((N_MARKETS, steps)), axis=1)
    if world == "archak":
        p = norm.cdf(z / np.sqrt(np.maximum(tau, 1e-9)))
        p[:, -1] = (z[:, -1] > 0).astype(float)
    else:
        p = 1 / (1 + np.exp(-0.3 * z))
    keep = rng.random((N_MARKETS, steps)) < 0.5  # trades happen in about half the slots
    keep[:, -1] = True
    ids = np.repeat([f"{world}{i}" for i in range(N_MARKETS)], steps).reshape(N_MARKETS, steps)
    ts = np.broadcast_to(t_s, (N_MARKETS, steps))
    return pl.DataFrame(
        {
            "condition_id": ids[keep],
            "block_timestamp": ts[keep].astype(np.int64),
            "p_event": np.clip(np.round(p[keep], 3), 0.001, 0.999),
        }
    )


def run(world: str, use_true_end: bool) -> dict[str, float]:
    trades = simulate(world, seed=7)
    if use_true_end:
        ends = trades.group_by("condition_id").agg(pl.lit(HOURS * 3600).alias("t_end"))
    else:
        ends = effective_resolution(trades).select("condition_id", pl.col("t_star").alias("t_end"))
    grid = build_grid(trades, ends, dt_s=300).with_columns(pl.lit(world).alias("market_type"))
    keys = ["market_type", "p_bin", "tau_bin"]
    cells = surface(per_market_cell_sums(add_buckets(grid), keys), keys, dt_h=1 / 12, n_boot=50)
    row = m3.archak_test(cells, min_slots=500, col="rv_p_rate").row(0, named=True)
    return {
        "world": world,
        "end_time_used": "true T" if use_true_end else "lock-in T*",
        "markets_used": ends.height,
        "b1_price_shape": row["b1_price_shape"],
        "b2_tau": row["b2_tau"],
        "obs_over_pred": row["obs_over_pred"],
        "jump_share": float(
            1
            - np.nansum(cells["bv_rate"].to_numpy() * cells["slots"].to_numpy())
            / np.nansum(cells["rv_rate"].to_numpy() * cells["slots"].to_numpy())
        ),
    }


def main() -> None:
    out = pl.DataFrame([run("archak", True), run("archak", False), run("null", False)])
    out.write_csv(RES / "m3_lockin_bias_check.csv")
    with pl.Config(tbl_cols=-1, float_precision=3):
        print(out)


if __name__ == "__main__":
    main()
