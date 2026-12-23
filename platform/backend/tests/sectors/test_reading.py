"""Reading a sector file by itself (spec §5.4): header rows, layouts, column roles, bounds,
derived columns and units. Views, periods from titles and figures across files: test_figures.py."""
from pathlib import Path

import pandas as pd
import pytest

from app.modules.sectors import reading

SAMPLE = Path(__file__).with_name("fixtures") / "ihme_data.xlsx"


@pytest.fixture(scope="module")
def sample():
    return {t.sheet: t for t in reading.read_tables("ihme_data.xlsx", SAMPLE.read_bytes())}


def test_the_sample_gives_three_tables(sample):
    assert sorted(sample) == ["Data", "State x Cause", "Trend by Year"]


def test_data_sheet_is_long_with_every_role(sample):
    t = sample["Data"]
    assert t.layout == "long"
    assert t.roles == {"Location ID": "place_code", "Location": "place", "Cause": "category", "Year": "period",
                       "Deaths (% of all deaths)": "value", "Upper bound": "high", "Lower bound": "low"}
    assert t.bounds == {"Deaths (% of all deaths)": {"low": "Lower bound", "high": "Upper bound"}}
    assert len(t.records) == 5376
    row = t.records.iloc[0]
    assert row["measure"] == "Deaths (% of all deaths)" and row["place"] == "India"
    assert row["period"] == "2010" and dict(row["cats"]) == {"Cause": "Maternal and neonatal disorders"}
    assert row["low"] <= row["value"] <= row["high"]
    assert t.units["Deaths (% of all deaths)"] == "fraction"


def test_trend_sheet_is_wide_by_period_and_its_change_column_is_derived(sample):
    t = sample["Trend by Year"]
    assert t.layout == "wide"
    assert t.roles["Change 2010–23 (pp)"] == "derived"
    assert sum(1 for r in t.roles.values() if r == "period_heading") == 14
    assert len(t.records) == 384 * 14
    assert set(t.records["period"]) == {str(y) for y in range(2010, 2024)}


def test_state_by_cause_finds_its_header_row_below_the_title(sample):
    t = sample["State x Cause"]
    assert t.layout == "matrix"
    assert t.columns[0] == "Location" and "Maternal hemorrhage" in t.columns
    assert any("Year switch" in line and "2010" in line for line in t.title_rows)
    assert len(t.records) == 32 * 12
    assert t.records["period"].isna().all()          # filled from the title (test_figures.py)
    assert set(dict(c)["Category"] for c in t.records["cats"]) >= {"Maternal hemorrhage", "Maternal disorders"}


def _one(df: pd.DataFrame, name="t.csv"):
    return reading.read_frame(name, "t", df, [])


def test_units_from_header_words_and_values():
    df = pd.DataFrame({"State": ["Bihar", "Kerala", "Assam"], "Year": [2020, 2020, 2020],
                       "Coverage %": [55.0, 92.5, 70.1], "Share of births": [0.4, 0.9, 0.7],
                       "Population": [1.0e8, 3.4e7, 3.1e7], "Budget (Rs lakh)": [10.0, 20.0, 30.0],
                       "IMR per 1000 live births": [38.0, 6.0, 36.0], "Score": [1.0, 2.0, 3.0]})
    t = _one(df)
    assert t.units == {"Coverage %": "percent", "Share of births": "fraction", "Population": "count",
                       "Budget (Rs lakh)": "money", "IMR per 1000 live births": "rate", "Score": "number"}


def test_a_bound_is_attached_only_when_it_brackets_its_value():
    df = pd.DataFrame({"State": ["Bihar", "Kerala", "Assam"], "Year": [2020] * 3,
                       "Rate": [5.0, 6.0, 7.0], "Upper": [4.0, 7.0, 8.0], "Lower": [4.0, 5.0, 6.0]})
    t = _one(df)
    assert t.bounds == {"Rate": {"low": "Lower"}}
    assert t.roles["Upper"] == "value"


def test_place_column_found_by_its_values_without_a_place_heading():
    df = pd.DataFrame({"Name": ["Bihar", "Kerala", "Assam", "Goa"], "Year": ["2019-20"] * 4, "Value": [1, 2, 3, 4]})
    t = _one(df)
    assert t.roles["Name"] == "place" and t.roles["Year"] == "period"
    assert set(t.records["period"]) == {"2019-2020"}


def test_a_table_with_several_measures_and_no_period_is_long_not_matrix():
    df = pd.DataFrame({"State": ["Bihar", "Kerala", "Assam"], "Population": [1, 2, 3],
                       "Literacy rate %": [61.8, 94.0, 72.2], "Sex ratio": [918, 1084, 958]})
    t = _one(df)
    assert t.layout == "long"
    assert sorted(set(t.records["measure"])) == ["Literacy rate %", "Population", "Sex ratio"]


def test_csv_files_are_read():
    content = b"State,Year,Coverage %\nBihar,2020,55\nKerala,2020,92\n"
    [t] = reading.read_tables("cov.csv", content)
    assert t.layout == "long" and len(t.records) == 2


def test_a_file_that_cannot_be_read_says_so():
    tables = reading.read_tables("broken.xlsx", b"not a spreadsheet")
    assert tables == []
