"""Download the study-period and hold-out trade files from Hugging Face.

Study period:  2025-01-01 .. 2025-09-30  (used to build and tune everything)
Hold-out:      2025-10-01 .. 2025-12-31  (touched once, at the very end)

Both are before Polymarket's Feb 2026 fee/rebate change, so market rules are
the same throughout. Run:  uv run python scripts/download_data.py [study|holdout|all]
"""

import sys

from huggingface_hub import snapshot_download

from pmmm.data.polymarket_v1 import CACHE_DIR, REPO_ID

PATTERNS = {
    "study": [f"daily_aligned/2025_{m:02d}_*.parquet" for m in range(1, 10)],
    "holdout": [f"daily_aligned/2025_{m:02d}_*.parquet" for m in range(10, 13)],
}


def main() -> None:
    which = sys.argv[1] if len(sys.argv) > 1 else "study"
    patterns = PATTERNS["study"] + PATTERNS["holdout"] if which == "all" else PATTERNS[which]
    path = snapshot_download(
        REPO_ID,
        repo_type="dataset",
        allow_patterns=patterns,
        cache_dir=str(CACHE_DIR),
        max_workers=4,
    )
    print(path)


if __name__ == "__main__":
    main()
