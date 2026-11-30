"""Agent tables (Plan 2, Task 4)."""
from app.llm import client as llm_client
from app.models import AgentAction, AgentConversation, AgentMessage, LlmCall


def test_agent_rows_round_trip(db):
    convo = AgentConversation(partner_id=3, user_id="u1", survey_id=7)
    db.add(convo); db.commit()
    db.add(AgentMessage(conversation_id=convo.id, role="user", content="what's new?"))
    action = AgentAction(partner_id=3, user_id="u1", survey_id=7, conversation_id=convo.id,
                         capability="etl", action_type="run_now", payload={},
                         summary="Refresh now")
    db.add(action)
    db.add(LlmCall(purpose="chat", model="m", input_tokens=1, output_tokens=2, latency_ms=3,
                   ok=True))
    db.commit()
    db.refresh(action)
    assert action.status == "pending" and action.result is None
    assert db.query(AgentMessage).filter_by(conversation_id=convo.id).one().tool_calls is None


def test_record_call_writes_row_and_never_raises(db, monkeypatch):
    before = db.query(LlmCall).filter_by(purpose="probe").count()
    llm_client.record_call("probe", "m", 5, 6, 70, True)
    assert db.query(LlmCall).filter_by(purpose="probe").count() == before + 1

    class Broken:
        def __call__(self):
            raise RuntimeError("db down")

    monkeypatch.setattr(llm_client, "SessionLocal", Broken())
    llm_client.record_call("probe", "m", 1, 1, 1, False)  # must not raise


def test_configured_client_logs_calls():
    llm_client.set_client(None)
    assert llm_client.get_client().on_call is llm_client.record_call
