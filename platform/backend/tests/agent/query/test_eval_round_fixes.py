"""Fixes from the first real-model trial (2026-12-08): names, examples, flags, honest fallback."""
import json

import pytest

from app.llm.client import FakeLlm, LlmReply, ToolCall
from app.modules.agent.capabilities.etl import query_prompt
from app.modules.agent.query import engine, naming
from app.modules.agent.query.engine import QueryRefused
from app.modules.agent.query.view import build_view
from tests.agent.query.helpers import context


def test_names_leave_out_the_bracketed_part_of_a_label():
    assert naming.slug("Sex Ratio at birth ( Female Live Births/ Male Live Births *1000)") == "sex_ratio_at_birth"
    assert naming.slug("Institutional deliveries (Public Insts.+Pvt. Insts.)") == "institutional_deliveries"
    assert naming.slug("(Only brackets)") == "only_brackets"


def test_a_flag_column_that_does_not_exist_says_so():
    view = build_view(context())
    inst = next(f.name for f in view.figures if f.column == "inst_del_hmis")
    with pytest.raises(QueryRefused, match="no flagged values"):
        engine.run(view.tables, f"SELECT {inst} FROM hmis WHERE {inst}_flag IS NULL")


def test_examples_use_the_surveys_own_names():
    view = build_view(context())
    text = query_prompt.rules(view)
    literacy = next(f.name for f in view.figures if f.label == "Literacy Rate")
    assert any(f.name in text for f in view.figures if f.table == "hmis" and f.kind == "count")
    assert f"{literacy}_num" in text
    assert "sex_ratio_at_birth_flag" not in text and "live_births > 10000" not in text


def test_rules_explain_flags_shares_and_live_totals():
    text = query_prompt.rules(build_view(context()))
    assert "never for a total" in text
    assert "inside the query" in text
    assert "SUM(value)" in text and "state_figures" in text


def test_nothing_answered_gives_an_honest_reply_not_unrelated_tables(db, monkeypatch):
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
    describe = {"text": "sex ratio"}
    calls = [LlmReply(tool_calls=[ToolCall("c1", "describe_data", describe, json.dumps(describe))]),
             LlmReply(content="The average is 936."), LlmReply(content="The average is 936."),
             LlmReply(content="It is about 936.")]
    try:
        reply = handle_message(db, AgentScope(partner_id=3, user_id="u", survey_id=9501), "sex ratio?",
                               client=FakeLlm(calls))
    finally:
        registry._CAPS.clear()
        registry._CAPS.update(saved)
    assert "couldn't work this out" in reply.text and "| name | rows |" not in reply.text


def _ask_with_cut_list(db, monkeypatch, answer):
    from app.core.config import settings
    from app.modules.agent import registry
    from app.modules.agent.capabilities.etl import CAPABILITY, query_tools
    from app.modules.agent.loop import handle_message
    from app.modules.agent.scope import AgentScope
    view = build_view(context())
    monkeypatch.setattr(settings, "agent_data_tools", "query")
    monkeypatch.setattr(query_tools, "get_view", lambda db_, sid: view)
    monkeypatch.setattr(engine, "MAX_MODEL_ROWS", 2)
    saved = dict(registry._CAPS)
    registry._CAPS.clear()
    registry.register(CAPABILITY)
    q = {"sql": "SELECT district, year, period FROM hmis", "explain": "every district row"}
    calls = [LlmReply(tool_calls=[ToolCall("c1", "run_query", q, json.dumps(q))]), LlmReply(content=answer)]
    try:
        reply = handle_message(db, AgentScope(partner_id=3, user_id="u", survey_id=9501), "list",
                               client=FakeLlm(calls))
    finally:
        registry._CAPS.clear()
        registry._CAPS.update(saved)
    return reply, len(view.tables["hmis"])


def test_a_cut_off_list_says_so_in_plain_words(db, monkeypatch):
    """254 districts matched, 50 were shown, and the answer didn't say (2026-12-08)."""
    reply, total = _ask_with_cut_list(db, monkeypatch, "Districts: Patna, Gaya.")
    assert reply.text.endswith(f"There are {total} in all; ask for one state or the top 10 to narrow it down.")
    assert "How:" not in reply.text and "rows" not in reply.text


def test_no_note_when_the_answer_already_gives_the_total(db, monkeypatch):
    total = len(build_view(context()).tables["hmis"])
    reply, _ = _ask_with_cut_list(db, monkeypatch, f"{total} districts match; the first two are Patna and Gaya.")
    assert "in all; ask for one state" not in reply.text


def test_rules_say_answer_only_without_the_procedure():
    text = query_prompt.rules(build_view(context()))
    assert "unless the user asks" in text and "column names" in text


def test_rules_say_how_to_handle_a_long_list():
    text = query_prompt.rules(build_view(context()))
    assert "long list" in text and "count" in text


def test_no_note_when_the_answer_shows_no_list(db, monkeypatch):
    # BCG: "There are 849 in all; ask for one state…" after an answer that listed nothing
    reply, _ = _ask_with_cut_list(db, monkeypatch, "Most districts report every period.")
    assert "in all; ask for one state" not in reply.text


def test_follow_ups_are_occasional():
    from app.modules.agent.graph import BASE_RULES
    assert "most answers end without one" in BASE_RULES.lower()
