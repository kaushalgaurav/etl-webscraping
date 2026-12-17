"""Year-to-year jumps too large and too broad to be real (a recording change, e.g. Measles
replaced by the MR vaccine in 2019-20) are marked so Nima says so instead of ranking them."""
import pandas as pd

from app.modules.agent.query import breaks

FULL = "Full year (Apr–Mar)"


def _frame(before: list[float], after: list[float], name: str = "x", extra: dict | None = None) -> pd.DataFrame:
    rows = []
    for i, (a, b) in enumerate(zip(before, after)):
        for year, value in (("2018-2019", a), ("2019-2020", b)):
            rows.append({"district_id": i, "year": year, "period": FULL, name: value,
                         **{k: v[i][year] for k, v in (extra or {}).items()}})
    return pd.DataFrame(rows)


def test_a_count_that_falls_tenfold_everywhere_is_a_jump():
    frame = _frame([1000.0] * 12, [100.0] * 12)
    note = breaks.year_jump(frame, "x", kind="count", unit="", average_only=False)
    assert note is not None
    assert "12,000" in note and "1,200" in note and "2018-2019" in note and "2019-2020" in note
    assert "recorded" in note


def test_a_real_change_is_not_a_jump():
    frame = _frame([1000.0] * 12, [1400.0] * 12)
    assert breaks.year_jump(frame, "x", kind="count", unit="", average_only=False) is None


def test_a_jump_in_a_few_districts_only_is_not_a_jump():
    # the India total triples because two big districts did; the rest did not move
    frame = _frame([10_000.0, 10_000.0] + [100.0] * 10, [40_000.0, 40_000.0] + [100.0] * 10)
    assert breaks.year_jump(frame, "x", kind="count", unit="", average_only=False) is None


def test_too_few_districts_is_not_judged():
    frame = _frame([1000.0] * 3, [10.0] * 3)
    assert breaks.year_jump(frame, "x", kind="count", unit="", average_only=False) is None


def test_an_average_only_percentage_that_jumps_to_100_everywhere():
    frame = _frame([40.0 + i for i in range(12)], [99.0] * 12)
    note = breaks.year_jump(frame, "x", kind="rate", unit="%", average_only=True)
    assert note is not None and "median district" in note


def test_a_percentage_moving_a_few_points_is_not_a_jump():
    frame = _frame([40.0] * 12, [48.0] * 12)
    assert breaks.year_jump(frame, "x", kind="rate", unit="%", average_only=True) is None


def test_a_rate_with_parts_uses_its_true_total():
    parts = {"x_num": {i: {"2018-2019": 20.0, "2019-2020": 90.0} for i in range(12)},
             "x_den": {i: {"2018-2019": 100.0, "2019-2020": 100.0} for i in range(12)}}
    frame = _frame([20.0] * 12, [90.0] * 12, extra=parts)
    note = breaks.year_jump(frame, "x", kind="rate", unit="%", average_only=False)
    assert note is not None and "20.0%" in note and "90.0%" in note


def test_districts_missing_a_year_are_left_out():
    frame = _frame([1000.0] * 15, [100.0] * 15)
    frame.loc[(frame["district_id"] < 3) & (frame["year"] == "2019-2020"), "x"] = None
    note = breaks.year_jump(frame, "x", kind="count", unit="", average_only=False)
    assert note is not None and "of 12 districts" in note and "12,000" in note


def test_web_table_without_periods():
    frame = _frame([1000.0] * 12, [50.0] * 12).drop(columns=["period"])
    assert breaks.year_jump(frame, "x", kind="count", unit="", average_only=False) is not None


def test_one_year_only_has_no_jump():
    frame = _frame([1000.0] * 12, [50.0] * 12)
    frame = frame[frame["year"] == "2019-2020"]
    assert breaks.year_jump(frame, "x", kind="count", unit="", average_only=False) is None


def test_districts_already_at_the_ceiling_are_not_counted_against_a_jump():
    # half the districts were at 95% and can't rise 15 points; the other half jumped 40 -> 99
    frame = _frame([95.0] * 12 + [40.0] * 12, [100.0] * 12 + [99.0] * 12)
    assert breaks.year_jump(frame, "x", kind="rate", unit="%", average_only=True) is not None


# ---- 2026-12-16 (branch review): only years of one kind, never a part year ----

def _web(values: dict[str, float], n: int = 40) -> pd.DataFrame:
    return pd.DataFrame([{"district_id": i, "year": y, "x": v} for i in range(n) for y, v in values.items()])


def test_a_part_year_is_never_compared_with_its_full_year():
    frame = _web({"2023": 1200.0, "2024 (till April)": 300.0})
    assert breaks.year_jump(frame, "x", kind="count", unit="", average_only=False) is None


def test_calendar_and_april_march_years_are_not_paired():
    frame = _web({"2019": 1200.0, "2019-2020": 100.0})
    assert breaks.year_jump(frame, "x", kind="count", unit="", average_only=False) is None


def test_a_calendar_jump_is_found_across_april_march_years_in_between():
    frame = _web({"2018": 1000.0, "2018-2019": 5.0, "2019": 100.0})
    note = breaks.year_jump(frame, "x", kind="count", unit="", average_only=False)
    assert note and "in 2018 to" in note and "in 2019" in note and "2018-2019" not in note
