import numpy as np
import polars as pl
import pytest

from pmmm.vol.grid import build_grid, effective_resolution


def _trades(rows: list[tuple[str, int, float]]) -> pl.DataFrame:
    return pl.DataFrame(rows, schema=["condition_id", "block_timestamp", "p_event"], orient="row")


def test_effective_resolution_finds_lock_in_point() -> None:
    t = _trades(
        [
            ("a", 0, 0.50),
            ("a", 100, 0.99),  # touches the lock level...
            ("a", 200, 0.90),  # ...but comes back, so not resolved yet
            ("a", 300, 0.985),  # locks in here for good
            ("a", 400, 0.999),
            ("b", 0, 0.40),
            ("b", 50, 0.01),  # No wins
            ("c", 0, 0.50),
            ("c", 10, 0.60),  # never locks -> excluded
        ]
    )
    out = effective_resolution(t).sort("condition_id")
    assert out["condition_id"].to_list() == ["a", "b"]
    assert out["t_star"].to_list() == [300, 50]
    assert out["winner_side"].to_list() == [1, -1]


def test_grid_forward_fills_and_measures_changes() -> None:
    t = _trades([("a", 0, 0.5), ("a", 650, 0.6)])
    ends = pl.DataFrame({"condition_id": ["a"], "t_end": [1200]})
    g = build_grid(t, ends, dt_s=300)
    # Slots 0..3; changes for slots 1, 2, 3. The price moves in slot 2 (650 s).
    assert g.height == 3
    assert g["r_p"].to_list() == pytest.approx([0.0, 0.1, 0.0])
    expected = np.log(0.6 / 0.4) - np.log(1.0)
    assert g["r_logit"][1] == pytest.approx(expected)
    assert g["traded"].to_list() == [False, True, False]
    # tau is measured from the start of each slot's interval to t_end.
    assert g["tau_h"].to_list() == pytest.approx([1200 / 3600, 900 / 3600, 600 / 3600])
    assert g["p0"].to_list() == pytest.approx([0.5, 0.5, 0.6])


def test_grid_ignores_trades_after_end() -> None:
    t = _trades([("a", 0, 0.5), ("a", 400, 0.7), ("a", 2000, 0.99)])
    ends = pl.DataFrame({"condition_id": ["a"], "t_end": [600]})
    g = build_grid(t, ends, dt_s=300)
    assert g["r_p"].sum() == pytest.approx(0.2)
