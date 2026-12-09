"""Fixes from the final review of query mode (2026-12-08): each test reproduces a finding."""
import json
import time

import pandas as pd
import pytest

from app.llm.client import FakeLlm, LlmReply, ToolCall
from app.modules.agent.query import engine
from app.modules.agent.query.checks import check
from app.modules.agent.query.engine import QueryRefused
from app.modules.agent.query.view import build_view
from app.modules.dashboard_report import frame as fr
from app.modules.dashboard_report import summary
from tests.agent.query.helpers import context, merged, state_rows

FULL = "Full year (Apr–Mar)"


def _name(view, column):
    return next(f.name for f in view.figures if f.column == column)


def _figure(view, column):
    return next(f for f in view.figures if f.column == column)


def _gaya_without_home():
    """Gaya reports total deliveries but leaves home deliveries blank (a real HMIS pattern)."""
    df = merged()
    df.loc[df["district_name_hmis"] == "Gaya", "home_del_hmis"] = None
    return df


# ---- C1: a rate adds its two parts only over districts reporting both, like the dashboard ----

def test_rate_combine_uses_paired_columns():
    view = build_view(context(_gaya_without_home()))
    home = _figure(view, "pct_home_del_hmis")
    assert home.combine == f"SUM({home.name}_num) / SUM({home.name}_den) * 100"
    hmis = view.tables["hmis"]
    gaya = hmis[(hmis["district"] == "Gaya") & (hmis["period"] == FULL) & ~hmis["from_previous_columns"]]
    assert gaya[f"{home.name}_num"].isna().all() and gaya[f"{home.name}_den"].isna().all()


def test_view_rate_equals_the_dashboard():
    ctx = context(_gaya_without_home())
    ctx.slices, ctx.sources, ctx.dims = fr.slices(ctx.df), fr.sources(ctx.df), fr.dimensions(ctx.df)
    ctx.filled = set(ctx.df.columns[ctx.df.notna().any()])
    current = next(s for s in ctx.slices if s.year == "2019-2020" and s.period == "MonthUpToMarch")
    figure = next(f for f in ctx.figures if f.id == "pct_home_del_hmis")
    dashboard = summary.scope_values(ctx, current, None, [figure]).overall["pct_home_del_hmis"]
    view = build_view(ctx)
    name = _name(view, "pct_home_del_hmis")
    sql = (f"SELECT SUM({name}_num) / SUM({name}_den) * 100 AS v FROM hmis "
           f"WHERE year = '2019-2020' AND period = '{FULL}'")
    assert engine.run(view.tables, sql).rows[0]["v"] == pytest.approx(dashboard, abs=1e-3)


def test_reference_pairs_like_the_dashboard():
    from app.modules.agent.evaluation.reference import Reference
    from app.modules.dashboard_report import figures as figs
    prepared = fr.prepare(_gaya_without_home())
    ref = Reference(prepared, state_rows(), figs.catalog(prepared, state_rows()))
    # Patna 100 home of 1000, Nalanda 50 of 300; Gaya (blank home) left out of both sides
    assert ref.total("pct_home_del_hmis", year="2019-2020", period="MonthUpToMarch") == \
        pytest.approx(100 * 150 / 1300)


# ---- C2 + I4: HMIS years and periods, checked per SELECT ----

@pytest.fixture(scope="module")
def view():
    sdf = state_rows()
    sdf["web_cards_ayushman_cards"] = 999.0
    sdf["web_cards_pct_coverage"] = 42.0
    return build_view(context(state_df=sdf))


def test_previous_column_years_are_listed(view):
    assert view.hmis_periods["2018-2019"] == ["Apr–Jun", "Full year (Apr–Mar)"]  # from both periods' columns


def test_adding_hmis_years_is_refused(view):
    inst = _name(view, "inst_del_hmis")
    with pytest.raises(QueryRefused, match="year"):
        check(view, f"SELECT SUM({inst}) FROM hmis WHERE period = '{FULL}'")
    check(view, f"SELECT SUM({inst}) FROM hmis WHERE year = '2019-2020' AND period = '{FULL}'")
    check(view, f"SELECT year, SUM({inst}) FROM hmis WHERE period = '{FULL}' GROUP BY year")


def test_two_periods_by_or_or_a_subquery_are_refused(view):
    inst = _name(view, "inst_del_hmis")
    with pytest.raises(QueryRefused):
        check(view, f"SELECT SUM({inst}) FROM hmis WHERE year = '2019-2020' AND "
                    f"(period = '{FULL}' OR period = 'Apr–Jun')")
    with pytest.raises(QueryRefused):
        check(view, f"SELECT SUM({inst}) FROM hmis WHERE year = '2019-2020' AND EXISTS "
                    f"(SELECT 1 FROM hmis h2 WHERE h2.period = 'Apr–Jun')")
    check(view, f"SELECT SUM({inst}) FROM hmis WHERE year IN ('2019-2020') AND period IN ('{FULL}')")


def test_a_cte_pinned_inside_passes(view):
    inst = _name(view, "inst_del_hmis")
    check(view, f"WITH h AS (SELECT {inst} AS x FROM hmis WHERE year = '2019-2020' AND period = '{FULL}') "
                f"SELECT SUM(x) FROM h")


# ---- C3: no list or string blow-ups; results are counted without loading them ----

@pytest.mark.parametrize("sql", [
    "SELECT len(generate_series(1, 200000000))",
    "SELECT count(*) FROM (SELECT unnest(range(100000000)))",
    "SELECT length(repeat('x', 1000000000))",
    "WITH RECURSIVE r(x) AS (SELECT 1 UNION ALL SELECT x + 1 FROM r) SELECT count(*) FROM r",
    "SELECT list_value(1, 2)",
    "SELECT md5('x')"])
def test_only_known_safe_functions_run(sql):
    started = time.monotonic()
    with pytest.raises(QueryRefused):
        engine.run({"t": pd.DataFrame({"a": [1]})}, sql, seconds=2)
    assert time.monotonic() - started < 1


def test_everyday_functions_still_run():
    t = pd.DataFrame({"a": [1.5, 2.5, None], "s": ["x", "y", "z"]})
    sql = ("SELECT ROUND(SUM(a), 1) AS s1, COUNT(*) AS n, COALESCE(MAX(a), 0) AS m, "
           "UPPER(MIN(s)) AS u, CASE WHEN AVG(a) > 1 THEN 'hi' END AS c FROM t")
    assert engine.run({"t": t}, sql).rows == [{"s1": 4.0, "n": 3, "m": 2.5, "u": "X", "c": "hi"}]
    ranked = engine.run({"t": t}, "SELECT s, RANK() OVER (ORDER BY a DESC) AS r FROM t ORDER BY r")
    assert ranked.rows[0] == {"s": "y", "r": 1}


def test_a_huge_result_is_counted_not_loaded():
    big = pd.DataFrame({"a": range(2000)})
    out = engine.run({"x": big, "y": big}, "SELECT x.a FROM x, y")
    assert out.total_rows == 4_000_000 and len(out.rows) == 200


# ---- I5: UNION is a SELECT too ----

def test_union_runs():
    t = pd.DataFrame({"a": [1, 2]})
    out = engine.run({"t": t}, "SELECT 'all' AS k, SUM(a) AS v FROM t UNION ALL SELECT 'one', MIN(a) FROM t")
    assert sorted(r["v"] for r in out.rows) == [1, 3]
    with pytest.raises(QueryRefused):
        engine.run({"t": t}, "SELECT a FROM t UNION ALL SELECT * FROM read_csv('/etc/hosts')")


# ---- I6 + I7: live-feed state values ----

def test_live_figure_india_total_is_the_states_own(view):
    cards = _figure(view, "web_cards_ayushman_cards")
    assert cards.combine.startswith("source's own state values: state_figures")
    with pytest.raises(QueryRefused, match="state_figures"):
        check(view, f"SELECT SUM({cards.name}) FROM web WHERE year = '2026-2027'")
    check(view, f"SELECT district, SUM({cards.name}) FROM web GROUP BY district")


def test_state_rates_are_not_added_across_states(view):
    rate = _name(view, "web_cards_pct_coverage")
    count = _name(view, "web_cards_ayushman_cards")
    assert set(view.tables["state_figures"].columns) >= {"kind"}
    with pytest.raises(QueryRefused, match="rate"):
        check(view, f"SELECT SUM(value) FROM state_figures WHERE figure = '{rate}'")
    with pytest.raises(QueryRefused, match="one figure"):
        check(view, "SELECT SUM(value) FROM state_figures")
    check(view, f"SELECT SUM(value) FROM state_figures WHERE figure = '{count}' AND year = '2026-2027'")
    check(view, "SELECT state, figure, value FROM state_figures")


def test_reference_india_total_of_a_live_figure_is_the_states_sum():
    from app.modules.agent.evaluation.reference import Reference
    from app.modules.dashboard_report import figures as figs
    sdf = state_rows()
    sdf["web_cards_ayushman_cards"] = 999.0
    prepared = fr.prepare(merged())
    ref = Reference(prepared, sdf, figs.catalog(prepared, sdf))
    assert ref.total("web_cards_ayushman_cards", year="2026-2027") == 999.0  # not the districts' 800


# ---- I8: flagged values can't be ranked by position or with IS NOT NULL ----

def test_flags_by_position_or_wrong_test_are_refused(view):
    figure = _figure(view, "pct_inst_del_hmis")
    base = f"SELECT district, {figure.name} FROM hmis WHERE year = '2019-2020' AND period = '{FULL}'"
    with pytest.raises(QueryRefused, match=figure.flag_column):
        check(view, f"{base} ORDER BY 2 DESC")
    # listing the flagged values themselves is allowed since 2026-12-09 ("which districts exceed
    # 100%?"); the result then says they are values over 100%, so a mix-up can't pass as a ranking
    sql = f"{base} AND {figure.flag_column} IS NOT NULL ORDER BY {figure.name} DESC"
    check(view, sql)
    from app.modules.agent.query.checks import notes
    assert any("over 100%" in n for n in notes(view, sql))
    check(view, f"{base} AND {figure.flag_column} IS NULL ORDER BY 2 DESC")


# ---- I9: the "How:" line is checked and lists only queries that answered ----

def test_how_line_is_checked_and_only_from_queries_with_rows(db, monkeypatch):
    from app.core.config import settings
    from app.modules.agent import registry
    from app.modules.agent.capabilities.etl import CAPABILITY, query_tools
    from app.modules.agent.loop import handle_message
    from app.modules.agent.scope import AgentScope
    view = build_view(context())
    monkeypatch.setattr(settings, "agent_data_tools", "query")
    monkeypatch.setattr(query_tools, "get_view", lambda db_, sid: view)
    saved = dict(registry._CAPS)
    registry._CAPS.clear()
    registry.register(CAPABILITY)
    inst = _name(view, "inst_del_hmis")
    good = {"sql": f"SELECT SUM({inst}) AS n FROM hmis WHERE year = '2019-2020' AND period = '{FULL}'",
            "explain": "deliveries added up over 3 districts, about 98,765 in all"}   # 98,765 is made up
    empty = {"sql": f"SELECT SUM({inst}) AS n FROM hmis WHERE year = '1999-2000' AND period = '{FULL}'",
             "explain": "an empty look-up"}
    calls = [LlmReply(tool_calls=[ToolCall("c1", "run_query", empty, json.dumps(empty))]),
             LlmReply(tool_calls=[ToolCall("c2", "run_query", good, json.dumps(good))]),
             LlmReply(content="1,450 institutional deliveries.")]
    try:
        reply = handle_message(db, AgentScope(partner_id=3, user_id="u", survey_id=9501), "deliveries?",
                               client=FakeLlm(calls))
    finally:
        registry._CAPS.clear()
        registry._CAPS.update(saved)
    assert "empty look-up" not in reply.text and "98,765" not in reply.text
    assert [m["sql"] for m in reply.method] == [good["sql"]]
