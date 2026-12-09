"""Cautions that travel with the data to Nima: a figure whose year-to-year jump is a
recording change, and a state value that is only an average of its districts."""
import pytest

from app.modules.agent.capabilities.etl import query_tools
from app.modules.agent.query import breaks
from app.modules.agent.query.view import build_view
from app.modules.agent.scope import AgentScope
from tests.agent.query.helpers import context, merged

SCOPE = AgentScope(partner_id=3, user_id="u", survey_id=9501)
FULL = "Full year (Apr–Mar)"


def _figure(view, column):
    return next(f for f in view.figures if f.column == column)


@pytest.fixture
def jumped(monkeypatch):
    """Institutional deliveries were 1/20th in the previous year (a recording change)."""
    monkeypatch.setattr(breaks, "MIN_DISTRICTS", 1)
    df = merged()
    df["inst_del_prev_hmis"] = df["inst_del_hmis"] * 0.05
    df["pct_hiv_pos_hmis"] = 0.5
    view = build_view(context(df))
    monkeypatch.setattr(query_tools, "get_view", lambda db, sid: view)
    return view


def test_the_catalogue_carries_the_caution(jumped):
    inst = _figure(jumped, "inst_del_hmis")
    assert inst.caution and "2018-2019" in inst.caution and "2019-2020" in inst.caution
    assert _figure(jumped, "home_del_hmis").caution is None
    figures = jumped.tables["figures"]
    assert figures.loc[figures["name"] == inst.name, "caution"].iloc[0] == inst.caution


def test_describe_data_shows_it(jumped):
    inst = _figure(jumped, "inst_del_hmis")
    out = query_tools.describe_data(None, SCOPE, {"text": inst.label})
    shown = next(f for f in out["figures"] if f["name"] == inst.name)
    assert shown["caution"] == inst.caution


def test_a_query_reading_the_figure_carries_the_caution(jumped):
    inst = _figure(jumped, "inst_del_hmis").name
    out = query_tools.run_query(None, SCOPE, {"sql": f"SELECT year, SUM({inst}) t FROM hmis WHERE period = '{FULL}' "
                                                     "GROUP BY year", "explain": "total by year"})
    assert any("recorded" in c for c in out["cautions"])


def test_a_query_not_reading_it_has_no_caution(jumped):
    home = _figure(jumped, "home_del_hmis").name
    out = query_tools.run_query(None, SCOPE, {"sql": f"SELECT SUM({home}) t FROM hmis WHERE year = '2019-2020' "
                                                     f"AND period = '{FULL}'", "explain": "home deliveries"})
    assert "cautions" not in out


def test_averaging_an_average_only_figure_says_so(jumped):
    hiv = _figure(jumped, "pct_hiv_pos_hmis").name
    out = query_tools.run_query(None, SCOPE, {"sql": f"SELECT state, AVG({hiv}) v FROM hmis WHERE year = '2019-2020' "
                                                     f"AND period = '{FULL}' GROUP BY state", "explain": "by state"})
    assert any("average of its districts" in c for c in out["cautions"])


def test_one_districts_value_of_an_average_only_figure_needs_no_note(jumped):
    hiv = _figure(jumped, "pct_hiv_pos_hmis").name
    out = query_tools.run_query(None, SCOPE, {"sql": f"SELECT district, {hiv} FROM hmis WHERE year = '2019-2020' "
                                                     f"AND period = '{FULL}'", "explain": "per district"})
    assert "cautions" not in out


def test_every_worked_example_passes_the_checks_and_runs():
    from app.modules.agent.capabilities.etl import query_prompt
    from app.modules.agent.query import checks, engine
    view = build_view(context())
    examples = query_prompt._examples(view)
    assert any("typical_district" in e for e in examples)
    for example in examples:
        sql = example.split(": ", 1)[1]
        checks.check(view, sql)
        engine.run(view.tables, sql)
