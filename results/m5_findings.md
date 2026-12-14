# Milestone 5 findings: the one-time hold-out test (Oct–Dec 2025)

- Plan: [m5_preregistration.md](m5_preregistration.md), committed before any hold-out data was loaded (commit `3177498`).
- Pre-registered results: committed as they came out, in commit `623465c` (`m5_*` files).
- A post-hoc check, run afterwards and clearly labelled, is in the `m5_posthoc_*` files.

Fees in the hold-out trades: **0.0%** (checked), so the no-fee assumption holds.

## Pre-registered results (as-is)

36,921 new markets with frozen settings and nothing tuned.

| hypothesis | fill rule: through | fill rule: touch | verdict |
|---|---|---|---|
| **H1** surface beats naive | +$627k [602k, 654k] | +$573k [547k, 601k] | **supported** |
| **H2** surface beats const-vol | +$371k [344k, 400k] | +$332k [304k, 363k] | **supported** |
| **H3** surface is profitable | −$58.7k [−77.1k, −40.9k] | −$35.1k [−54.8k, −15.2k] | **not supported** (it lost money) |
| H4 pullback beats surface | +$50.5k [35.5k, 65.8k] | +$35.6k [17.7k, 53.2k] | supported (exploratory) |

Total P&L on the hold-out, pessimistic fills: naive −$686k, const-vol −$430k, surface −$59k, surface+pullback −$8k.

## What went wrong: the world changed

In autumn 2025 Polymarket launched **15-minute crypto up/down markets** with a new name format (`btc-updown-15m-…`). Our rule only recognised `…-up-or-down-…`, so about 23,100 of them were labelled **"other"** (slow news markets).

- None of these markets existed in Jan–Sep 2025, so no earlier result was affected.
- The const-vol strategy suffered most: it quoted these fast markets with a slow-market volatility number and lost about $400k on them.

This is a classic out-of-sample failure: **a hand-written rule silently stopped matching reality.** The pre-registered numbers are the honest record of what would have happened live.

## Post-hoc check (not pre-registered)

The classifier was fixed to also recognise `-updown-`. Settings and surface are unchanged.

| hypothesis | through | touch |
|---|---|---|
| H1 surface beats naive | +$667k [640k, 694k] ✔ | +$619k [589k, 651k] ✔ |
| H2 surface beats const-vol | +$34.9k [18.7k, 53.0k] ✔ | +$49.9k [30.1k, 73.4k] ✔ |
| H3 surface is profitable | −$19.2k [−29.6k, −9.1k] ✘ | +$11.0k [−5.4k, 28.9k] ✘ (not significant) |
| H4 pullback beats surface | +$10.9k [6.4k, 15.1k] ✔ | −$10.6k [−25.2k, 2.8k] ✘ |

A second post-hoc rerun after milestone 6 also stops quoting past the 0.01/0.99 cap (`m5_capfix_*`). Surface loses less (−$11.3k pessimistic, +$14.2k optimistic, still not significant), and H1, H2 and the conclusions below are unchanged. Details in [m6_findings.md](m6_findings.md).

## Conclusions across milestones 4 and 5

1. **Volatility-aware quoting beats a fixed spread, every time.** It held in tuning, validation and hold-out, under both fill rules, by $40k–$670k depending on the sample. This is the project's strongest result.
2. **The volatility surface beats a single volatility number out of sample.** In September this was only borderline (p ≈ 0.05–0.07). On the 12× larger hold-out it's clearly significant, both as pre-registered and after the fix.
3. **We have not found a profitable market maker using trades-only data.** The surface strategy lost money on the hold-out under pessimistic fills. Under optimistic fills it was about break-even (+$11k, CI includes zero) after the classifier fix. The September profit didn't generalise.
4. **Pulling back near the close helps when the volatility estimate might be wrong** (it limited the damage from misclassified markets), but it isn't reliably better otherwise.
5. **A process lesson:** the most damaging error in the whole project wasn't a maths mistake. It was a market-labelling rule that broke when the platform changed. A live system needs a monitor such as "how many markets fall into each kind this week?" to catch this immediately.

## Why we don't claim more

- Fills are modelled from trades, with no order book and no queue position. Both rules are approximations.
- The new 15-minute markets are a different regime from anything in the fit data, even after the fix.
- The post-hoc result was produced after seeing the pre-registered one, so it's evidence, not proof.
