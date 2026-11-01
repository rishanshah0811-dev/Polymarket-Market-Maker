# Milestone 3 findings: the belief-volatility surface

Data: 19,043 markets with 200+ trades (Jan–Sep 2025), turned into 27.0 million 5-minute price changes. Produced by `scripts/run_m3_surface.py` (log: `m3_run_log.txt`). Same-second trades are ordered by on-chain position, so results repeat exactly. The bias check is from `scripts/check_m3_lockin_bias.py`.

## 1. Volatility explodes as resolution approaches

Variance per hour in log-odds (`m3_lockin_by_tau.csv`):

| time left | deadline | game | other | updown |
|---|---|---|---|---|
| 10–30 days | 0.042 | 0.043 | 0.035 | 0.024 |
| 1–3 days | 0.21 | 0.12 | 0.14 | 0.011 |
| 3–12 hours | 0.74 | 0.047 | 0.67 | 0.036 |
| 30–60 min | 3.1 | 4.5 | 5.4 | 4.5 |
| 5–15 min | 11.3 | 31.1 | 23.0 | 36.7 |

In deadline markets, an hour in the last 15 minutes carries about **270×** the variance of an hour three weeks out. Volatility scales with the square root of variance, so a market maker's spread should be about **16× wider**.

## 2. Archak's theory fits news-driven markets in shape, not in level

Archak & Ipeirotis (2008) predict variance = φ(Φ⁻¹(p))² / τ, with no free parameters. A weighted regression of log variance on the two theory terms (`m3_lockin_archak_test.csv`, total variance in probability units) gives:

| kind | price-shape slope (theory 1) | time slope (theory −1) | R² | measured ÷ predicted |
|---|---|---|---|---|
| deadline | 1.04 | −0.67 | 0.76 | 5.5 |
| other | 0.63 | −0.65 | 0.96 | 3.9 |
| game | −0.88 | −0.29 | 0.42 | 0.67 |
| updown | −1.52 | −0.74 | 0.47 | 0.05 |

- **Deadline and "other" markets match the theory's shape:** vol peaks at 0.5 and rises towards the deadline. The time slope of about −0.66 looks weaker than −1, but the simulation check below shows our end-time method pulls a true −0.93 down to −0.71. So the data is consistent with the theory's 1/τ law.
- **The level is 4–6× too high.** About 12–37% of that is bid–ask noise (see the sampling check below). The rest is excess volatility: prices move more than a rational, parameter-free model says they should. The theory chart shows the excess is concentrated far from resolution and fades near the end.
- **Games and up/down markets break the theory.** Their information doesn't flow evenly through the market's life. It arrives in a window (the match, or the crypto price window), and before that the price sits still near 0.5. That's why vol is *lowest* at 0.5 for these markets (heatmaps), the opposite of the theory. They need an "information clock", not a calendar clock.

## 3. News markets get jumpier at the end; crypto markets stay smooth

Share of variance from jumps (bipower, refresh-time version):

- Deadline: 64% in the final 5–15 min, 22% at 1–3 h, about 0% at 3–12 h.
- Other: 66% → 25% → 5%.
- Up/down (clock version, no look-ahead): 13% at 30–60 min, rising to 52% in the last 15 min. The active window is mostly smooth, like Bitcoin itself.
- Jump shares far from resolution are close to 0 but rest on sparse trading (4–10% of slots traded), so treat them as rough.

## 4. Robustness checks (what could have fooled us)

| check | result | meaning |
|---|---|---|
| **Look-ahead in the end time:** null world with constant vol, same pipeline | time slope **+0.09** (vs about −0.66 in data) | Our method doesn't create the "vol rises at the end" result. |
| Same, Archak world | true end: −0.93; lock-in end: −0.71 | The method makes the slope *weaker*, so the real effect is if anything understated. |
| **Stale prices and bipower:** naive version in a jump-free world | showed **67%** "jumps" | Naive bipower is badly biased when slots go untraded. We switched to refresh-time bipower, which shows 2–8% in jump-free worlds. |
| **Bid–ask noise:** 5-min vs 30-min sampling | 5-min variance is 12–37% higher (11% for up/down on the clock) | Levels are slightly inflated by noise; slopes and rankings aren't affected. |
| Winner from lock-in vs official outcome | 99.7% agree | The lock-in definition picks the right side. |

## 5. What this means for the market maker (milestone 4)

1. Quote width must depend on **time left**, and very strongly: about 16× from weeks out to the final 15 minutes in deadline markets.
2. Use **market kind** as a state. For up/down markets and games, use the scheduled window as the clock, not time-to-close.
3. In the final hour of news-driven markets, most risk is **jumps**. Widening the spread doesn't fully cover jumps, so the strategy should also cap inventory, or step back from quoting entirely, close to the end.

## Limitations

- The lock-in end time uses future prices. It's fine for describing the past, but the live market maker must use a clock it can know.
- Trade prices, not mid-prices: bid–ask bounce adds noise (quantified above).
- One period (Jan–Sep 2025). Oct–Dec 2025 is held back for a single final test.
- Market kinds come from simple rules on the market's name and may misclassify some markets.
