# Polymarket Market Maker

How fast do prediction-market prices move as the answer gets close, and can a market maker use that to lose less money to better-informed traders? I measured the first question on 19,043 Polymarket markets (Jan–Sep 2025), then tested the second on 36,921 markets that were held back until the end (Oct–Dec 2025) and on Polymarket's live order book. No account, real money or orders were used at any point; everything is paper trading on public data.

## In short

- I built a volatility surface: how much prices move in log-odds, by price, time left and market type, split into smooth moves and jumps. Near the end it rises very steeply. In deadline markets an hour in the last 15 minutes carries about 270 times the variance of an hour three weeks out, so quotes should be about 16 times wider.
- The surface sets the quote width in an Avellaneda–Stoikov market maker written in log-odds. This was backtested against a fixed spread and a single-volatility version by replaying every trade, under a pessimistic and an optimistic fill rule.
- The hold-out test was pre-registered. Settings and hypotheses were frozen and committed (`3177498`) before the hold-out data was opened, and the results were committed as they came out (`623465c`). Surface quoting beat the fixed spread by $573–627k and the single-volatility version by $332–371k, with 95% confidence intervals above zero.
- No strategy was reliably profitable. The surface version lost $35–59k on the hold-out, and that result is reported as it came out. A mislabelled set of new 15-minute markets caused most of the damage, and the fixes are shown separately as post-hoc.
- Live paper trading on Polymarket's WebSocket feed (194 markets, Nov 2026) gave the same ranking. Going through it market by market found two bugs that thousands of backtest markets had averaged away: a 0.99 price cap and a filter that let football matches in.

Python (polars, numba, NumPy), a live order book with record and replay, market-level bootstrap for every comparison, and 42 tests (`make check`).

![Variance per hour against hours left, by market type](results/readme_volatility.png)

The closer a market gets to resolving, the faster its price moves. The slope differs by market type: news and deadline markets speed up gradually, while sports and crypto markets stay calm until their final hours.

![Hold-out P&L by strategy, pre-registered and after fixes](results/readme_holdout.png)

On markets the models had never seen, quoting with the volatility surface lost a small fraction of what a fixed spread lost, but it still didn't make money. Error bars are 95% market-level bootstrap intervals.

## Results by milestone (full write-ups: `results/m3_findings.md` to `results/m6_findings.md`)

- Volatility explodes near resolution: in deadline markets, an hour in the final 15 minutes carries about 270× the variance of an hour three weeks out.
- For news-driven markets, the parameter-free Archak–Ipeirotis theory gets the **shape** right (price slope 0.6–1.0 vs 1; a time effect consistent with 1/τ) but the **level** is 4–6× too low. It fails outright for games and crypto up/down markets, where information arrives in a window.
- News markets turn jumpy at the end (about 65% of variance from jumps in the final 15 minutes); crypto up/down markets stay mostly smooth.
- Checked against simulations: the method finds no time effect where none exists, and a naive jump estimator that reported 67% jumps in jump-free data was caught and fixed.
- **Market-making backtest** (3,058 validation markets, Sep 2025; fit Jan–Jun, tune Jul–Aug; two fill rules; 57 variants each): volatility-surface quoting beat a fixed-spread maker by about $41k (95% CI $34–48k), mostly by avoiding adverse selection. Its edge over constant-volatility quoting was positive but borderline significant (p ≈ 0.05–0.07), and absolute profitability isn't established (all strategies lost money in the tuning months under pessimistic fills).
- **Pre-registered hold-out test** (36,921 new markets, Oct–Dec 2025, frozen settings): surface quoting beat the fixed spread by $573–627k and constant-volatility quoting by $332–371k (95% CIs above zero), but **lost money overall** (−$35k to −$59k). Diagnosed a label-drift failure (Polymarket's new 15-minute markets used a new name format). A clearly labelled post-hoc fix kept both comparisons significant, and the surface came out about break-even under optimistic fills.
- **Live paper trading** (Polymarket's real order book, 1–4 Nov 2026, 194 markets, 29 of 80 hours captured, no orders sent): every strategy lost money (naive −$424, const-vol −$211, surface −$177, surface+pullback −$28, pessimistic fills, after settling at real outcomes). The ordering matches the hold-out, but only "pullback beats surface" is significant (+$149, 95% CI $106–195) on this small sample. Market-by-market review found two problems the aggregate backtest hid: quotes capped at 0.99 kept selling after races were called, and the live filter let football matches in. Fixed afterwards (clearly labelled post-hoc reruns): every strategy loses less (surface −$177 → −$30 live; −$19k → −$11k on the hold-out), the strategy ordering holds, and nothing becomes reliably profitable.

## The question

Theory papers (Archak & Ipeirotis 2008; Dalen 2025; Feil & Nendel 2026) predict how Polymarket prices should move as an event approaches resolution, but nobody has tested this at scale on real data. This project:

1. builds an empirical **belief-volatility surface**: volatility in log-odds as a function of price level, time to resolution and market category, split into smooth diffusion and sudden jumps;
2. feeds it into an **Avellaneda–Stoikov market maker in log-odds** and measures whether it beats a constant-volatility quoter on spread capture and markouts;
3. paper-trades it on the live order book. No real money is used.

## Data

[Polymarket-v1](https://huggingface.co/datasets/TimeSeventeen/Polymarket-v1) (Qin & Yang 2026, CC-BY-4.0): every v1 trade from 2022-11 to 2026-04, with the true aggressor side taken from on-chain records. A small sample lives in `data/sample/` so tests run offline.

## Run

```bash
uv sync
make check                               # lint + type checks + tests
uv run python scripts/download_data.py   # ~0.5 GB of trades (Jan–Sep 2025)
uv run python scripts/explore_m2.py      # milestone 2 tables and charts
uv run python scripts/run_m3_surface.py  # milestone 3 surface, theory test (~1 min, ~8 GB RAM)
cd scripts && uv run python check_m3_lockin_bias.py && cd ..  # simulation checks
uv run python scripts/run_m4_backtest.py # milestone 4 backtest (~1 min)
uv run python scripts/download_data.py holdout  # Oct–Dec 2025 (~1.1 GB)
uv run python scripts/run_m5_holdout.py posthoc  # milestone 5 (pre-registered run: commit 623465c)
uv run python scripts/run_m6_live.py --hours 24  # live paper trading (market data only, no orders)
uv run python scripts/m6_status.py               # how the latest live session is doing
uv run python scripts/run_m6_live.py --replay <session>  # replay a recorded session offline
uv run python scripts/m6_analyse.py <session>    # replay, settle at real outcomes, summarise (~1 h)
uv run python scripts/m6_analyse.py <session> capfix  # same, with both milestone-6 fixes (post-hoc)
uv run python scripts/run_m5_holdout.py capfix   # hold-out rerun with the 0.99-cap fix (post-hoc)
uv run python scripts/make_readme_figures.py      # the two charts above (from saved results)
```

## Layout

- `src/pmmm/core`: maths helpers (log-odds, etc.)
- `src/pmmm/data`: dataset download, cleaning, market table
- `src/pmmm/vol`: resolution time, price grid, volatility estimators, surface, theory
- `src/pmmm/mm`: quoting rules and the trade-replay backtest engine (numba)
- `src/pmmm/live`: live order book, Polymarket feed + recorder/replay (PMBook v1), paper trader
- `CONTRACT.md`: data format shared with the C++ feed engine
