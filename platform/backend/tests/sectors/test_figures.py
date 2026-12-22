"""Figures across a sector's files (spec §5.4): views skipped, periods and places from titles or
file names, stable keys, the newest file winning on overlaps, and place levels."""
from pathlib import Path

import pandas as pd
import pytest

from app.modules.sectors import figures, reading

SAMPLE = Path(__file__).with_name("fixtures") / "ihme_data.xlsx"


def _file(name, tables, order):
    return figures.SourceFile(name=name, order=order, tables=tables)


def _csv(name, df, order=0):
    content = df.to_csv(index=False).encode()
    return _file(name, reading.read_tables(name, content), order)


@pytest.fixture(scope="module")
def sample():
    tables = reading.read_tables("ihme_data.xlsx", SAMPLE.read_bytes())
    return figures.assemble([_file("ihme_data.xlsx", tables, 0)])


def test_only_the_data_sheet_is_used_and_the_others_are_views(sample):
    used = {t["sheet"]: t for t in sample.tables}
    assert used["Data"]["used"] is True
    assert used["Trend by Year"]["used"] is False
    assert used["Trend by Year"]["reason"] == "a view of ihme_data.xlsx · Data"
    assert used["State x Cause"]["used"] is False
    assert used["State x Cause"]["reason"] == "a view of ihme_data.xlsx · Data"
    assert used["State x Cause"]["period_from"] == "title"


def test_twelve_figures_thirty_two_places_fourteen_years(sample):
    assert len(sample.figures) == 12
    assert len(sample.places) == 32
    assert sorted(sample.values["period"].unique()) == [str(y) for y in range(2010, 2024)]
    names = {f["name"] for f in sample.figures.values()}
    assert "Maternal hemorrhage · Deaths (% of all deaths)" in names
    fig = next(f for f in sample.figures.values() if f["name"].startswith("Maternal hemorrhage"))
    assert fig["unit"] == "fraction" and fig["period_kind"] == "calendar" and not fig["snapshot"]
    assert fig["categories"] == {"Cause": "Maternal hemorrhage"}
    v = sample.values
    assert v["low"].notna().all() and (v["low"] <= v["value"]).all() and (v["value"] <= v["high"]).all()
    assert len(v) == 5376 and set(v["source"]) == {"ihme_data.xlsx"}


def test_place_levels(sample):
    p = sample.places
    assert p["India"]["level"] == "india"
    assert p["Bihar"]["level"] == "state" and p["Bihar"]["state_id"] == 10
    assert p["Jammu & Kashmir and Ladakh"]["level"] == "other"
    assert p["Other Union Territories"]["level"] == "other"


def test_a_figure_key_depends_on_what_it_is_not_on_the_file():
    df = pd.DataFrame({"State": ["Bihar", "Kerala"], "Year": [2020, 2020], "Coverage %": [55.0, 92.0]})
    a = figures.assemble([_csv("a.csv", df)])
    b = figures.assemble([_csv("renamed.csv", df)])
    assert list(a.figures) == list(b.figures)


def test_generic_value_columns_are_qualified_by_their_table():
    one = pd.DataFrame({"State": ["Bihar", "Kerala"], "Year": [2020, 2020], "Value": [1.0, 2.0]})
    two = pd.DataFrame({"State": ["Bihar", "Kerala"], "Year": [2020, 2020], "Value": [7.0, 9.0]})
    out = figures.assemble([_csv("Teachers.csv", one), _csv("Schools.csv", two, 1)])
    assert sorted(f["name"] for f in out.figures.values()) == ["Value · Schools", "Value · Teachers"]


def test_one_sheet_per_year_gives_one_figure_with_both_years(tmp_path):
    path = tmp_path / "cov.xlsx"
    with pd.ExcelWriter(path) as w:
        pd.DataFrame({"State": ["Bihar", "Kerala"], "Coverage %": [50.0, 90.0]}).to_excel(w, sheet_name="2021", index=False)
        pd.DataFrame({"State": ["Bihar", "Kerala"], "Coverage %": [55.0, 91.0]}).to_excel(w, sheet_name="2022", index=False)
    out = figures.assemble([_file("cov.xlsx", reading.read_tables("cov.xlsx", path.read_bytes()), 0)])
    assert len(out.figures) == 1
    assert sorted(out.values["period"].unique()) == ["2021", "2022"]


def test_period_from_the_file_name():
    df = pd.DataFrame({"State": ["Bihar", "Kerala"], "Coverage %": [50.0, 90.0]})
    out = figures.assemble([_csv("coverage_2019-20.csv", df)])
    assert set(out.values["period"]) == {"2019-2020"}
    assert out.tables[0]["period_from"] == "file name"


def test_place_from_the_file_name_and_none_at_all():
    df = pd.DataFrame({"Year": [2019, 2020], "Coverage %": [50.0, 52.0]})
    out = figures.assemble([_csv("Kerala coverage.csv", df)])
    assert set(out.values["place"]) == {"Kerala"} and out.places["Kerala"]["level"] == "state"
    other = figures.assemble([_csv("coverage.csv", df)])
    assert set(other.values["place"]) == {"coverage"} and other.places["coverage"]["level"] == "other"


def test_a_table_with_no_period_anywhere_is_a_snapshot():
    df = pd.DataFrame({"State": ["Bihar", "Kerala"], "Coverage %": [50.0, 90.0]})
    out = figures.assemble([_csv("coverage.csv", df)])
    [fig] = out.figures.values()
    assert fig["snapshot"] is True


def test_the_newest_file_wins_where_two_files_overlap():
    old = pd.DataFrame({"State": ["Bihar", "Bihar"], "Year": [2020, 2021], "Coverage %": [50.0, 55.0]})
    new = pd.DataFrame({"State": ["Bihar", "Bihar"], "Year": [2021, 2022], "Coverage %": [60.0, 65.0]})
    out = figures.assemble([_csv("old.csv", old, 0), _csv("new.csv", new, 1)])
    got = out.values.set_index("period")
    assert got.loc["2020", "value"] == 50.0 and got.loc["2020", "source"] == "old.csv"
    assert got.loc["2021", "value"] == 60.0 and got.loc["2021", "source"] == "new.csv"
    assert "1 of 2 values of old.csv are replaced by new.csv" in out.notes


def test_districts_are_looked_up_in_their_own_state():
    df = pd.DataFrame({"State": ["Bihar", "Maharashtra", "Bihar"], "District": ["Aurangabad", "Aurangabad", "Patna"],
                       "Year": [2020] * 3, "Coverage %": [50.0, 60.0, 70.0]})
    out = figures.assemble([_csv("d.csv", df)])
    ids = {p["unique_id"] for p in out.places.values()}
    assert len(out.places) == 3 and None not in ids and len(ids) == 3
    assert {"Aurangabad (Bihar)", "Aurangabad (Maharashtra)", "Patna"} == set(out.places)


def test_at_most_the_figure_limit(monkeypatch):
    monkeypatch.setattr(figures, "MAX_FIGURES", 2)
    df = pd.DataFrame({"State": ["Bihar", "Kerala"], "Year": [2020, 2020], "A %": [1.0, 2.0], "B %": [3.0, 4.0],
                       "C %": [5.0, 6.0]})
    out = figures.assemble([_csv("x.csv", df)])
    assert len(out.figures) == 2
    assert any("left out" in n for n in out.notes)
