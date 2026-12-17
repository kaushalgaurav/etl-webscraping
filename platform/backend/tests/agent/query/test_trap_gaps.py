"""Queries that used to slip past the trap checks (branch review, 2026-12-16)."""
import pytest

from app.modules.agent.query.checks import check, notes
from app.modules.agent.query.engine import QueryRefused, parse
from app.modules.agent.query.view import build_view
from tests.agent.query.helpers import context

FULL = "Full year (Apr–Mar)"
WHEN = f"year = '2019-2020' AND period = '{FULL}'"


@pytest.fixture(scope="module")
def view():
    return build_view(context())


def _name(view, column):
    return next(f.name for f in view.figures if f.column == column)


def test_a_numerator_filter_does_not_switch_off_the_flag_check(view):
    rate = next(f for f in view.figures if f.column == "pct_inst_del_hmis")
    with pytest.raises(QueryRefused, match=rate.flag_column):
        check(view, f"SELECT district, {rate.name} FROM hmis WHERE {WHEN} AND {rate.name}_num > 1000 "
                    f"ORDER BY {rate.name} DESC LIMIT 10")
    said = notes(view, f"SELECT district, {rate.name} FROM hmis WHERE {WHEN} AND {rate.name}_num > 1000 "
                       f"AND {rate.flag_column} IS NULL ORDER BY {rate.name} DESC LIMIT 10")
    assert not any("over 100%" in n for n in said)


def test_a_value_over_100_written_backwards_is_seen(view):
    rate = next(f for f in view.figures if f.column == "pct_inst_del_hmis")
    check(view, f"SELECT district, {rate.name} FROM hmis WHERE {WHEN} AND 100 < {rate.name}")


def test_window_aggregates_are_checked_like_the_others(view):
    home = _name(view, "pct_home_del_hmis")
    inst = _name(view, "inst_del_hmis")
    with pytest.raises(QueryRefused):  # an average of district rates
        check(view, f"SELECT DISTINCT AVG({home}) OVER () FROM hmis WHERE {WHEN}")
    with pytest.raises(QueryRefused, match="cumulative"):  # adds across periods
        check(view, f"SELECT DISTINCT SUM({inst}) OVER () FROM hmis WHERE year = '2019-2020'")
    check(view, f"SELECT district, AVG({home}) OVER (PARTITION BY district) FROM hmis WHERE {WHEN}")
    check(view, f"SELECT DISTINCT period, SUM({inst}) OVER (PARTITION BY period) FROM hmis "
                "WHERE year = '2019-2020'")


def test_rollup_totals_are_not_excused_by_the_district_level(view):
    home = _name(view, "pct_home_del_hmis")
    with pytest.raises(QueryRefused):
        check(view, f"SELECT state, district, AVG({home}) FROM hmis WHERE {WHEN} GROUP BY ROLLUP(state, district)")
    check(view, f"SELECT state, district, AVG({home}) FROM hmis WHERE {WHEN} GROUP BY state, district")


def test_one_block_grouping_by_period_does_not_excuse_another(view):
    inst = _name(view, "inst_del_hmis")
    with pytest.raises(QueryRefused, match="cumulative"):
        check(view, f"WITH p AS (SELECT period, SUM({inst}) AS s FROM hmis WHERE year = '2019-2020' GROUP BY period), "
                    f"t AS (SELECT SUM({inst}) AS total FROM hmis WHERE year = '2019-2020') SELECT * FROM p, t")
    # rows picked in one block and added up per year and period in the next are fine
    check(view, f"WITH r AS (SELECT year, period, {inst} AS x FROM hmis) "
                "SELECT year, period, SUM(x) FROM r GROUP BY year, period")


def test_a_filter_clause_pins_the_period(view):
    inst = _name(view, "inst_del_hmis")
    check(view, f"SELECT SUM({inst}) FILTER (WHERE period = '{FULL}') FROM hmis WHERE year = '2019-2020'")


def test_averaging_a_ratio_made_with_divide_is_refused(view):
    a, b = _name(view, "inst_del_hmis"), _name(view, "home_del_hmis")
    with pytest.raises(QueryRefused, match="AVG of a ratio"):
        check(view, f"SELECT AVG(divide({a}, {b})) FROM hmis WHERE {WHEN}")


@pytest.mark.parametrize("sql", [
    "SELECT printf('%0100000d', 1)",
    "SELECT format('{:>100000}', 'x')",
    "SELECT replace(replace('a', 'a', 'aaaaaaaaaa'), 'a', 'aaaaaaaaaa')",
])
def test_string_builders_that_grow_without_limit_are_refused(sql):
    with pytest.raises(QueryRefused):
        parse(sql)


def test_one_replace_is_still_allowed():
    parse("SELECT replace(district, 'Purba ', 'East ') FROM hmis")
