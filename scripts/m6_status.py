"""Show how the latest live paper-trading session is doing.

Run:  uv run python scripts/m6_status.py
"""

import json
from pathlib import Path

import polars as pl


def main() -> None:
    sessions = sorted(p for p in Path("results/m6_live").iterdir() if p.is_dir())
    if not sessions:
        print("no sessions yet")
        return
    s = sessions[-1]
    meta = json.loads((s / "session.json").read_text()) if (s / "session.json").exists() else {}
    print(f"session {s.name}  updated {meta.get('updated_utc', '?')}")
    print(f"markets followed {meta.get('markets_followed', '?')}, settled "
          f"{meta.get('markets_settled', '?')}, messages {meta.get('messages', {})}")
    f = s / "final.csv" if (s / "final.csv").exists() else s / "snapshots.csv"
    if not f.exists():
        print("no P&L snapshot yet (first one after 5 minutes)")
        return
    df = pl.read_csv(f)
    last = df.filter(pl.col("time") == df["time"].max()).sort("trader")
    with pl.Config(tbl_rows=20, float_precision=2, tbl_width_chars=160):
        print(last.drop("time"))


if __name__ == "__main__":
    main()
