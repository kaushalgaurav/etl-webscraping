"""Exact "sum" arrows (spec §5.7): a total equals the sum of its parts, checked on every row."""
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from app.modules.sectors import arrows, figures, reading

SAMPLE = Path(__file__).with_name("fixtures") / "ihme_data.xlsx"


@pytest.fixture(scope="module")
def sample():
    tables = reading.read_tables("ihme_data.xlsx", SAMPLE.read_bytes())
    return figures.assemble([figures.SourceFile("ihme_data.xlsx", 0, tables)])


def _by_name(out, name):
    return next(k for k, f in out.figures.items() if f["name"].startswith(name + " ·"))


def test_the_ten_causes_add_up_to_maternal_disorders(sample):
    found = arrows.find_sums(sample.figures, sample.values)
    total = _by_name(sample, "Maternal disorders")
    assert list(found.totals) == [total]
    parts = {sample.figures[k]["categories"]["Cause"] for k in found.totals[total]}
    assert len(parts) == 10 and "Maternal and neonatal disorders" not in parts and "Maternal hemorrhage" in parts
    arrow = next(a for a in found.arrows if a["to"] == total)
    assert arrow["kind"] == "sum" and arrow["rows_tested"] == 448 and arrow["rows_holding"] == 448


def _long(cats: dict[str, np.ndarray], places=12, years=3) -> figures.Assembled:
    rows = []
    for p in range(places):
        for y in range(years):
            for c, vals in cats.items():
                rows.append({"State": f"Place {p}", "Year": 2020 + y, "Item": c, "Number": vals[p * years + y]})
    df = pd.DataFrame(rows)
    return figures.assemble([figures.SourceFile("x.csv", 0, reading.read_tables("x.csv", df.to_csv(index=False).encode()))])


def test_a_total_row_among_many_categories():
    rng = np.random.default_rng(3)
    n = 36
    cats = {f"Item {i:02d}": rng.integers(1, 1000, n).astype(float) for i in range(25)}
    cats["Total"] = sum(cats.values())
    out = _long(cats)
    found = arrows.find_sums(out.figures, out.values)
    [total] = found.totals
    assert out.figures[total]["categories"]["Item"] == "Total" and len(found.totals[total]) == 25


def test_rounded_values_still_add_up_within_rounding():
    rng = np.random.default_rng(4)
    a, b, c = (rng.uniform(1, 9, 36) for _ in range(3))
    out = _long({"A": a.round(1), "B": b.round(1), "C": c.round(1), "All": (a + b + c).round(1)})
    found = arrows.find_sums(out.figures, out.values)
    assert len(found.totals) == 1


def test_a_sum_that_holds_on_one_row_only_is_not_an_arrow():
    rng = np.random.default_rng(5)
    a, b = rng.uniform(1, 9, 36), rng.uniform(1, 9, 36)
    c = rng.uniform(1, 9, 36)
    c[0] = a[0] + b[0]
    out = _long({"A": a, "B": b, "C": c})
    assert arrows.find_sums(out.figures, out.values).totals == {}


def test_fewer_than_ten_rows_is_not_enough():
    a, b = np.arange(1, 7, dtype=float), np.arange(2, 8, dtype=float)
    out = _long({"A": a, "B": b, "T": a + b}, places=3, years=2)
    assert arrows.find_sums(out.figures, out.values).totals == {}


def test_a_hierarchy_takes_the_direct_parts():
    rng = np.random.default_rng(6)
    d, e, c = (rng.uniform(1, 9, 36) for _ in range(3))
    b = d + e
    out = _long({"A": b + c, "B": b, "C": c, "D": d, "E": e})
    found = arrows.find_sums(out.figures, out.values)
    name = {k: f["categories"]["Item"] for k, f in out.figures.items()}
    got = {name[t]: sorted(name[p] for p in parts) for t, parts in found.totals.items()}
    assert got == {"A": ["B", "C"], "B": ["D", "E"]}
