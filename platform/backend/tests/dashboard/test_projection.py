"""Straight-line projections with a 90% prediction interval."""
import pytest

from app.modules.dashboard import projection


def test_straight_line_projects_exactly():
    p = projection.project([("2016-2017", 70.0), ("2017-2018", 72.0), ("2018-2019", 74.0)], "%")
    assert p.slope == pytest.approx(2.0) and p.r2 == pytest.approx(1.0) and p.n == 3
    assert p.labels == ["2019-2020", "2020-2021"] and p.values == pytest.approx([76.0, 78.0])
    assert p.low == pytest.approx(p.values) and p.high == pytest.approx(p.values)


def test_noisy_series_below_r2_gate_gives_none():
    assert projection.project([("2016", 10.0), ("2017", 30.0), ("2018", 9.0), ("2019", 31.0)], "") is None


def test_percent_clamped_and_count_not_negative():
    up = projection.project([("2016", 90.0), ("2017", 95.0), ("2018", 99.0)], "%")
    assert max(up.values + up.high) <= 100.0
    down = projection.project([("2016", 20.0), ("2017", 10.0), ("2018", 1.0)], "")
    assert min(down.values + down.low) >= 0.0


def test_too_few_points_or_bad_years():
    assert projection.project([("2017", 1.0), ("2018", 2.0)], "") is None
    assert projection.project([("Latest", 1.0), ("Now", 2.0), ("Then", 3.0)], "") is None


def test_gaps_between_years_use_real_years():
    p = projection.project([("2014-2015", 60.0), ("2016-2017", 64.0), ("2017-2018", 66.0)], "%")
    assert p.slope == pytest.approx(2.0) and p.labels[0] == "2018-2019"


def test_last_six_points_only():
    pts = [(str(2000 + i), 100.0 - i * 10) for i in range(4)] + [(str(2004 + i), 10.0 + i) for i in range(6)]
    assert projection.project(pts, "").n == 6
