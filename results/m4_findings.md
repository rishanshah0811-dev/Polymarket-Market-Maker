# Milestone 4 findings: does the volatility surface make a better market maker?

Produced by `scripts/run_m4_backtest.py` (log: `m4_run_log.txt`). Results repeat byte for byte between runs.

## Set-up (decided before seeing results)

| split | markets (first trade in) | used for |
|---|---|---|
| fit | Jan–Jun 2025 (4,892 markets) | estimate the volatility surface, using only the *scheduled* close time (no look-ahead) |
| tune | Jul–Aug 2025 (6,272) | pick each strategy's settings |
| valid | Sep 2025 (3,058: 2,646 up/down, 347 other, 65 deadline) | one run per strategy, reported as-is |
| hold-out | Oct–Dec 2025 | untouched; final test in milestone 5 |

Games are excluded because the data has no reliable clock for them. Fees were zero on all these markets in 2025 (checked in the data).

**Four strategies,** each given the same tuning budget:

- **naive:** fixed spread in cents (12 settings)
- **const_vol:** Avellaneda–Stoikov in log-odds with one volatility number per market kind (21 settings)
- **surface:** the same, but volatility comes from the surface by price level and time left (21 settings)
- **surface_pullback:** surface, plus it stops quoting near the end (3 settings)

That's **57 variants per fill rule**, all logged in `m4_*_tuning_log.csv`.

**Two fill rules bracket the truth:**

- **through** (pessimistic): we're filled only if a trade goes strictly past our price.
- **touch** (optimistic): we're also filled when a trade happens exactly at our price.

## Results on validation (Sep 2025)

| strategy | fill rule | fills | traded ($) | P&L ($) | P&L per $100 traded |
|---|---|---|---|---|---|
| naive | through | 52,083 | 502k | **−38,902** | −7.75 |
| const_vol | through | 14,455 | 143k | −829 | −0.58 |
| surface | through | 8,579 | 85k | +2,446 | +2.88 |
| surface_pullback | through | 4,483 | 45k | +2,803 | +6.19 |
| naive | touch | 98,524 | 750k | −36,651 | −4.88 |
| const_vol | touch | 49,800 | 300k | +647 | +0.22 |
| surface | touch | 42,619 | 230k | +3,860 | +1.68 |
| surface_pullback | touch | 5,283 | 56k | +4,083 | +7.24 |

**Paired comparisons** (same markets, cluster bootstrap, 95% CI):

| comparison | through | touch |
|---|---|---|
| surface − naive | **+$41.3k** [34.6k, 48.4k] | **+$40.5k** [33.2k, 48.0k] |
| surface − const_vol | +$3.3k [−0.8k, 7.4k], p≈0.05 | +$3.2k [−0.9k, 7.4k], p≈0.07 |
| pullback − surface | +$0.4k [−0.6k, 1.2k] | +$0.2k [−2.8k, 2.9k] |

## What we can and can't claim

1. **The ranking held in every split and under both fill rules: surface ≥ const_vol ≫ naive.** It held on the tuning months as well as validation, so this is the robust result.
2. **Most of the gain comes from avoiding adverse selection.** The naive maker captured $123k of spread but gave most of it back within 60 seconds (markout −$37k), plus more by settlement. That's the textbook picture of being picked off.
3. **The surface's advantage over a single volatility number is positive but only borderline significant** (p ≈ 0.05–0.07). It's suggestive, not proven.
4. **Absolute profitability isn't established.** With the pessimistic fill rule, every strategy *lost* money on the tuning months (best: −$1.4k). The September profits could partly be luck. Profit came from deadline and "other" markets; up/down markets were roughly break-even.
5. **The tuning always chose the widest spread on offer** (c = 9, κ = 2). P&L rose steadily as the spread widened, so in this set-up the best policy is to "trade rarely, only when someone pays a lot". The grid was widened once and the optimum moved to the new edge again. We stopped there rather than keep chasing, and say so here.
6. **Pulling back near the end didn't add a significant benefit** on top of the surface.

## Why the backtest is conservative, and where it could be wrong

- **No order book:** fair value comes from recent buyer- and seller-initiated trade prices, which go stale. A real market maker watching the live book would be picked off less. Milestone 6 (live paper trading on the order book) is the real test.
- **No queue position:** the true fill rate is somewhere between the two rules.
- **No market impact:** we assume our quotes don't change anyone else's behaviour.
- **Small samples in places:** only 65 deadline markets in validation.
