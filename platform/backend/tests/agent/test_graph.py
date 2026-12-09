"""The chat turn as a LangGraph graph. Every model reply is scripted with FakeLlm."""
import json

from app.modules.agent import tooling

from sqlalchemy.orm import Session

from app.llm.client import DeadlineClient, FakeLlm, LlmClient, LlmReply
from app.modules.agent.graph import TurnContext, build_graph, run_turn
from app.modules.agent.loop import handle_message
from tests.agent.test_loop import SCOPE, call, demo  # noqa: F401 (demo: autouse capability)


def test_graph_has_the_flow_steps():
    nodes = set(build_graph().get_graph(xray=True).nodes)
    assert {"start_turn", "tool_agent:call_model", "tool_agent:run_tools", "tool_agent:nudge",
            "tool_agent:ask_user", "tool_agent:check_answer", "tool_agent:finish"} <= nodes


def test_graph_state_holds_no_session_or_client(db):
    fake = FakeLlm([LlmReply(content="Hi.")])
    state = run_turn(TurnContext(db=db, scope=SCOPE, client=DeadlineClient(fake, 30)), "hello")
    assert state["text"] == "Hi."
    json.dumps(state, default=str)

    def walk(value):
        assert not isinstance(value, (Session, LlmClient, DeadlineClient))
        if isinstance(value, dict):
            for v in value.values():
                walk(v)
        elif isinstance(value, list):
            for v in value:
                walk(v)
    walk(state)


def test_turn_with_nudge_and_max_tools_fits_the_recursion_limit(db):
    fake = FakeLlm([LlmReply(content="We need to call get_kpi.")]
                   + [call("get_kpi", {"kpi": "x"}, id=f"c{i}") for i in range(tooling.MAX_TOOL_CALLS + 4)]
                   + [LlmReply(content="Deliveries are 88.46%.")])
    reply = handle_message(db, SCOPE, "everything", client=fake)
    assert reply.text
    assert len(fake.calls) <= tooling.MAX_ROUNDS
