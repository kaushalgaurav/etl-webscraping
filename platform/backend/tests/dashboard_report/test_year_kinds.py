"""Calendar and April–March years are different periods; a part year is never compared."""
import pandas as pd
import pytest

from app.modules.dashboard import projection
from app.modules.dashboard_report import frame as fr
from tests.dashboard import helpers


def S(year, period=None):
    return fr.Slice(f"{year}|{period}" if period else year, year, year, period, {"year": year})


def test_previous_of_calendar_year():
    opts = [S("2018"), S("2019"), S("2018-2019")]
    assert fr.previous_slice(opts, S("2019")).year == "2018"
    assert fr.previous_slice(opts, S("2018-2019")) is None


def test_trend_stays_in_one_kind():
    opts = [S("2018"), S("2019"), S("2018-2019"), S("2019-2020")]
    assert [s.year for s in fr.trend_slices(opts, S("2019"))] == ["2018", "2019"]
    assert [s.year for s in fr.trend_slices(opts, S("2019-2020"))] == ["2018-2019", "2019-2020"]


def test_part_year_has_no_previous_and_is_no_ones_previous():
    part = S("2024 (till April)")
    opts = [S("2023"), part, S("2025")]
    assert fr.previous_slice(opts, part) is None
    assert fr.previous_slice(opts, S("2025")) is None
    assert [s.year for s in fr.trend_slices(opts, S("2025"))] == ["2023", "2025"]
    assert [s.year for s in fr.trend_slices(opts, part)] == ["2024 (till April)"]


def test_website_only_year_is_labelled_no_hmis_data():
    df = helpers.merged_frame()
    extra = df.iloc[:1].copy()
    extra["report_year_hmis"] = None
    extra["period_hmis"] = None
    extra["year"] = "2026-2027"
    extra["web_x_y"] = 1.0
    labels = [s.label for s in fr.slices(pd.concat([df, extra], ignore_index=True))]
    assert any(label.endswith("(no HMIS data)") for label in labels)
    assert not any("Website data only" in label for label in labels)


def test_projection_skips_part_year():
    p = projection.project([("2020", 1.0), ("2021", 2.0), ("2022", 3.0), ("2023 (till April)", 90.0)], "")
    assert p.n == 3 and p.labels == ["2023", "2024"] and p.values == pytest.approx([4.0, 5.0])


def test_projection_uses_one_kind():
    pts = [("2019", 50.0), ("2019-2020", 1.0), ("2020-2021", 2.0), ("2021-2022", 3.0)]
    p = projection.project(pts, "")
    assert p.n == 3 and p.labels[0] == "2022-2023"
