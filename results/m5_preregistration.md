# Milestone 5 pre-registration: the one-time hold-out test

Written and committed **before** the hold-out data (Oct–Dec 2025) was loaded or looked at. The git commit time of this file is the proof.

## Data

- Trades from `daily_aligned/2025_10_*` to `2025_12_*` (standard yes/no markets).
- Markets: first trade between 2025-10-01 and 2025-12-31, at least 200 trades, kind in {updown, deadline, other}, scheduled close after the first trade and on or before 2026-01-01 00:00 UTC, and a known outcome.
- Outcome = the official winner if present, otherwise the side the price locked in on (milestone 3 rule).
- Same universe filters as milestone 4. **Nothing is tuned on this data.**

## Frozen inputs (no changes allowed)

- Volatility surface and constant-vol numbers: refit with the milestone 4 code on the same Jan–Jun 2025 fit markets (deterministic, so identical).
- Strategy settings: the best variant per strategy from `m4_through_tuning_log.csv` and `m4_touch_tuning_log.csv`:

| strategy | settings (same for both fill rules) |
|---|---|
| naive | half-spread 0.12, κ = 1 |
| const_vol | c = 9, κ = 2 |
| surface | c = 9, κ = 2 |
| surface_pullback | c = 9, κ = 2, stop 3 h before close |

- All other settings: holding time 5 min, size 100 shares, inventory limit 500, latency 5 s, fair-value freshness 30 min, tick 0.01, fees 0. (If the data shows non-zero fees, they're reported, not modelled.)

## Hypotheses and tests

Paired cluster bootstrap over markets, 2,000 resamples, seed 0. Reported for both fill rules.

- **H1 (main):** surface P&L > naive P&L.
- **H2:** surface P&L > const_vol P&L.
- **H3:** surface P&L > 0 (cluster bootstrap CI on total P&L).
- **H4 (exploratory):** surface_pullback P&L > surface P&L.

A hypothesis is "supported" if the 95% CI is entirely above zero. Otherwise it's reported as "not supported", whatever the point estimate.

## Commitments

- Run once. Results reported in full, including failures.
- If a bug is found afterwards, the fix and **both** sets of results will be reported.
