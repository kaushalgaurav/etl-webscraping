"""Nima's query mode: describe_data and run_query in a chat turn (FakeLlm only)."""
import json

import pytest

from app.core.config import settings
from app.llm.client import FakeLlm, LlmReply, ToolCall
from app.modules.agent import registry
from app.modules.agent.capabilities.etl import CAPABILITY, query_tools
from app.modules.agent.loop import handle_message
from app.modules.agent.query.view import build_view
from app.modules.agent.scope import AgentScope
from tests.agent.query.helpers import context

FULL = "Full year (Apr–Mar)"
SCOPE = AgentScope(partner_id=3, user_id="u1", survey_id=9501)


@pytest.fixture
def view():
    return build_view(context())


@pytest.fixture
def query_mode(monkeypatch, view):
    monkeypatch.setattr(settings, "agent_data_tools", "query")
    monkeypatch.setattr(query_tools, "get_view", lambda db, survey_id: view)
    saved = dict(registry._CAPS)
    registry._CAPS.clear()
    registry.register(CAPABILITY)
    yield view
    registry._CAPS.clear()
    registry._CAPS.update(saved)


def name(view, column):
    return next(f.name for f in view.figures if f.column == column)


def call(tool, args, id="c1"):
    return LlmReply(tool_calls=[ToolCall(id=id, name=tool, arguments=args, raw_arguments=json.dumps(args))])


def _via_tool(db, args):
    """run_query as a chat turn runs it: a refusal comes back as {"error": …}."""
    from app.modules.agent import tooling
    return tooling.run_tool(db, SCOPE, query_tools.RUN_QUERY,
                            ToolCall("c1", "run_query", args, json.dumps(args)))


def offered(fake):
    return {t["function"]["name"] for t in fake.tools_seen[0]}


def test_query_mode_offers_the_two_tools(db, query_mode):
    fake = FakeLlm([LlmReply(content="Hello.")])
    handle_message(db, SCOPE, "hi", client=fake)
    assert {"describe_data", "run_query"} <= offered(fake)
    assert not {"aggregate", "list_columns", "find_indicator"} & offered(fake)
    assert "run_query" in fake.calls[0][0]["content"]  # the rules are in the instructions


def test_lookups_mode_unchanged(db, monkeypatch):
    monkeypatch.setattr(settings, "agent_data_tools", "lookups")
    saved = dict(registry._CAPS)
    registry._CAPS.clear()
    registry.register(CAPABILITY)
    try:
        fake = FakeLlm([LlmReply(content="Hello.")])
        handle_message(db, SCOPE, "hi", client=fake)
    finally:
        registry._CAPS.clear()
        registry._CAPS.update(saved)
    assert {"aggregate", "list_columns", "find_indicator"} <= offered(fake)
    assert not {"describe_data", "run_query"} & offered(fake)


def test_describe_data_finds_figures_with_their_rule(db, query_mode):
    out = query_tools.describe_data(db, SCOPE, {"text": "home deliveries"})
    names = [f["name"] for f in out["figures"]]
    assert name(query_mode, "pct_home_del_hmis") in names
    home = next(f for f in out["figures"] if f["name"] == name(query_mode, "pct_home_del_hmis"))
    assert home["combine"].startswith("SUM(") and home["table"] == "hmis"
    assert {t["name"] for t in out["tables"]} >= {"places", "hmis", "web", "state_figures"}
    assert out["hmis_periods"]["2019-2020"] == ["Apr–Jun", FULL]


def test_answer_from_a_query_with_method(db, query_mode):
    inst = name(query_mode, "inst_del_hmis")
    sql = f"SELECT SUM({inst}) AS deliveries FROM hmis WHERE period = '{FULL}' AND year = '2019-2020'"
    explain = "institutional deliveries in 2019-20, full year, all districts added up"
    fake = FakeLlm([call("run_query", {"sql": sql, "explain": explain}),
                    LlmReply(content="Institutional deliveries in 2019-20: 1,450.")])
    reply = handle_message(db, SCOPE, "How many institutional deliveries?", client=fake)
    assert reply.text == "Institutional deliveries in 2019-20: 1,450."  # the answer only, no procedure
    assert reply.method == [{"explain": explain, "sql": sql}]          # kept for "how did you get that?"


def test_refused_query_goes_back_to_the_model(db, query_mode):
    home = name(query_mode, "pct_home_del_hmis")
    bad = f"SELECT AVG({home}) FROM hmis WHERE period = '{FULL}'"
    out = _via_tool(db, {"sql": bad, "explain": "x"})
    assert "error" in out and "SUM(" in out["error"]


def test_wide_result_is_refused(db, query_mode, monkeypatch):
    monkeypatch.setattr(query_tools, "MAX_COLUMNS", 10)  # a real hmis table has ~230 columns
    out = _via_tool(db, {"sql": "SELECT * FROM figures, hmis LIMIT 1",
                                                     "explain": "everything"})
    assert "pick the columns you need" in out["error"]


def test_no_rows_suggests_place_names(db, query_mode):
    inst = name(query_mode, "inst_del_hmis")
    out = query_tools.run_query(db, SCOPE, {
        "sql": f"SELECT {inst} FROM hmis WHERE district = 'patna' AND period = '{FULL}'",
        "explain": "Patna's deliveries"})
    assert out["rows"] == [] and "Patna" in out["note"]


def test_empty_result_says_no_data(db, query_mode):
    cards = name(query_mode, "web_cards_ayushman_cards")
    out = query_tools.run_query(db, SCOPE, {
        "sql": f"SELECT SUM({cards}) AS cards FROM web WHERE year = '1999-2000'", "explain": "cards"})
    assert out["rows"] == [] and "no data" in out["note"].lower()


def test_rows_sent_to_the_model_are_capped(db, query_mode, monkeypatch):
    out = query_tools.run_query(db, SCOPE, {"sql": "SELECT district, year FROM hmis", "explain": "list"})
    assert out["total_rows"] == len(query_mode.tables["hmis"]) and len(out["rows"]) <= 50
