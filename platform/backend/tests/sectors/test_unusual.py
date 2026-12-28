"""Unusual years (spec §5.5): most series dip (or jump) together and come back."""
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from app.modules.sectors import figures, reading, unusual

SAMPLE = Path(__file__).with_name("fixtures") / "ihme_data.xlsx"


def _frame(series: dict[tuple[str, str], dict[int, float]]) -> pd.DataFrame:
    rows = [(k, p, str(y), y, v) for (k, p), ys in series.items() for y, v in ys.items()]
    return pd.DataFrame(rows, columns=["figure_key", "place", "period", "start_year", "value"])


def _trends(n=20, years=range(2010, 2024), seed=1, dip=None, share=1.0, back=True):
    rng = np.random.default_rng(seed)
    out = {}
    for i in range(n):
        level, slope = rng.uniform(10, 100), rng.uniform(-0.05, 0.05)
        ys = {}
        for j, y in enumerate(years):
            v = level * np.exp(slope * j) * (1 + rng.normal(0, 0.003))
            if dip is not None and i < n * share and (y == dip or (not back and y > dip)):
                v *= 0.7
            ys[y] = v
        out[("f", f"p{i}")] = ys
    return _frame(out)


def test_the_sample_marks_exactly_2020_and_2021():
    tables = reading.read_tables("ihme_data.xlsx", SAMPLE.read_bytes())
    out = figures.assemble([figures.SourceFile("ihme_data.xlsx", 0, tables)])
    found = unusual.find(out.values)
    assert found.years == ["2020", "2021"]
    assert "2020–2021 looked unusual in most figures" in found.note


def test_smooth_trends_have_no_unusual_year():
    assert unusual.find(_trends()).years == []


def test_a_dip_most_series_share_and_recover_from_is_marked():
    found = unusual.find(_trends(dip=2016, share=0.8))
    assert found.years == ["2016"] and "a dip and a bounce back" in found.note


def test_a_dip_too_few_series_share_is_not_marked():
    assert unusual.find(_trends(dip=2016, share=0.4)).years == []


def test_the_last_data_year_is_never_marked():
    assert unusual.find(_trends(dip=2023)).years == []


def test_a_lasting_shift_is_not_a_temporary_unusual_year():
    assert unusual.find(_trends(dip=2016, back=False)).years == []


def test_marks_rows_of_unusual_years():
    values = _trends(dip=2016)
    found = unusual.find(values)
    flags = unusual.flags(values, found)
    assert flags[values["period"] == "2016"].all() and not flags[values["period"] != "2016"].any()
