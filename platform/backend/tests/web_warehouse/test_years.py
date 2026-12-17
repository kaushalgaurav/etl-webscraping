from datetime import date

import pytest

from app.models import WebClean
from app.modules.scraping import importer
from app.modules.scraping.service import ScanRequestError
from app.modules.web_warehouse import schema, service, years
from app.modules.web_warehouse.years import financial_years, normalise_year

from tests.web_warehouse.helpers import new_survey, saved_table


def test_financial_years_run_to_the_current_one():
    assert financial_years(date(2026, 11, 5))[0] == "2005-2006"
    assert financial_years(date(2026, 11, 5))[-1] == "2026-2027"
    assert financial_years(date(2026, 3, 31))[-1] == "2025-2026"
    assert financial_years(date(2026, 4, 1))[-1] == "2026-2027"


@pytest.mark.parametrize("text,want", [
    ("2019-20", "2019-2020"), ("2019–20", "2019-2020"), ("2019-2020", "2019-2020"),
    ("2019/20", "2019-2020"), ("FY 2019-20", "2019-2020"), (" 2019 - 20 ", "2019-2020"),
    ("2099-00", "2099-2100"), ("1999-00", "1999-2000"),
    ("2019", None), ("2019-21", None), ("", None), (None, None), ("abc", None)])
def test_normalise_year(text, want):
    assert normalise_year(text) == want


def test_schema_names():
    assert schema.LAYERS == ("web_raw", "web_clean", "web_master")
    assert schema.is_layer_table("web_clean") and not schema.is_layer_table("web_tables")
    assert schema.COLUMN_PREFIX == "web_"


@pytest.mark.parametrize("text,year", [
    ("2019", "2019"), ("2019-20", "2019-2020"), ("FY 2019/20", "2019-2020"),
    ("1999", "1999"), ("2024 Till April", "2024 (till April)"), ("2024\nTill", "2024 (till)"),
    ("Q2 2019", None), ("", None), ("2019-21", None), ("1989", None)])
def test_read_year(text, year):
    assert years.read_year(text) == year


def test_title_part_note():
    assert years.read_year("2024", part_note="till April") == "2024 (till April)"


def test_kinds():
    got = [years.year_kind(y) for y in ("2019", "2019-2020", "2024 (till April)", None)]
    assert got == ["calendar", "financial", "calendar", None]
    assert years.is_part_year("2024 (till April)") and not years.is_part_year("2024")
    assert years.base_year("2024 (till April)") == "2024"


def test_known_years():
    ys = years.known_years(date(2026, 12, 15))
    assert ys[:2] == ["1990", "1990-1991"] and "2026" in ys and "2026-2027" in ys


def test_save_accepts_calendar_year(db):
    s = new_survey()
    t = saved_table(db, s, ["District", "Beds"], [["Patna", "1"]], year="2019-2020")
    from app.models import ScrapeFinding
    finding = ScrapeFinding(column_names=["District", "Beds"])
    importer.check_item(finding, {"place_column": "District", "state_name": "Bihar", "year": "2003"})
    with pytest.raises(ScanRequestError, match="Year must look like 2019 or 2019-2020"):
        importer.check_item(finding, {"place_column": "District", "state_name": "Bihar", "year": "2003-05"})


def test_years_route_lists_both_kinds():
    from fastapi.testclient import TestClient
    from app.main import app
    got = TestClient(app).get("/warehouse/web/years").json()
    assert "2003" in got and "2003-2004" in got


def test_clean_keeps_calendar_year(db):
    s = new_survey()
    t = saved_table(db, s, ["District", "Year", "Beds"], [["Patna", "2019", "5"]],
                    year=None, year_column="Year")
    service.build_clean(db, survey_id=s)
    assert {r.year for r in db.query(WebClean).filter_by(web_table_id=t.id)} == {"2019"}


def test_future_years_are_not_years():
    assert years.read_year("9999") is None and years.read_year("2100-2101") is None
    assert years.read_year(str(date.today().year)) == str(date.today().year)


def test_title_month_completes_a_bare_till():
    assert years.read_year("2024 Till", part_note="till April") == "2024 (till April)"


def test_clean_keeps_numeric_looking_and_part_years(db):
    """Clean's number parsing must not turn a Year column of 2000, 2001… into 2000.0 or drop a part year."""
    s = new_survey()
    rows = [[d, str(2000 + i % 24), str(i)] for i, d in enumerate(["Patna", "Gaya"] * 30)]
    rows += [["Patna", "2024 (till April)", "7"], ["Gaya", "2024 (till April)", "8"]]
    t = saved_table(db, s, ["District", "Year", "Beds"], rows, year=None, year_column="Year")
    service.build_clean(db, survey_id=s)
    got = {r.year for r in db.query(WebClean).filter_by(web_table_id=t.id)}
    assert got == {str(y) for y in range(2000, 2024)} | {"2024 (till April)"}


def test_long_part_notes_read_back_unchanged():
    """Review: notes like '(till 30th April)' were written but never read back, so Save refused them."""
    for note in ("till 30th April", "upto Dec 2024", "till end of April", "till 31.03.2024", "provisional"):
        written = years.read_year("2024", part_note=note)
        assert written == f"2024 ({note})"
        assert years.read_year(written) == written
        assert years.read_year("2023-24", part_note=note) == f"2023-2024 ({note})"


def test_part_note_is_capped_to_fit_the_year_column():
    written = years.read_year("2019-2020", part_note="till the end of the month of September as reported")
    assert len(written) <= 40 and years.read_year(written) == written
    assert written.startswith("2019-2020 (till the end")


def test_future_year_limit_matches_the_save_list():
    """Review: read_year allowed next year while the Save list stopped at this one."""
    for today in (date(2026, 12, 15), date(2026, 2, 1)):
        known = set(years.known_years(today))
        for text in ("2025", "2026", "2027", "2025-26", "2026-27", "2027-28"):
            got = years.read_year(text, today=today)
            assert got is None or got in known, (today, text, got)
        assert years.read_year("2026", today=today) == "2026"
    assert years.read_year("2026-27", today=date(2026, 12, 15)) == "2026-2027"
    assert years.read_year("2026-27", today=date(2026, 2, 1)) is None


def test_excel_float_year_reads_as_a_year():
    assert years.read_year("2000.0") == "2000" and years.read_year(2019.0) == "2019"
    assert years.read_year("2019.5") is None


def test_clean_still_blanks_placeholders_in_the_year_column():
    """Review: the year marker hid '-' and 'NA' from normalize_nulls."""
    import pandas as pd
    frame = pd.DataFrame({service.ROW: [1, 2, 3], service.YEAR: ["2019", "-", "NA"], "beds": ["1", "2", "3"]})
    out = service._clean_frame(frame, ["normalize_nulls", "coerce_numeric"])
    assert out[service.YEAR].tolist()[0] == "2019" and out[service.YEAR].isna().tolist()[1:] == [True, True]
