# Polymarket Market Maker

Measuring how volatile prediction-market prices are, and using that to make markets better.

**Status:** milestone 2 of 6 (data exploration) complete. See `results/m2_findings.md`.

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
```

## Layout

- `src/pmmm/core`: maths helpers (log-odds, etc.)
- `src/pmmm/data`: dataset download and cleaning
- `CONTRACT.md`: data format shared with the C++ feed engine
