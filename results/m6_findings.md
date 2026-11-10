# Milestone 6 findings: live paper trading (1–4 November 2026)

Session `20261101_122841`. No orders were sent and no account was used. The program read Polymarket's public order book and simulated what each strategy would have done, using the settings frozen in milestone 4 (nothing re-tuned).

Numbers come from `scripts/m6_analyse.py`, which replays the recorded feed, settles every market at its real outcome, and writes `per_market.csv`, `totals.csv`, `by_kind.csv` and `summary.json` in `results/m6_live/20261101_122841/`.

## What was captured

- **80 hours** of session, **29.2 hours** actually recorded. The laptop slept 66 times; the feed reconnected by itself each time (143 reconnects). Anything that happened during a gap is simply missing.
- **194 markets**: 138 crypto up/down (44 of them 5- or 15-minute markets), 17 deadline, 27 other (mostly US midterm markets) and 12 football matches that slipped through the filter (see below).
- 12.6M order-book updates and 23,822 trades.
- **189 of 194 markets have now resolved** and are settled at $1/$0. The other 5 (three senate "by margin" markets, one senate map, one ceasefire) are still open and are marked at their last mid.

## Results (all 194 markets, after settlement)

| strategy | pessimistic fills | optimistic fills | fills (pess.) |
|---|---|---|---|
| naive (fixed spread) | **−$424** | −$466 | 763 |
| const_vol | −$211 | −$255 | 444 |
| surface | −$177 | −$224 | 330 |
| surface + pullback | **−$28** | −$32 | 43 |

Paired differences, resampling markets (95% intervals):

| comparison | pessimistic | optimistic | verdict |
|---|---|---|---|
| surface − naive | +$247 [−632, +1,309] | +$241 [−663, +1,343] | right sign, **not significant** |
| surface − const_vol | +$34 [−514, +547] | +$31 [−510, +533] | **no detectable difference** |
| pullback − surface | +$149 [+106, +195] | +$192 [+148, +242] | **significant** |

Every strategy lost money, the same as the hold-out test. The ordering (naive worst, pullback best) also matches the hold-out. But with 194 markets and one market dominating (below), only the pullback result is statistically clear. Three days of live data can't confirm or refute the $300k+ gaps seen across 37,000 hold-out markets; it can only say they aren't contradicted.

## Where the money went

**1. Crypto up/down markets: most of the loss, and where the strategies differ.**

| | naive | const_vol | surface | pullback |
|---|---|---|---|---|
| P&L (pessimistic) | −$310 | −$103 | −$100 | −$4 |
| spread capture | −$705 | −$273 | −$40 | +$5 |
| markets traded (of 138) | 74 | 56 | 46 | 2 |

Spread capture is the P&L measured against the order-book microprice at the moment of the fill. Naive lost $705 that way, meaning its quotes were regularly stale and got picked off. The surface strategy, which widens near expiry, lost only $40 on that measure; most of its loss came from positions it still held when the market resolved.

A single 15-minute Bitcoin market (`btc-updown-15m-1793601900`) cost naive $369 and const_vol $177 under pessimistic fills, while the surface strategies didn't trade it at all. That one market is most of the naive-vs-surface gap, which is why the interval is so wide.

**2. Election and other "locked" markets: a small, identical loss for every strategy.**

In the midterm markets, naive, const_vol and surface made *exactly* the same trades and each lost about $5 per market (−$66 total in "other"). The pattern is always a full 500-share position losing exactly one cent per share. The cause is in the quoting code: `snap_quotes` caps every quote between 0.01 and 0.99 (`P_MIN`, `P_MAX` in `quoting.py`). Once a race was called and the real price sat above 0.99 (some markets trade in 0.001 steps there), our ask was stuck at 0.99, below the true price. Anyone wanting the near-certain winner bought from us until we hit the 500-share limit, and settlement at $1 cost $0.01 a share.

Both the live run and the backtest quote until the market's *scheduled* close, which for these markets came after the result was already clear. So this cap probably cost the backtest money too, wherever trades printed above 0.99; that cost hasn't been measured. Live trading made it visible because the election markets locked in above 0.99 while the session was watching them. It's documented here and **not** fixed in any numbers, live or backtest.

**3. Football matches that shouldn't have been there.** Slugs like `ucl-por-nap-2026-11-04-por` ("will Porto win?") are Yes/No markets, so they passed the live filter, which only excluded slugs with `-vs-`, spreads, totals and so on. The research excludes games. Naive and const_vol lost $30–37 on them; the surface strategies didn't trade them. Removing them changes no conclusion (`no_sports` rows in `summary.json`).

## Checks

- **Replay matches live.** Replaying the recorded feed produces fills within 2% of the live run (763 vs 751 for naive, pessimistic). The small gap comes from timestamps: live used the time each message was processed, replay uses the time it was received, and that occasionally moves a fill across the 5-second latency line.
- **The live final tally was missing some positions.** When a market had ended but not yet resolved, its book was often empty, so there was no price to mark it at, and the live snapshot skipped those positions entirely, including their cash. That's why the live `final.csv` (naive −$385) differs from the settled totals above (naive −$424). The settled totals are the correct ones.
- **No look-ahead.** Settings were frozen from milestone 4, and outcomes were only looked up after the session ended.

## What this adds to the project

1. On a real order book with real latency, the **ordering of strategies matches the backtest and hold-out**: fixed spreads get picked off, volatility-aware quoting gets picked off far less, and stepping back before expiry is the safest.
2. **Nothing was profitable**, again. Market making on Polymarket with public data alone doesn't produce an edge in this setup, and the project says so plainly.
3. Going live exposed **two problems** that the backtest results hid: quoting after the answer is effectively known (the 0.99 cap) and a market filter that let football matches in. Looking market by market at a small live sample made both obvious, where they were buried in aggregate numbers across thousands of markets.

## Limitations

- 29 hours of data, 194 markets. Wide intervals.
- Fills are simulated from public trades; queue position is unknown (hence two fill rules).
- Only the Yes token's trades are used.
- 5 markets are still unresolved and marked at their last mid.

## Next steps (not done)

- Stop quoting once the price locks in beyond 0.98/0.02 (the effective resolution rule from milestone 3), or pull a side when the book has moved past the 0.01/0.99 cap. Then measure how much the cap cost the backtest.
- Exclude football match slugs in the live filter.
- Rerun on an always-on machine for a full, gap-free week, with these two fixes pre-registered first.
