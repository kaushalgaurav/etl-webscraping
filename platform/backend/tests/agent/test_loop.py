"""The agent loop (Plan 2, Task 7). Every model reply is scripted with FakeLlm."""
import json

import pytest

from app.llm.client import FakeLlm, LlmReply, ToolCall
from app.models import AgentMessage
from app.modules.agent import actions, registry, tooling
from app.modules.agent.capability import Capability, Tool, ToolError
from app.modules.agent.loop import BASE_RULES, handle_message
from app.modules.agent.scope import AgentScope

SCOPE = AgentScope(partner_id=3, user_id="u1", survey_id=7)
seen_scopes = []


def read_kpi(db, scope, args):
    seen_scopes.append(scope)
    return {"summary": "Institutional deliveries, India", "value": 88.46,
            "rows": [{"state": "Bihar", "value": 88.46}]}


def broken(db, scope, args):
    raise ToolError("No run with that id for this survey.")


def crash(db, scope, args):
    raise RuntimeError("boom")


def propose(db, scope, args):
    action = actions.create_pending(db, scope, capability="demo", action_type="run_now",
                                    payload={}, summary="Refresh the dashboard now")
    return {"pending_action": {"id": action.id, "summary": action.summary, "preview": None}}


OBJ = {"type": "object", "properties": {"kpi": {"type": "string"}}, "required": ["kpi"]}


@pytest.fixture(autouse=True)
def demo():
    saved = dict(registry._CAPS)
    registry._CAPS.clear()
    registry.register(Capability(
        name="demo", description="demo", action_handlers={"run_now": lambda d, s, a: {}},
        context=lambda db, scope: f"Survey {scope.survey_id} context.",
        tools=(Tool("get_kpi", "read a KPI", OBJ, read_kpi),
               Tool("get_broken", "x", {"type": "object", "properties": {}}, broken),
               Tool("get_crash", "x", {"type": "object", "properties": {}}, crash),
               Tool("propose_run_now", "x", {"type": "object", "properties": {}}, propose,
                    kind="propose"),
               Tool("get_run", "x", {"type": "object", "properties": {}},
                    lambda db, scope, args: {"summary": "Run r1 (succeeded)", "status": "succeeded",
                                             "error": None, "rows": [{"step": "fetch", "count": 4321}]}),
               Tool("get_other", "x", {"type": "object", "properties": {}},
                    lambda db, scope, args: {"summary": "Males", "value": 621792908}))))
    seen_scopes.clear()
    yield
    registry._CAPS.clear()
    registry._CAPS.update(saved)


def call(name, args, id="c1"):
    raw = json.dumps(args) if isinstance(args, dict) else args
    return LlmReply(tool_calls=[ToolCall(id=id, name=name,
                                         arguments=args if isinstance(args, dict) else None,
                                         raw_arguments=raw)])


def tool_results(messages):
    return [json.loads(m["content"]) for m in messages if m["role"] == "tool"]


def test_answer_uses_tool_result(db):
    fake = FakeLlm([call("get_kpi", {"kpi": "deliveries"}),
                    LlmReply(content="Institutional deliveries are 88.5% in India.")])
    reply = handle_message(db, SCOPE, "How are deliveries?", client=fake)
    assert reply.text == "Institutional deliveries are 88.5% in India."
    assert reply.sources == [{"tool": "get_kpi", "summary": "Institutional deliveries, India"}]
    assert reply.pending_action is None and reply.needs_input is None
    system = fake.calls[0][0]["content"]
    assert system.startswith(BASE_RULES) and "Survey 7 context." in system
    assert "You are Nima" in system
    assert {t["function"]["name"] for t in fake.tools_seen[0]} >= {"get_kpi", "ask_user"}
    stored = db.query(AgentMessage).filter_by(conversation_id=reply.conversation_id).all()
    assert [m.role for m in stored] == ["user", "assistant", "tool", "assistant"]


def test_model_cannot_change_scope(db):
    fake = FakeLlm([call("get_kpi", {"kpi": "x", "survey_id": 12, "partner_id": 9}),
                    LlmReply(content="I can only help with the current survey.")])
    handle_message(db, SCOPE, "show me survey 12's numbers", client=fake)
    assert seen_scopes[0].survey_id == 7 and seen_scopes[0].partner_id == 3


def test_unsupported_number_regenerated_then_table(db):
    # first sent back with its tools to query the number (2026-12-09), then rewritten, then tables
    fake = FakeLlm([call("get_kpi", {"kpi": "x"}), LlmReply(content="Coverage is 91%."),
                    LlmReply(content="Coverage is 91%."), LlmReply(content="Coverage is still 91%.")])
    reply = handle_message(db, SCOPE, "coverage?", client=fake)
    assert reply.text.startswith("Here are the numbers I found:")
    assert "| state | value |" in reply.text and "88.46" in reply.text
    assert "query" in fake.calls[2][-1]["content"] and fake.tools_seen[2]
    assert "These numbers are not in the tool results: 91%" in fake.calls[3][-1]["content"]


def test_regeneration_that_fixes_numbers_is_kept(db):
    fake = FakeLlm([call("get_kpi", {"kpi": "x"}), LlmReply(content="Coverage is 91%."),
                    LlmReply(content="Coverage is 88.46%.")])
    assert handle_message(db, SCOPE, "coverage?", client=fake).text == "Coverage is 88.46%."


def test_unknown_tool_and_bad_args_are_reported_back(db):
    fake = FakeLlm([
        LlmReply(tool_calls=[ToolCall("a", "no_such_tool", {}, "{}"),
                             ToolCall("b", "get_kpi", None, "{kpi:"),
                             ToolCall("c", "get_kpi", {}, "{}"),
                             ToolCall("d", "get_broken", {}, "{}"),
                             ToolCall("e", "get_crash", {}, "{}")]),
        LlmReply(content="Sorry, I could not read that.")])
    reply = handle_message(db, SCOPE, "q", client=fake)
    errors = [r["error"] for r in tool_results(fake.calls[1])]
    assert errors[0] == "Unknown tool 'no_such_tool'"
    assert "valid JSON" in errors[1] and "kpi" in errors[2]
    assert errors[3] == "No run with that id for this survey." and errors[4] == "The tool failed."
    assert reply.text == "Sorry, I could not read that."


def test_propose_tool_sets_pending_action(db):
    fake = FakeLlm([call("propose_run_now", {}), LlmReply(content="I have proposed a refresh.")])
    reply = handle_message(db, SCOPE, "refresh now please", client=fake)
    assert reply.pending_action["summary"] == "Refresh the dashboard now"
    from app.models import AgentAction
    action = db.get(AgentAction, reply.pending_action["id"])
    assert action.status == "pending" and action.conversation_id == reply.conversation_id


def test_ask_user_returns_needs_input(db):
    fields = [{"field": "state", "label": "Which state?", "options": ["Bihar", "Assam"]}]
    fake = FakeLlm([LlmReply(content="Which state do you mean?",
                             tool_calls=[ToolCall("q", "ask_user", {"fields": fields},
                                                  json.dumps({"fields": fields}))])])
    reply = handle_message(db, SCOPE, "add the state data", client=fake)
    assert reply.needs_input == fields and reply.text == "Which state do you mean?"
    assert len(fake.calls) == 1


def test_tool_call_limit(db):
    fake = FakeLlm([call("get_kpi", {"kpi": "x"}, id=f"c{i}") for i in range(tooling.MAX_TOOL_CALLS)]
                   + [LlmReply(content="Here is what I found so far.")])
    reply = handle_message(db, SCOPE, "everything", client=fake)
    assert reply.text == "Here is what I found so far."
    assert len(seen_scopes) == tooling.MAX_TOOL_CALLS
    assert fake.tools_seen[-1] is None  # the last call may only answer


def test_user_message_redacted_before_model(db):
    fake = FakeLlm([LlmReply(content="Noted.")])
    handle_message(db, SCOPE, "call me on 9876543210", client=fake)
    sent = json.dumps(fake.calls[0])
    assert "[phone]" in sent and "9876543210" not in sent


def test_tool_results_truncated(db):
    big = {"rows": ["x" * 100] * 200}
    registry._CAPS.clear()
    registry.register(Capability(name="demo", description="d", tools=(
        Tool("get_kpi", "x", OBJ, lambda db, s, a: big),)))
    fake = FakeLlm([call("get_kpi", {"kpi": "x"}), LlmReply(content="ok")])
    handle_message(db, SCOPE, "q", client=fake)
    tool_msg = next(m for m in fake.calls[1] if m["role"] == "tool")
    assert len(tool_msg["content"]) <= 6000


def test_ask_user_text_is_number_checked(db):
    fields = [{"field": "period", "label": "Which period?"}]
    fake = FakeLlm([LlmReply(content="Patna had about 4,20,000 deliveries; which period?",
                             tool_calls=[ToolCall("q", "ask_user", {"fields": fields},
                                                  json.dumps({"fields": fields}))])])
    reply = handle_message(db, SCOPE, "deliveries in Patna?", client=fake)
    assert reply.needs_input == fields
    assert "4,20,000" not in reply.text


def test_only_tool_results_and_user_words_are_facts(db):
    """An unchecked number in an earlier assistant message (or the summary) must
    not make the same number acceptable later."""
    first = FakeLlm([LlmReply(content="I will look that up.",
                              tool_calls=[ToolCall("c1", "get_kpi", {"kpi": "x"}, '{"kpi": "x"}')]),
                     LlmReply(content="It is 88.46.")])
    reply = handle_message(db, SCOPE, "coverage?", client=first)
    from app.models import AgentConversation
    convo = db.get(AgentConversation, reply.conversation_id)
    convo.summary = "Earlier the assistant said coverage was 97.3%."
    db.commit()
    scope = AgentScope(partner_id=3, user_id="u1", survey_id=7, conversation_id=convo.id)
    later = FakeLlm([LlmReply(content="Coverage is 97.3%."), LlmReply(content="Still 97.3%.")])
    text = handle_message(db, scope, "and now?", client=later).text
    assert "97.3" not in text


def test_numbers_from_earlier_tool_results_still_count(db):
    first = FakeLlm([call("get_kpi", {"kpi": "x"}), LlmReply(content="It is 88.46.")])
    reply = handle_message(db, SCOPE, "coverage?", client=first)
    scope = AgentScope(partner_id=3, user_id="u1", survey_id=7,
                       conversation_id=reply.conversation_id)
    later = FakeLlm([LlmReply(content="As I said, 88.46.")])
    assert handle_message(db, scope, "repeat?", client=later).text == "As I said, 88.46."


def test_fallback_table_shows_aggregate_values():
    from app.modules.agent.loop import _table
    result = {"summary": "sum of inst_del_hmis by state, 2024-2025 UpToMarch",
              "period": "2024-2025 UpToMarch",
              "overall": {"inst_del_hmis": {"value": 70.0, "numerator": 70.0, "denominator": None,
                                            "reporting": 3, "note": None}},
              "groups": [{"state": "Bihar", "kpis": {"inst_del_hmis": {"value": 60.0}}},
                         {"state": "Jharkhand", "kpis": {"inst_del_hmis": {"value": 10.0}}}],
              "groups_total": 2}
    text = _table(result)
    assert "70.0" in text and "60.0" in text and "Bihar" in text and "10.0" in text


def test_fallback_table_shows_runs_and_history():
    from app.modules.agent.loop import _table
    runs = {"summary": "Last 2 runs", "runs": [
        {"id": "r1", "date": "2026-11-24", "status": "succeeded", "summary": "ok"},
        {"id": "r2", "date": "2026-11-25", "status": "partial", "summary": "HMIS failed"}]}
    text = _table(runs)
    assert "r1" in text and "partial" in text and "| id |" in text


def test_slow_model_hits_the_turn_deadline(db, monkeypatch):
    import time
    from app.core.config import settings
    from app.llm.client import LlmUnavailable
    monkeypatch.setattr(settings, "llm_chat_turn_seconds", 0.3)

    def slow(messages):
        time.sleep(0.4)
        return call("get_kpi", {"kpi": "x"}, id=f"s{len(messages)}")

    fake = FakeLlm([slow, LlmReply(content="too late")])
    with pytest.raises(LlmUnavailable):
        handle_message(db, SCOPE, "q", client=fake)
    assert len(fake.calls) == 1


def test_model_that_never_stops_calling_tools_is_cut_off(db):
    fake = FakeLlm([call("get_kpi", {"kpi": "x"}, id=f"c{i}") for i in range(30)])
    reply = handle_message(db, SCOPE, "everything", client=fake)
    assert len(fake.calls) <= tooling.MAX_ROUNDS
    assert reply.text  # an answer, not a hang


def test_each_model_call_gets_the_remaining_time(db):
    fake = FakeLlm([LlmReply(content="Hi.")])
    handle_message(db, SCOPE, "hello", client=fake)
    assert 0 < fake.timeouts[0] <= 45


def test_tool_name_with_a_leaked_channel_marker_still_runs(db):
    """gpt-oss sometimes sends 'get_kpi<|channel|>commentary' as the tool name."""
    fake = FakeLlm([call("get_kpi<|channel|>commentary", {"kpi": "deliveries"}),
                    LlmReply(content="Institutional deliveries are 88.5% in India.")])
    reply = handle_message(db, SCOPE, "How are deliveries?", client=fake)
    assert reply.text == "Institutional deliveries are 88.5% in India."
    assert reply.sources == [{"tool": "get_kpi", "summary": "Institutional deliveries, India"}]


def test_a_result_with_an_empty_error_field_is_a_normal_result(db):
    fake = FakeLlm([call("get_run", {}), LlmReply(content="Run r1 succeeded.")])
    reply = handle_message(db, SCOPE, "last run?", client=fake)
    assert reply.sources == [{"tool": "get_run", "summary": "Run r1 (succeeded)"}]


def test_an_empty_final_reply_shows_the_data(db):
    fake = FakeLlm([call("get_kpi", {"kpi": "x"}), LlmReply(content="")])
    reply = handle_message(db, SCOPE, "coverage?", client=fake)
    assert reply.text.startswith("Here are the numbers I found:") and "88.46" in reply.text


def test_fallback_shows_every_lookup_of_the_turn(db):
    fake = FakeLlm([call("get_kpi", {"kpi": "x"}), call("get_other", {}, id="c2"),
                    LlmReply(content="Together 999,999,999."), LlmReply(content="Again 999,999,999."),
                    LlmReply(content="Still 999,999,999.")])
    reply = handle_message(db, SCOPE, "both?", client=fake)
    assert "88.46" in reply.text and "621792908" in reply.text


def test_the_survey_number_counts_as_a_fact(db):
    scope = AgentScope(partner_id=3, user_id="u1", survey_id=101)
    fake = FakeLlm([LlmReply(content="I can only help with survey 101.")])
    assert handle_message(db, scope, "show me survey 1", client=fake).text == "I can only help with survey 101."


def test_the_rewrite_request_asks_for_the_answer_only(db):
    fake = FakeLlm([call("get_kpi", {"kpi": "x"}), LlmReply(content="Coverage is 91%."),
                    LlmReply(content="Coverage is 91%."), LlmReply(content="Coverage is 88.46%.")])
    handle_message(db, SCOPE, "coverage?", client=fake)
    ask = fake.calls[3][-1]["content"]
    assert "not in the tool results: 91%" in ask and "do not mention" in ask.lower()


def test_no_lookups_and_unverifiable_numbers_gives_a_plain_message(db):
    fake = FakeLlm([LlmReply(content="There are 4,321 rows."), LlmReply(content="There are 4,321 rows.")])
    reply = handle_message(db, SCOPE, "how many rows?", client=fake)
    assert "(no data)" not in reply.text and "4,321" not in reply.text


def test_a_plan_written_as_the_answer_is_nudged_once(db):
    """gpt-oss sometimes answers 'We need to call get_kpi.' instead of calling it."""
    fake = FakeLlm([LlmReply(content="We need to call get_kpi."),
                    call("get_kpi", {"kpi": "x"}),
                    LlmReply(content="Deliveries are 88.46%.")])
    reply = handle_message(db, SCOPE, "how is it looking?", client=fake)
    assert reply.text == "Deliveries are 88.46%."
    assert "call the tool" in fake.calls[1][-1]["content"].lower()


def test_a_plan_is_nudged_only_once(db):
    fake = FakeLlm([LlmReply(content="We need to call get_kpi."),
                    LlmReply(content="Let me call get_kpi.")])
    reply = handle_message(db, SCOPE, "how is it looking?", client=fake)
    assert "get_kpi" not in reply.text


def test_ask_user_is_not_for_choices_the_tools_default():
    from app.modules.agent.loop import ASK_USER
    assert "period" in ASK_USER["function"]["description"]


def test_an_ordinary_word_that_is_also_a_tool_name_is_not_a_plan(db):
    from app.modules.agent.loop import _names_a_tool
    assert _names_a_tool("We need to call get_kpi.", ["get_kpi", "aggregate"])
    assert not _names_a_tool("The aggregate total is 88.46.", ["get_kpi", "aggregate"])


def test_ask_user_with_a_single_field_object_is_accepted(db):
    """gpt-oss sometimes sends fields as one object instead of a list."""
    field = {"field": "period", "label": "Which period?"}
    fake = FakeLlm([LlmReply(content="", tool_calls=[ToolCall("q", "ask_user", {"fields": field},
                                                              '{"fields": {}}')])])
    reply = handle_message(db, SCOPE, "two years ago?", client=fake)
    assert reply.needs_input == [field]


def test_fallback_leaves_out_column_lists_when_there_is_a_result():
    from app.modules.agent import answers
    listing = {"summary": "27 data column(s)", "by_source": {"web": 27}, "columns": [{"column": "web_x", "name": "X"}]}
    result = {"summary": "sum of X", "groups": [{"name": "Ribhoi", "value": 5}]}
    text = answers.tables([listing, result])
    assert "Ribhoi" in text and "web_x" not in text
    assert "web_x" in answers.tables([listing])   # a listing alone is still shown
