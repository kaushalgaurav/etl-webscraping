"""Ordinary government spreadsheets, read with nobody to correct them (final review findings).
A table the rules can't read with confidence is skipped with its reason; data is never merged
into the wrong figure or place, and never silently thrown away."""
import io

import numpy as np
import pandas as pd

from app.modules.sectors import figures, reading

STATES = ["Bihar", "Kerala", "Goa", "Punjab", "Assam"]


def _csv(df):
    return df.to_csv(index=False).encode()


def _xlsx(sheets: dict, header=True) -> bytes:
    b = io.BytesIO()
    with pd.ExcelWriter(b) as w:
        for name, df in sheets.items():
            df.to_excel(w, sheet_name=name, index=False, header=header)
    return b.getvalue()


def _read(files):
    return figures.assemble([figures.SourceFile(n, i, reading.read_tables(n, c)) for i, (n, c) in enumerate(files)])


def test_two_files_with_default_sheet_names_stay_two_figures():
    years = list(range(2015, 2022))
    lit = pd.DataFrame([[s, *np.linspace(60, 70, 7)] for s in STATES], columns=["State", *years])
    sex = pd.DataFrame([[s, *np.linspace(900, 950, 7)] for s in STATES], columns=["State", *years])
    out = _read([("literacy.xlsx", _xlsx({"Sheet1": lit})), ("sexratio.xlsx", _xlsx({"Sheet1": sex}))])
    assert sorted(f["name"] for f in out.figures.values()) == ["Value · literacy", "Value · sexratio"]
    assert not any("replaced" in n for n in out.notes)


def test_an_area_column_of_urban_rural_total_is_a_category_not_the_place():
    rng = np.random.default_rng(1)
    rows = [(s, a, y, round(float(rng.uniform(40, 90)), 1)) for s in STATES for a in ("Urban", "Rural", "Total")
            for y in range(2015, 2022)]
    df = pd.DataFrame(rows, columns=["State", "Area", "Year", "Literacy %"])
    out = _read([("lit.csv", _csv(df))])
    assert out.tables[0]["roles"]["State"] == "place" and out.tables[0]["roles"]["Area"] == "category"
    assert len(out.values) == len(df) and len(out.figures) == 3


def test_a_total_row_in_each_states_district_list_is_that_states_value():
    rng = np.random.default_rng(2)
    rows = []
    for s, ds in (("Bihar", ["Patna", "Gaya", "Nalanda"]), ("Kerala", ["Ernakulam", "Kollam", "Idukki"])):
        for y in range(2015, 2022):
            vals = rng.integers(100, 1000, 3)
            rows += [(s, d, y, int(v)) for d, v in zip(ds, vals)] + [(s, "Total", y, int(vals.sum()))]
    df = pd.DataFrame(rows, columns=["State", "District", "Year", "Number of beds"])
    out = _read([("beds.csv", _csv(df))])
    assert out.places["Bihar"]["level"] == "state" and out.places["Kerala"]["level"] == "state"
    assert "Total" not in out.places and len(out.values) == len(df)


def test_blank_merged_state_cells_belong_to_the_state_above():
    rows = [("Bihar", "Patna", 2020, 5), (None, "Gaya", 2020, 6), (None, "Aurangabad", 2020, 7),
            ("Maharashtra", "Pune", 2020, 8), (None, "Aurangabad", 2020, 9)]
    df = pd.DataFrame(rows, columns=["State", "District", "Year", "Number of beds"])
    out = _read([("d.csv", _csv(df))])
    assert all(p["level"] == "district" for p in out.places.values()), out.places
    assert len(out.values) == 5 and "nan" not in out.places


def test_a_numeric_age_group_column_is_a_category():
    rng = np.random.default_rng(3)
    rows = [(s, age, y, int(rng.integers(100, 1000))) for s in STATES for age in (15, 20, 25, 30, 35)
            for y in range(2015, 2022)]
    df = pd.DataFrame(rows, columns=["State", "Age group", "Year", "Number of women"])
    out = _read([("age.csv", _csv(df))])
    assert out.tables[0]["roles"]["Age group"] == "category"
    assert len(out.figures) == 5 and len(out.values) == len(df)


def test_a_table_with_conflicting_repeats_is_skipped_with_its_reason():
    df = pd.DataFrame({"State": ["Bihar", "Bihar", "Kerala"], "Year": [2020, 2020, 2020], "Beds": [5, 6, 7]})
    out = _read([("x.csv", _csv(df))])
    assert out.tables[0]["used"] is False and "more than once" in out.tables[0]["reason"]
    same = pd.DataFrame({"State": ["Bihar", "Bihar", "Kerala"], "Year": [2020, 2020, 2020], "Beds": [5, 5, 7]})
    assert _read([("y.csv", _csv(same))]).tables[0]["used"] is True        # an exact repeated row is fine


def test_two_header_rows_are_read_as_one_figure_per_top_heading():
    grid = [["Literacy by sex", None, None, None, None], ["State", "Male", None, "Female", None],
            [None, 2019, 2020, 2019, 2020], ["Bihar", 70.1, 71.0, 51.2, 52.0], ["Kerala", 96.0, 96.2, 92.0, 92.3],
            ["Goa", 92.0, 92.1, 84.0, 84.4]]
    out = _read([("sex.xlsx", _xlsx({"Sheet1": pd.DataFrame(grid)}, header=False))])
    assert sorted(f["name"] for f in out.figures.values()) == ["Female · Value · Literacy by sex", "Male · Value · Literacy by sex"]
    assert sorted(out.places) == ["Bihar", "Goa", "Kerala"] and len(out.values) == 12
    male = next(k for k, f in out.figures.items() if f["name"].startswith("Male"))
    v = out.values[(out.values["figure_key"] == male) & (out.values["place"] == "Bihar")]
    assert dict(zip(v["period"], v["value"])) == {"2019": 70.1, "2020": 71.0}


def test_a_small_table_is_not_a_view_of_a_big_one_by_coincidence():
    rng = np.random.default_rng(4)
    years = range(2015, 2022)
    big = pd.DataFrame([[s, y, *rng.integers(0, 20, 150)] for s in STATES for y in years],
                       columns=["State", "Year", *[f"Facility {i} count" for i in range(150)]])
    small = pd.DataFrame([[s, y, int(rng.integers(0, 15))] for s in STATES for y in years],
                         columns=["State", "Year", "Number of medical colleges"])
    out = _read([("facilities.csv", _csv(big)), ("colleges.csv", _csv(small))])
    used = {t["file"]: t["used"] for t in out.tables}
    assert used == {"facilities.csv": True, "colleges.csv": True}


def test_percent_written_in_the_cells_keeps_its_unit():
    df = pd.DataFrame({"State": STATES, "Year": [2020] * 5, "Full immunisation": ["69.2%", "88.1%", "90%", "75.5%", "66%"]})
    out = _read([("imm.csv", _csv(df))])
    [fig] = out.figures.values()
    assert fig["unit"] == "percent"
