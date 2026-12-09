"""Queries that would fall into a known trap are refused before they run, with the fix."""
import pandas as pd
import pytest

from app.modules.agent.query.checks import check
from app.modules.agent.query.engine import QueryRefused
from app.modules.agent.query.view import build_view
from app.modules.dashboard_report import frame as fr
from tests.agent.query.helpers import context, state_rows

FULL = "Full year (Apr–Mar)"


@pytest.fixture(scope="module")
def view():
    sdf = state_rows()
    sdf["web_cards_ayushman_cards"] = 999.0   # the cards figure also has the source's own state value
    return build_view(context(state_df=sdf))


def name(view, column):
    return next(f.name for f in view.figures if f.column == column)


def test_averaging_a_rate_is_refused(view):
    home = name(view, "pct_home_del_hmis")
    combine = next(f.combine for f in view.figures if f.column == "pct_home_del_hmis")
    for agg in ("AVG", "SUM"):  # MEDIAN is allowed as "the typical district" (2026-12-08)
        with pytest.raises(QueryRefused) as caught:
            check(view, f"SELECT {agg}({home}) FROM hmis WHERE year = '2019-2020' AND period = '{FULL}'")
        assert combine in str(caught.value)
    with pytest.raises(QueryRefused, match="literacy_rate_den"):
        check(view, "SELECT AVG(literacy_rate) FROM places")


def test_rate_per_district_is_allowed(view):
    home = name(view, "pct_home_del_hmis")
    check(view, f"SELECT district, {home} FROM hmis WHERE year = '2019-2020' AND period = '{FULL}'")
    check(view, f"SELECT district, AVG({home}) FROM hmis WHERE year = '2019-2020' AND period = '{FULL}' GROUP BY district")
    check(view, "SELECT state, literacy_rate FROM places ORDER BY literacy_rate")


def test_a_rate_that_can_only_be_averaged_may_be(view):
    df_view = build_view(context(_with_hiv()))
    hiv = name(df_view, "pct_hiv_pos_hmis")
    check(df_view, f"SELECT AVG({hiv}) FROM hmis WHERE year = '2019-2020' AND period = '{FULL}'")


def _with_hiv():
    from tests.agent.query.helpers import merged
    df = merged()
    df["pct_hiv_pos_hmis"] = 0.5
    return df


def test_hmis_needs_one_period(view):
    inst = name(view, "inst_del_hmis")
    with pytest.raises(QueryRefused, match="several years"):
        check(view, f"SELECT SUM({inst}) FROM hmis")
    with pytest.raises(QueryRefused) as caught:
        check(view, f"SELECT SUM({inst}) FROM hmis WHERE year = '2019-2020'")
    assert "Apr–Jun" in str(caught.value) and FULL in str(caught.value)
    check(view, f"SELECT SUM({inst}) FROM hmis WHERE year = '2019-2020' AND period = '{FULL}' AND year = '2019-2020'")
    with pytest.raises(QueryRefused):
        check(view, f"SELECT SUM({inst}) FROM hmis WHERE year = '2019-2020' AND period IN ('Apr–Jun', '{FULL}')")
    check(view, f"SELECT year, period, SUM({inst}) FROM hmis GROUP BY year, period")  # one per group


def test_listing_hmis_rows_needs_no_period(view):
    inst = name(view, "inst_del_hmis")
    check(view, f"SELECT district, period, {inst} FROM hmis WHERE district = 'Patna'")


def test_flagged_values_left_out_of_rankings(view):
    figure = next(f for f in view.figures if f.column == "pct_inst_del_hmis")
    base = f"SELECT district, {figure.name} FROM hmis WHERE year = '2019-2020' AND period = '{FULL}'"
    with pytest.raises(QueryRefused, match=figure.flag_column):
        check(view, f"{base} ORDER BY {figure.name} DESC LIMIT 5")
    with pytest.raises(QueryRefused, match=figure.flag_column):
        check(view, f"{base} AND {figure.name} > 80")
    check(view, f"{base} AND {figure.flag_column} IS NULL ORDER BY {figure.name} DESC LIMIT 5")
    inst = name(view, "inst_del_hmis")
    check(view, f"SELECT SUM({inst}) FROM hmis WHERE year = '2019-2020' AND period = '{FULL}'")  # totals keep flags


def test_live_state_value_not_summed_from_districts(view):
    cards = name(view, "web_cards_ayushman_cards")
    assert cards in view.live_state_figures
    with pytest.raises(QueryRefused, match="state_figures"):
        check(view, f"SELECT state, SUM({cards}) FROM web GROUP BY state")
    with pytest.raises(QueryRefused, match="state_figures"):
        check(view, f"SELECT SUM({cards}) FROM web WHERE state = 'Bihar'")
    with pytest.raises(QueryRefused, match="state_figures"):  # India = the states' own values
        check(view, f"SELECT SUM({cards}) FROM web")
    check(view, f"SELECT district, {cards} FROM web ORDER BY {cards} DESC")


def test_aliases_and_ctes_are_followed(view):
    home = name(view, "pct_home_del_hmis")
    with pytest.raises(QueryRefused):
        check(view, f"WITH h AS (SELECT {home} AS x FROM hmis WHERE year = '2019-2020' AND period = '{FULL}') "
                    f"SELECT AVG(x) FROM h")


# ---- a change between years written with CASE (the prompt's own example, refused until 2026-12-08) ----

def _case_view():
    from app.modules.agent.query.view import build_view
    from tests.agent.query.helpers import context
    view = build_view(context())
    return view, next(f.name for f in view.figures if f.column == "home_del_hmis")


def _ok(view, sql):
    from app.modules.agent.query.checks import check
    check(view, sql)


def _refused(view, sql):
    import pytest as _pytest
    from app.modules.agent.query.checks import check
    from app.modules.agent.query.engine import QueryRefused
    with _pytest.raises(QueryRefused):
        check(view, sql)


FULL_YEAR = "Full year (Apr–Mar)"


def test_a_change_between_years_with_case_is_allowed():
    view, n = _case_view()
    _ok(view, f"SELECT (SUM(CASE WHEN year = '2019-2020' THEN {n} END) - SUM(CASE WHEN year = '2018-2019' "
              f"THEN {n} END)) * 100.0 / SUM(CASE WHEN year = '2018-2019' THEN {n} END) AS pct FROM hmis "
              f"WHERE period = '{FULL_YEAR}' AND year IN ('2018-2019', '2019-2020')")


def test_case_pinning_year_and_period_inside_is_allowed():
    view, n = _case_view()
    _ok(view, f"SELECT SUM(CASE WHEN year = '2019-2020' AND period = '{FULL_YEAR}' THEN {n} END) a, "
              f"SUM(CASE WHEN year = '2018-2019' AND period = '{FULL_YEAR}' THEN {n} END) b FROM hmis")


def test_case_without_a_period_where_a_year_has_several_is_refused():
    view, n = _case_view()  # 2019-2020 has Apr–Jun and the full year
    _refused(view, f"SELECT SUM(CASE WHEN year = '2019-2020' THEN {n} END) FROM hmis")


def test_case_not_pinning_the_year_is_refused():
    view, n = _case_view()
    _refused(view, f"SELECT SUM(CASE WHEN {n} > 0 THEN {n} END) FROM hmis WHERE period = '{FULL_YEAR}'")


def test_case_with_an_else_branch_is_refused():
    view, n = _case_view()
    _refused(view, f"SELECT SUM(CASE WHEN year = '2019-2020' THEN {n} ELSE {n} END) FROM hmis "
                   f"WHERE period = '{FULL_YEAR}'")


def test_one_unpinned_aggregate_beside_pinned_ones_is_refused():
    view, n = _case_view()
    _refused(view, f"SELECT SUM(CASE WHEN year = '2019-2020' THEN {n} END), SUM({n}) FROM hmis "
                   f"WHERE period = '{FULL_YEAR}'")


# ---- state rows joined to district rows and added up (2026-12-08: cards × districts = 2.3 billion) ----

def test_summing_state_values_joined_to_districts_is_refused():
    view, _ = _case_view()
    pop = next(f.name for f in view.figures if f.column == "total_population_both_sexes_census")
    _refused(view, f"SELECT s.state, SUM(s.value) * 1000.0 / SUM(p.{pop}) FROM state_figures s JOIN places p "
                   "ON p.state = s.state WHERE s.figure = 'abha_created' GROUP BY s.state")


def test_state_values_beside_districts_added_up_first_is_allowed():
    view, _ = _case_view()
    pop = next(f.name for f in view.figures if f.column == "total_population_both_sexes_census")
    _ok(view, f"WITH p AS (SELECT state, SUM({pop}) AS pop FROM places GROUP BY state) "
              "SELECT s.state, s.value * 1000.0 / p.pop AS per_1000 FROM state_figures s JOIN p ON p.state = s.state "
              "WHERE s.figure = 'abha_created'")


# ---- comparing groups: the typical district (MEDIAN) describes spread, it is not the group's rate ----

def _rate_view():
    from app.modules.agent.query.view import build_view
    from tests.agent.query.helpers import context
    view = build_view(context())
    return view, next(f for f in view.figures if f.column == "pct_home_del_hmis").name


def test_median_of_a_rate_across_districts_is_allowed():
    view, r = _rate_view()
    _ok(view, f"SELECT state, SUM({r}_num) / SUM({r}_den) * 100 AS overall, MEDIAN({r}) AS typical_district "
              f"FROM hmis WHERE year = '2019-2020' AND period = '{FULL_YEAR}' GROUP BY state")


def test_average_of_a_rate_across_districts_is_still_refused():
    view, r = _rate_view()
    _refused(view, f"SELECT state, AVG({r}) FROM hmis WHERE year = '2019-2020' AND period = '{FULL_YEAR}' "
                   "GROUP BY state")


def test_a_median_of_a_rate_is_named_the_typical_district():
    from app.modules.agent.query.checks import notes
    view, r = _rate_view()
    said = notes(view, f"SELECT MEDIAN({r}) FROM hmis WHERE year = '2019-2020' AND period = '{FULL_YEAR}'")
    assert any("typical district" in n for n in said)


# ---- an average of per-district ratios made by hand (2026-12-08: 88.7% vs 95.5%, "7 points behind") ----

def test_averaging_a_hand_made_ratio_is_refused():
    view, r = _rate_view()
    _refused(view, f"WITH d AS (SELECT state, {r}_num / {r}_den * 100 AS district_rate FROM hmis "
                   f"WHERE year = '2019-2020' AND period = '{FULL_YEAR}') SELECT state, AVG(district_rate) FROM d "
                   "GROUP BY state")
    _refused(view, f"SELECT AVG({r}_num * 100.0 / {r}_den) FROM hmis WHERE year = '2019-2020' AND period = '{FULL_YEAR}'")


def test_a_ratio_of_totals_and_a_median_of_ratios_are_allowed():
    view, r = _rate_view()
    _ok(view, f"WITH d AS (SELECT state, {r}_num / {r}_den * 100 AS district_rate, {r}_num n, {r}_den t FROM hmis "
              f"WHERE year = '2019-2020' AND period = '{FULL_YEAR}') SELECT state, SUM(n) / SUM(t) * 100, "
              "MEDIAN(district_rate) FROM d GROUP BY state")


def test_an_average_count_per_district_is_allowed():
    view, _ = _rate_view()
    n = next(f.name for f in view.figures if f.column == "home_del_hmis")
    _ok(view, f"SELECT AVG({n}) FROM hmis WHERE year = '2019-2020' AND period = '{FULL_YEAR}'")
