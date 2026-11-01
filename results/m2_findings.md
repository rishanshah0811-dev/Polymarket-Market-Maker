# Milestone 2 findings: first look at the data

Study period: 2025-01-01 to 2025-09-30, standard yes/no markets (`daily_aligned/`).
Produced by `scripts/explore_m2.py`. Numbers come from `m2_summary_by_type.csv`.

## Size

- **25.9 million trades** across **44,275 markets**.
- **19,839 markets** have at least 200 trades. This is the universe used for volatility work, and it covers 24.7M trades.

| kind | markets | trades | volume ($M) | median trades | median life (h) | resolved Yes |
|---|---|---|---|---|---|---|
| updown | 14,812 | 8.5M | 297 | 307 | 10.7 | 50.9% |
| other | 16,226 | 7.3M | 859 | 35 | 31.1 | 38.5% |
| game | 10,895 | 5.2M | 967 | 159 | 27.2 | 44.5% |
| deadline | 2,342 | 4.9M | 793 | 634 | 606 | 29.2% |

## Things we learned (and what we'll do about them)

1. **The listed `close_at` time is unreliable.** For sports games it's often about a week after the match. For up/down markets, 85% of markets keep trading after it, at 0.999 or 0.001 (people collecting leftovers). → We won't use `close_at` as "the moment the outcome is known". Milestone 3 defines an **effective resolution time** instead: the first moment after which the price stays beyond 0.98 or below 0.02 until the end.
2. **Prices do reach the answer before the end.** In busy markets, the last traded price is on the winning side 98–100% of the time, and above 0.95 or below 0.05 in 92–99% of markets. So the effective-resolution definition is workable.
3. **Deadline markets resolve "No" most of the time (29% Yes),** and lots of trading happens at prices near zero. This matches the longshot-bias literature. Extreme prices also need care on the log-odds scale.
4. **Each kind trades on a different clock.** Up/down trades cluster in the last ~1–2 hours, games in the last ~2–20 hours, and deadline/other markets over days to weeks. → The volatility surface must be built **per market kind**.
5. **Most markets are thin.** The median "other" market has only 35 trades. → The 200-trade minimum keeps the measurements meaningful.

## Honest caveat

The effective resolution time uses future prices, so it's fine for *measuring* the surface after the fact. A live market maker can't know it in advance, so milestone 4 must use a time it *can* know: the scheduled clock for up/down markets and games, and the deadline for deadline markets.
