"""Number guard: every number the model writes must come from the facts (Plan 2, Task 2)."""
from app.llm.guard import numbers_in, unsupported_numbers


def test_reads_indian_and_western_grouping():
    assert numbers_in("12,34,567 and 1,234,567") == [1234567.0, 1234567.0]


def test_lakh_crore():
    assert numbers_in("4.2 lakh births, 1.1 crore people") == [420000.0, 11000000.0]


def test_years_ignored():
    assert numbers_in("In 2024-2025 and 2023, coverage was 88.5%") == [88.5]
    assert numbers_in("for 2024-25") == []


def test_signs_and_ids():
    assert numbers_in("+6.2% and -10.0%, see KPI-26") == [6.2, -10.0]


def test_rounded_value_supported():
    assert unsupported_numbers("Coverage is 88.5%", {"value": 88.4612}) == []
    assert unsupported_numbers("Coverage is 88%", {"value": 88.4612}) == []


def test_invented_number_caught():
    assert unsupported_numbers("Coverage is 91%", {"value": 88.46}) == ["91%"]


def test_small_counts_allowed():
    assert unsupported_numbers("3 KPIs rose", {}) == []
    assert unsupported_numbers("11 KPIs rose", {}) == ["11"]


def test_lakh_display_of_a_fact_supported():
    assert unsupported_numbers("about 4.2 lakh births", {"births": 419876}) == []
    assert unsupported_numbers("9.04 crore people", [{"v": 90_412_345}]) == []


def test_numbers_inside_fact_strings_count():
    facts = {"rows": [["Bihar", "12,34,567"]], "note": "fell 10.5%"}
    assert unsupported_numbers("Bihar has 12,34,567 and fell 10.5%", facts) == []


def test_sign_of_change_may_be_dropped():
    assert unsupported_numbers("it fell by 10%", {"change_pct": -10.04}) == []


def test_flipped_sign_caught():
    assert unsupported_numbers("it changed -10%", {"change_pct": 10.0}) == ["-10%"]


def test_small_invented_number_not_matched_through_crore_rounding():
    assert unsupported_numbers("rose 9.7%", {"value": 106.2, "prev": 100.0}) == ["9.7%"]
