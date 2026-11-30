"""Agent endpoints (Plan 2, Task 10). The model is always FakeLlm."""
import pytest
from fastapi.testclient import TestClient

from app.llm import client as llm_client
from app.llm.client import FakeLlm, LlmReply, LlmUnavailable, ToolCall
from app.main import app
from app.core.config import settings
from app.models import AgentAction, Workflow

NIMBLI = settings.default_partner_id

client = TestClient(app)


@pytest.fixture
def fake():
    def use(*replies):
        llm_client.set_client(FakeLlm(list(replies)))
    yield use
    llm_client.set_client(None)


def _workflow(db, survey_id, partner=None):
    url = "https://censusindia.gov.in/nada/index.php/api/"
    wf = Workflow(type="etl_refresh", partner_id=partner, survey_id=survey_id, name="S",
                  config={"survey_id": survey_id, "sources": [
                      {"kind": "fetch", "key": "census", "label": "Census 2011", "refresh": "once",
                       "request": {"survey_id": survey_id, "type": "api", "url": url}},
                      {"kind": "fetch", "key": "hmis", "label": "HMIS",
                       "refresh": "recent_years",
                       "request": {"survey_id": survey_id, "type": "api",
                                   "url": "https://hmis.mohfw.gov.in/"}}]},
                  schedule={"kind": "manual"})
    db.add(wf); db.commit()
    return wf


def test_chat_round_trip_with_fake_model(db, fake):
    _workflow(db, 2301)
    fake(LlmReply(tool_calls=[ToolCall("c1", "get_refresh_setup", {}, "{}")]),
         LlmReply(content="This survey refreshes Census 2011 and HMIS."))
    response = client.post("/agent/chat", params={"user_id": "u1"},
                           json={"survey_id": 2301, "message": "Which sources do we have?"})
    assert response.status_code == 200, response.text
    reply = response.json()
    assert reply["text"] == "This survey refreshes Census 2011 and HMIS."
    assert reply["sources"][0]["tool"] == "get_refresh_setup"
    convo = client.get(f"/agent/conversations/{reply['conversation_id']}",
                       params={"user_id": "u1", "survey_id": 2301})
    assert convo.status_code == 200
    assert [m["role"] for m in convo.json()["messages"]] == ["user", "assistant"]


def test_chat_model_unavailable_503(db, fake):
    fake(LlmUnavailable("down"))
    response = client.post("/agent/chat", params={"user_id": "u1"},
                           json={"survey_id": 2302, "message": "hello"})
    assert response.status_code == 503
    assert response.json() == {"detail": "The assistant is unavailable right now."}


def test_message_too_long_422():
    response = client.post("/agent/chat", params={"user_id": "u1"},
                           json={"survey_id": 2303, "message": "x" * 4001})
    assert response.status_code == 422
    assert client.post("/agent/chat", params={"user_id": "u1"},
                       json={"message": ""}).status_code == 422


def test_approve_and_reject_endpoints(db, fake, monkeypatch):
    from app.modules.workflows import runner
    monkeypatch.setattr(runner._executor, "submit", lambda *a, **k: None)
    _workflow(db, 2304)
    fake(LlmReply(tool_calls=[ToolCall("c1", "propose_run_now", {}, "{}")]),
         LlmReply(content="I have proposed a refresh for you to approve."))
    reply = client.post("/agent/chat", params={"user_id": "u1"},
                        json={"survey_id": 2304, "message": "refresh now"}).json()
    action_id = reply["pending_action"]["id"]
    approved = client.post(f"/agent/actions/{action_id}/approve",
                           params={"user_id": "u1"})
    assert approved.status_code == 200 and approved.json()["status"] == "approved"
    again = client.post(f"/agent/actions/{action_id}/approve",
                        params={"user_id": "u1"})
    assert again.status_code == 409
    second = db.get(AgentAction, action_id)
    from app.modules.agent import actions
    from app.modules.agent.scope import AgentScope
    pending = actions.create_pending(db, AgentScope(None, "u1", 2304), capability="etl",
                                     action_type="run_now", payload={}, summary="x",
                                     based_on=second.based_on)
    rejected = client.post(f"/agent/actions/{pending.id}/reject",
                           params={"user_id": "u1"})
    assert rejected.status_code == 200 and rejected.json()["status"] == "rejected"
    # Partners are not exposed: the API is always Nimbli's, so another partner's
    # action can't be reached (and a partner_id in the address is ignored).
    foreign = actions.create_pending(db, AgentScope(NIMBLI + 1000, "u9", 2304), capability="etl",
                                     action_type="run_now", payload={}, summary="x",
                                     based_on=second.based_on)
    assert client.post(f"/agent/actions/{foreign.id}/approve",
                       params={"partner_id": NIMBLI + 1000, "user_id": "u9"}).status_code == 404


def test_stale_action_409(db):
    wf = _workflow(db, 2305)
    from app.modules.agent import actions
    from app.modules.agent.scope import AgentScope
    pending = actions.create_pending(db, AgentScope(None, "u1", 2305), capability="etl",
                                     action_type="run_now", payload={}, summary="x",
                                     based_on={"workflow_id": wf.id, "version": 99})
    response = client.post(f"/agent/actions/{pending.id}/approve",
                           params={"user_id": "u1"})
    assert response.status_code == 409 and "changed" in response.text


def test_conversation_of_other_user_404_and_chat_starts_fresh(db, fake):
    fake(LlmReply(content="Hello."), LlmReply(content="Hello again."))
    reply = client.post("/agent/chat", params={"user_id": "u1"},
                        json={"survey_id": 2306, "message": "hi"}).json()
    cid = reply["conversation_id"]
    assert client.get(f"/agent/conversations/{cid}",
                      params={"user_id": "u2", "survey_id": 2306}).status_code == 404
    fresh = client.post("/agent/chat", params={"user_id": "u2"},
                        json={"survey_id": 2306, "conversation_id": cid, "message": "hi"})
    assert fresh.status_code == 200 and fresh.json()["conversation_id"] != cid


def test_unknown_conversation_id_starts_a_fresh_chat(db, fake):
    fake(LlmReply(content="Hello."))
    reply = client.post("/agent/chat", params={"user_id": "u1"},
                        json={"survey_id": 2308, "conversation_id": "nope", "message": "hi"})
    assert reply.status_code == 200 and reply.json()["conversation_id"] != "nope"
    assert client.get("/agent/conversations/nope", params={"user_id": "u1"}).status_code == 404


def test_list_previous_chats_then_resume_one(db, fake):
    fake(LlmReply(content="First answer."), LlmReply(content="Second answer."),
         LlmReply(content="Resumed."))
    first = client.post("/agent/chat", params={"user_id": "lister"},
                        json={"survey_id": 2309, "message": "delivery rate in Bihar?"}).json()
    second = client.post("/agent/chat", params={"user_id": "lister"},
                         json={"survey_id": 2309, "message": "population of Patna?"}).json()
    listed = client.get("/agent/conversations",
                        params={"user_id": "lister", "survey_id": 2309}).json()
    assert [c["id"] for c in listed] == [second["conversation_id"], first["conversation_id"]]
    assert listed[1]["title"] == "delivery rate in Bihar?" and listed[1]["updated_at"]
    resumed = client.post("/agent/chat", params={"user_id": "lister"},
                          json={"survey_id": 2309, "conversation_id": first["conversation_id"],
                                "message": "and Patna?"}).json()
    assert resumed["conversation_id"] == first["conversation_id"]
    assert client.get("/agent/conversations",
                      params={"user_id": "lister", "survey_id": 2309}).json()[0]["id"] \
        == first["conversation_id"]
    assert client.get("/agent/conversations", params={"user_id": "nobody"}).json() == []


def test_index_endpoint(db):
    response = client.post("/agent/index", params={"user_id": "admin"})
    assert response.status_code == 200 and response.json()["indexed"] > 200


def test_history_hides_text_sent_with_tool_calls(db, fake):
    _workflow(db, 2307)
    fake(LlmReply(content="Population is 99,99,999 I think.",
                  tool_calls=[ToolCall("c1", "get_refresh_setup", {}, "{}")]),
         LlmReply(content="This survey has two sources."))
    reply = client.post("/agent/chat", params={"user_id": "u1"},
                        json={"survey_id": 2307, "message": "sources?"}).json()
    convo = client.get(f"/agent/conversations/{reply['conversation_id']}",
                       params={"user_id": "u1", "survey_id": 2307}).json()
    assert [m["content"] for m in convo["messages"]] == ["sources?", "This survey has two sources."]
