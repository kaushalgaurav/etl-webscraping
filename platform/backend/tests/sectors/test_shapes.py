"""The same numbers written in every shape a spreadsheet comes in must give the same figures (spec §5.15).
Each case is checked value by value against the numbers the file was made from; a shape that can't be
read must say so, never show something else."""
import io
from datetime import date

import numpy as np
import pandas as pd
import pytest

from app.modules.sectors import figures, reading, shape
from tests.sectors.conftest import at, upload
from tests.sectors.fake_assistant import FakeAssistant

STATES = ["Bihar", "Kerala", "Goa", "Assam", "Punjab", "Odisha", "Gujarat", "Rajasthan"]
YEARS = list(range(2015, 2025))
_rng = np.random.default_rng(5)
BEDS = {(s, str(y)): float(_rng.integers(1000, 9000)) for s in STATES for y in YEARS}
NURSES = {(s, str(y)): float(_rng.integers(100, 900)) for s in STATES for y in YEARS}


def csv(rows, columns=None) -> bytes:
    return pd.DataFrame(rows, columns=columns).to_csv(index=False, header=columns is not None).encode()


def xlsx(rows, merge=()) -> bytes:
    from openpyxl import Workbook
    book = Workbook()
    for r in rows:
        book.active.append(r)
    for m in merge:
        book.active.merge_cells(m)
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()


def read(name, content, helper=None):
    return figures.assemble([figures.SourceFile(name, 0, reading.read_tables(name, content, helper))])


def got(out, word=None) -> dict:
    """{(place, year): value} of the figure whose name starts with `word`."""
    [key] = [k for k, f in out.figures.items() if word is None or f["name"].startswith(word)]
    v = out.values[out.values["figure_key"] == key]
    return {(p, y): x for p, y, x in zip(v["place"], v["period"], v["value"])}


Y = [str(y) for y in YEARS]
both = lambda s: [*(BEDS[s, y] for y in Y), *(NURSES[s, y] for y in Y)]  # noqa: E731
over_years = lambda a, b: [a, *[None] * (len(Y) - 1), b, *[None] * (len(Y) - 1)]  # noqa: E731
TWO = {
    "a row per state and year": csv([(s, y, BEDS[s, y], NURSES[s, y]) for s in STATES for y in Y],
                                    ["State", "Year", "Beds", "Nurses"]),
    "two heading rows, merged": xlsx([["State", *over_years("Beds", "Nurses")], [None, *YEARS, *YEARS],
                                      *([s, *both(s)] for s in STATES)], ["B1:K1", "L1:U1", "A1:A2"]),
    "two heading rows, repeated": xlsx([["State", *["Beds"] * 10, *["Nurses"] * 10], ["State", *YEARS, *YEARS],
                                        *([s, *both(s)] for s in STATES)]),
    "years above, figures below": xlsx([[None, *[v for y in YEARS for v in (y, None)]], ["State", *["Beds", "Nurses"] * 10],
                                        *([s, *[v for y in Y for v in (BEDS[s, y], NURSES[s, y])]] for s in STATES)]),
    "a title, a number row": xlsx([["Health resources"], [], ["State", *over_years("Beds count", "Nurses count")],
                                   [None, *YEARS, *YEARS], list(range(1, 22)), *([s, *both(s)] for s in STATES)]),
    "the year inside the heading": csv([(s, *both(s)) for s in STATES],
                                       ["State", *(f"Beds {y}" for y in Y), *(f"Nurses ({y})" for y in Y)]),
    "states over figures": xlsx([["Year", *[v for s in STATES for v in (s, None)]], [None, *["Beds", "Nurses"] * 8],
                                 *([int(y), *[v for s in STATES for v in (BEDS[s, y], NURSES[s, y])]] for y in Y)]),
    "states across, figures down": csv([(y, n, *(d[s, y] for s in STATES)) for n, d in (("Beds", BEDS), ("Nurses", NURSES)) for y in Y],
                                       ["Year", "Indicator", *STATES]),
}


@pytest.mark.parametrize("name", TWO)
def test_every_value_lands_on_its_own_figure_place_and_year(name):
    out = read("d.xlsx" if TWO[name][:2] == b"PK" else "d.csv", TWO[name])
    assert len(out.figures) == 2, [f["name"] for f in out.figures.values()]
    assert got(out, "Beds") == BEDS and got(out, "Nurses") == NURSES
    assert sorted(out.places) == sorted(STATES) and all(p["level"] == "state" for p in out.places.values())


def test_states_across_with_an_extra_total_column():
    rows = [(y, *(BEDS[s, y] for s in STATES), sum(BEDS[s, y] for s in STATES)) for y in Y]
    out = read("beds.csv", csv(rows, ["Year", *STATES, "Sum of all"]))
    assert got(out) == BEDS
    assert any("Sum of all" in n for n in out.tables[0]["notes"])


def test_all_india_among_the_states_across_is_india():
    rows = [(y, *(BEDS[s, y] for s in STATES), 77.0) for y in Y]
    out = read("beds.csv", csv(rows, ["Year", *STATES, "All India"]))
    assert out.places["India"]["level"] == "india" and got(out)["India", "2020"] == 77.0


@pytest.mark.parametrize("corner", ["State", None])
def test_numbers_that_look_like_years_are_still_numbers(corner):
    beds = {(s, str(y)): 1995.0 + i + (y - 2015) for i, s in enumerate(STATES) for y in YEARS}
    out = read("beds.xlsx", xlsx([[corner, *YEARS], *([s, *(int(beds[s, y]) for y in Y)] for s in STATES)]))
    assert got(out) == beds


# --- months -----------------------------------------------------------------------------------------

MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
done_in = lambda s, y, m: 100.0 * (STATES.index(s) + 1) + 10 * (y - 2015) + (m * 7) % 5  # noqa: E731


class Says:
    def __init__(self, way=None):
        self.way = way

    def over_year(self, measures):
        return {m: self.way for m in measures} if self.way else {}

    def layout(self, *_a):
        return None


@pytest.mark.parametrize("written", [
    lambda y, m: f"{MONTHS[m - 1]} {y}", lambda y, m: f"{MONTHS[m - 1]}-{y % 100}", lambda y, m: f"{y}-{m:02d}",
    lambda y, m: f"{m:02d}/{y}", lambda y, m: date(y, m, 1).isoformat()])
@pytest.mark.parametrize("way,total", [("total", True), (None, False)])
def test_months_become_years(written, way, total):
    rows = [(s, written(y, m), done_in(s, y, m)) for s in STATES for y in YEARS for m in range(1, 13)]
    out = read("t.csv", csv(rows, ["State", "Month", "Tests done"]), Says(way))
    for (s, y), v in got(out).items():
        months = [done_in(s, int(y), m) for m in range(1, 13)]
        assert v == pytest.approx(sum(months) if total else np.mean(months))
    assert len(out.values) == len(STATES) * len(YEARS)
    [f] = out.figures.values()
    assert f["name"].endswith("(yearly total)" if total else "(average over the year)")


def test_a_year_with_months_missing_is_left_out_and_said():
    rows = [(s, f"{y}-{m:02d}", done_in(s, y, m)) for s in STATES for y in (2022, 2023, 2024) for m in range(1, 13)
            if (y < 2024 or m <= 4) and not (s == "Goa" and y == 2023 and m == 6)]
    out = read("t.csv", csv(rows, ["State", "Month", "Tests done"]), Says("total"))
    assert {y for _s, y in got(out)} == {"2022", "2023"} and ("Goa", "2023") not in got(out)
    assert any("2024 has fewer months" in w for w in out.tables[0]["warnings"])


def test_april_to_march_months_make_financial_years():
    months = [(y + (m > 12), (m - 1) % 12 + 1) for y in (2021, 2022, 2023) for m in range(4, 16)]
    rows = [(s, f"{y}-{m:02d}", done_in(s, y, m)) for s in STATES for y, m in months]
    assert {y for _s, y in got(read("t.csv", csv(rows, ["State", "Month", "Tests done"])))} == \
        {"2021-2022", "2022-2023", "2023-2024"}


def test_counts_that_run_up_through_the_year_are_not_added_up():
    rows = [(s, y, m, 50.0 * m * (i + 1)) for i, s in enumerate(STATES) for y in YEARS for m in MONTHS_RUN]
    out = read("t.csv", csv(rows, ["State", "Year", "Month", "Tests done"]), Says("total"))
    assert got(out)["Kerala", "2020"] == 50.0 * 12 * 2


MONTHS_RUN = range(1, 13)


def test_quarters_and_month_names_beside_a_year():
    for names in (["Q1", "Q2", "Q3", "Q4"], MONTHS):
        rows = [(s, y, n, done_in(s, y, k)) for s in STATES for y in YEARS for k, n in enumerate(names, 1)]
        out = read("t.csv", csv(rows, ["State", "Year", "Period", "Tests done"]), Says("total"))
        assert got(out)["Goa", "2018"] == pytest.approx(sum(done_in("Goa", 2018, k) for k in range(1, len(names) + 1)))


@pytest.mark.parametrize("text,year,start", [("Jan 2022", "2022", 1), ("2022-01", "2022", 1), ("Q3 2021", "2021", None),
                                              ("Apr-Jun 2020", "2020", 4), ("15/08/2021", "2021", 8), ("2019-20", None, None),
                                              ("Kerala", None, None), ("Mayurbhanj", None, None), ("12", None, None)])
def test_pieces_of_a_year(text, year, start):
    p = shape.read_part(text)
    assert (p.year if p else None) == year and (p.start_month if p else None) == start


# --- what can't be read says so ----------------------------------------------------------------------

def test_one_row_per_person_is_refused_with_the_reason():
    rows = [(f"P{i}", STATES[i % 8], 20 + i % 50, "Yes" if i % 3 else "No") for i in range(300)]
    out = read("survey.csv", csv(rows, ["Person ID", "State", "Age", "Attended school"]))
    assert out.figures == {} and out.tables[0]["reason"] == reading.PERSON


def test_columns_nothing_tells_apart_are_left_out_and_said():
    out = read("d.xlsx", xlsx([["State", "Year", "Beds", "Beds", "Nurses"],
                               *([s, int(y), BEDS[s, y], 1 + BEDS[s, y], NURSES[s, y]] for s in STATES for y in Y)]))
    assert [f["name"] for f in out.figures.values()] == ["Nurses"]
    assert "share one heading (Beds)" in out.tables[0]["warnings"][0]


def test_a_serial_number_is_not_a_figure():
    out = read("d.csv", csv([(i + 1, s, 2020, BEDS[s, "2020"]) for i, s in enumerate(STATES)], ["S.No.", "State", "Year", "Beds"]))
    assert [f["name"] for f in out.figures.values()] == ["Beds"]


# --- the assistant helps where the rules aren't sure ---------------------------------------------------

CLINICS = csv([(f"Clinic {i}", y, 100.0 * i + y - 2015) for i in range(1, 13) for y in YEARS], ["Clinic", "Year", "Patients"])


def test_places_that_are_not_on_the_list_are_found_by_the_assistant(client, sector_id, assistant):
    fake = assistant(FakeAssistant(layout={"Clinic": "place", "Year": "period"}))
    status = upload(client, sector_id, [("clinics.csv", CLINICS)])
    assert status["summary"]["figures"]["count"] == 1 and status["summary"]["places"]["count"] == 12
    v = client.post(f"{at(sector_id)}/view", json={"place": "Clinic 3", "year": "2020"}).json()
    assert v["cards"][0]["value"] == 305 and v["warnings"] == []
    asked = [t for t in fake.asked if t.startswith("Sheet:")]
    client.post(f"{at(sector_id)}/rebuild")
    assert len([t for t in fake.asked if t.startswith("Sheet:")]) == len(asked) == 1      # remembered


@pytest.mark.parametrize("answer", [
    {"heading_rows": 99}, {"heading_rows": 1, "place_column": 2}, {"heading_rows": 3, "title_rows": 4},
    {"heading_rows": 1, "place_column": 40, "period_column": -3}, {"title_rows": 5, "heading_rows": 1}])
def test_a_wrong_answer_never_makes_the_reading_worse(client, sector_id, assistant, answer):
    assistant(FakeAssistant(layout=answer))
    status = upload(client, sector_id, [("clinics.csv", CLINICS)])
    assert status["status"] == "ready" and status["summary"]["figures"]["count"] == 12
    assert "one place" in status["summary"]["warnings"][0]
    assert client.get(f"{at(sector_id)}/export.csv").text.count(",actual,") == 12 * len(YEARS)


def test_titles_the_rules_do_not_recognise_are_found_by_the_assistant(client, sector_id, assistant):
    rows = [["Prepared by", "Health cell", 12], ["Checked by", "Audit", 7], ["Clinic", "Year", "Patients"],
            *([f"Clinic {i}", y, 100 * i + y - 2015] for i in range(1, 13) for y in YEARS)]
    assistant(FakeAssistant(layout={"title_rows": 2, "heading_rows": 1, "place_column": 0, "period_column": 1}))
    status = upload(client, sector_id, [("c.xlsx", xlsx(rows))])
    assert status["summary"]["places"]["count"] == 12 and status["summary"]["figures"]["count"] == 1, status["summary"]
    v = client.post(f"{at(sector_id)}/view", json={"place": "Clinic 3", "year": "2020"}).json()
    assert v["cards"][0]["value"] == 305


def test_without_the_assistant_the_build_works_and_is_asked_again_later(client, sector_id, assistant):
    assistant(FakeAssistant(down=True))
    status = upload(client, sector_id, [("clinics.csv", CLINICS)])
    assert status["status"] == "ready" and status["summary"]["classification"]["complete"] is False


def test_an_ordinary_sheet_is_never_shown_to_the_assistant(client, sector_id, assistant):
    fake = assistant(FakeAssistant())
    upload(client, sector_id, [("d.csv", TWO["a row per state and year"])])
    assert not any(t.startswith("Sheet:") for t in fake.asked)


def test_a_file_that_cannot_be_read_tells_why(client, sector_id):
    rows = [(f"P{i}", STATES[i % 8], 20 + i % 50) for i in range(100)]
    status = upload(client, sector_id, [("survey.csv", csv(rows, ["Person ID", "State", "Age"]))])
    assert status["status"] == "failed" and "one person" in status["latest_build"]["error"]
