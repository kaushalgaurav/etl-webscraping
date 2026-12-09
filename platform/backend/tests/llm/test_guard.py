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


def test_small_percentages_are_checked():
    assert unsupported_numbers("Coverage rose by 8%", {"change_pct": 2.1}) == ["8%"]
    assert unsupported_numbers("Coverage rose by 2.1%", {"change_pct": 2.1}) == []
    assert unsupported_numbers("3 KPIs rose", {}) == []


def test_lakh_crore_rounding_only_when_written_that_way():
    assert unsupported_numbers("100,000 births", {"births": 149_999}) == ["100,000"]
    assert unsupported_numbers("1 lakh births", {"births": 149_999}) == ["1 lakh"]
    assert unsupported_numbers("1.5 lakh births", {"births": 149_999}) == []
    assert unsupported_numbers("2 crore people", {"people": 24_999_999}) == ["2 crore"]
    assert unsupported_numbers("2.5 crore people", {"people": 24_999_999}) == []


def test_numbers_in_year_range_checked_unless_used_as_a_year():
    assert unsupported_numbers("2050 deliveries were reported", {"value": 12}) == ["2050"]
    assert unsupported_numbers("In 2023 there were 12", {"value": 12}) == []
    assert unsupported_numbers("refreshed on 16 Nov 2026", {}) == []
    assert unsupported_numbers("since 2019, 12 more", {"value": 12}) == []


def test_years_written_with_unicode_hyphens_ignored():
    """gpt-oss writes '2026‑2027' with a non-breaking hyphen (U+2011) and similar dashes."""
    for dash in ("‐", "‑", "‒", "–", "—", "−"):
        assert numbers_in(f"ABHAs for 2026{dash}2027") == [], repr(dash)
    assert unsupported_numbers("Total for 2026‑2027: 1,219,331",
                               {"value": 1219331.0, "period": "2026-2027"}) == []


def test_million_billion_like_lakh_crore():
    assert unsupported_numbers("about 1.22 million ABHAs", {"value": 1219331.0}) == []
    assert unsupported_numbers("75.76 crore or 0.76 billion", {"value": 757594596.0}) == []
    assert unsupported_numbers("1 million ABHAs", {"value": 1219331.0}) == ["1 million"]
    assert unsupported_numbers("1.5 million ABHAs", {"value": 1219331.0}) == ["1.5 million"]


def test_rounding_to_three_decimals_is_still_the_fact():
    """1.16199 written as 1.162 (2026-12-08 eval: a right answer replaced by a table)."""
    assert unsupported_numbers("1.162 per thousand people", {"value": 1.1619906769}) == []
    assert unsupported_numbers("1.163 per thousand people", {"value": 1.1619906769}) == ["1.163"]


def test_a_half_is_rounded_up_whatever_the_float_holds():
    # 99.625 is stored as 99.62499..., 51.85 as 51.8499...: people (and the model) write 99.63 and 51.9
    assert unsupported_numbers("Tripura 99.63 %, up 51.9 points.", [{"v": 99.625}, {"c": 51.849999999999994}]) == []


def test_rounding_still_needs_the_right_value():
    assert unsupported_numbers("Tripura 99.64 %.", [{"v": 99.625}]) == ["99.64 %"]


def test_a_name_with_a_non_ascii_hyphen_is_not_a_number():
    # gpt-oss writes U+2011; "19" in "COVID‑19" replaced a whole reply by a table (2026-12-09)
    assert unsupported_numbers("COVID‑19 data is not in this survey.", []) == []
    assert unsupported_numbers("COVID‐19 and H1N1–2 are not here.", []) == []


def test_digits_grouped_with_thin_spaces_are_one_number():
    # gpt-oss writes 25 855 981 with U+202F: read as 25, 855, 981 it replaced a reply by a table (2026-12-09)
    assert unsupported_numbers("25 855 981 registrations", {"v": 25855981.0}) == []
    assert unsupported_numbers("25 855 981 and 1 592 461 986", [25855981.0, 1592461986.0]) == []
    assert unsupported_numbers("25 855 982 registrations", {"v": 25855981.0}) == ["25 855 982"]


def test_a_large_number_rounded_to_whole_thousands_is_the_fact():
    # "1,592,462,000 OPD visits" for 1,592,461,986 (2026-12-09)
    assert unsupported_numbers("1,592,462,000 visits; AYUSH 103,060,000", [1592461986.0, 103061830.0]) == []
    assert unsupported_numbers("1,592,470,000 visits", [1592461986.0]) == ["1,592,470,000"]


def test_a_round_number_with_few_digits_still_needs_its_fact():
    assert unsupported_numbers("about 25,000 visits", [25400.0]) == ["25,000"]
    assert unsupported_numbers("100,000 visits", [97000.0]) == ["100,000"]
