"""Agent core: scope, capability registry, routing, pending actions (Plan 2, Task 5)."""
import pytest

from app.llm.client import FakeLlm, LlmReply, LlmUnavailable
from app.models import AgentAction
from app.modules.agent import actions, registry
from app.modules.agent.capability import Capability, Tool, ToolError
from app.modules.agent.actions import ActionNotFound, ActionNotPending, StaleAction
from app.modules.agent.scope import AgentScope

SCOPE = AgentScope(partner_id=3, user_id="u1", survey_id=7)
calls = []


def _tool(name, kind="read"):
    return Tool(name=name, description=f"{name} tool", kind=kind,
                parameters={"type": "object", "properties": {}},
                handler=lambda db, scope, args: {"ok": True})


def _apply(db, scope, action):
    calls.append(action.id)
    if action.payload.get("stale"):
        raise StaleAction("The workflow changed since this was proposed.")
    if action.payload.get("broken"):
        raise ToolError("The source could not be added.")
    return {"done": action.payload.get("n")}


@pytest.fixture(autouse=True)
def demo_caps():
    saved = dict(registry._CAPS)
    registry._CAPS.clear()
    registry.register(Capability(name="demo", description="answers demo questions",
                                 tools=(_tool("demo_read"), _tool("demo_propose", "propose")),
                                 action_handlers={"apply": _apply}))
    yield
    registry._CAPS.clear()
    registry._CAPS.update(saved)


def test_duplicate_tool_names_refused():
    with pytest.raises(ValueError, match="demo_read"):
        registry.register(Capability(name="other", description="x", tools=(_tool("demo_read"),),
                                     action_handlers={}))
    assert [c.name for c in registry.capabilities()] == ["demo"]


def test_tools_for_and_openai_format():
    tools = registry.tools_for(registry.capabilities())
    assert set(tools) == {"demo_read", "demo_propose"} and tools["demo_read"][0].name == "demo"
    spec = registry.openai_tools([t for _, t in tools.values()])
    assert spec[0] == {"type": "function", "function": {
        "name": "demo_read", "description": "demo_read tool",
        "parameters": {"type": "object", "properties": {}}}}


def test_route_single_capability_no_model_call():
    fake = FakeLlm([])
    assert [c.name for c in registry.route(fake, "what's new?", SCOPE)] == ["demo"]
    assert fake.calls == []


def test_route_skips_unavailable_capabilities():
    registry.register(Capability(name="needs_survey", description="x", tools=(), action_handlers={},
                                 available=lambda s: s.survey_id is not None))
    no_survey = AgentScope(partner_id=3, user_id="u1", survey_id=None)
    assert [c.name for c in registry.route(FakeLlm([]), "hi", no_survey)] == ["demo"]


def test_route_several_uses_model_and_falls_back():
    registry.register(Capability(name="survey", description="creates surveys", tools=(),
                                 action_handlers={}))
    fake = FakeLlm([LlmReply(content='{"capabilities": ["survey"]}')])
    assert [c.name for c in registry.route(fake, "make a survey", SCOPE)] == ["survey"]
    assert "creates surveys" in str(fake.calls[0])
    down = FakeLlm([LlmUnavailable("down")])
    assert {c.name for c in registry.route(down, "x", SCOPE)} == {"demo", "survey"}
    empty = FakeLlm([LlmReply(content='{"capabilities": ["nonsense"]}')])
    assert {c.name for c in registry.route(empty, "x", SCOPE)} == {"demo", "survey"}


def _pending(db, **payload):
    return actions.create_pending(db, SCOPE, capability="demo", action_type="apply",
                                  payload=payload, summary="Do the thing",
                                  based_on={"workflow_id": "w", "version": 1})


def test_approve_runs_handler_once(db):
    action = _pending(db, n=5)
    assert action.status == "pending" and action.user_id == "u1" and action.partner_id == 3
    done = actions.approve(db, action.id, SCOPE)
    assert done.status == "approved" and done.result == {"done": 5}
    assert done.decided_by == "u1" and done.decided_at is not None
    assert calls.count(action.id) == 1


def test_double_approve_and_stale_version(db):
    action = _pending(db, n=1)
    actions.approve(db, action.id, SCOPE)
    with pytest.raises(ActionNotPending):
        actions.approve(db, action.id, SCOPE)
    assert calls.count(action.id) == 1
    stale = _pending(db, stale=True)
    with pytest.raises(StaleAction, match="changed since this was proposed"):
        actions.approve(db, stale.id, SCOPE)
    db.expire_all()
    row = db.get(AgentAction, stale.id)
    assert row.status == "failed" and "changed" in row.error


def test_handler_tool_error_marks_failed(db):
    action = _pending(db, broken=True)
    result = actions.approve(db, action.id, SCOPE)
    assert result.status == "failed" and "could not be added" in result.error


def test_other_partner_cannot_approve(db):
    action = _pending(db, n=2)
    other = AgentScope(partner_id=4, user_id="u9", survey_id=7)
    with pytest.raises(ActionNotFound):
        actions.approve(db, action.id, other)
    with pytest.raises(ActionNotFound):
        actions.reject(db, action.id, other)
    with pytest.raises(ActionNotFound):
        actions.approve(db, "missing", SCOPE)


def test_reject(db):
    action = _pending(db, n=3)
    rejected = actions.reject(db, action.id, SCOPE)
    assert rejected.status == "rejected" and rejected.decided_by == "u1"
    with pytest.raises(ActionNotPending):
        actions.approve(db, action.id, SCOPE)
    assert action.id not in calls
