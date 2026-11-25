"""Conversation storage and the history window (Plan 2, Task 6)."""
import pytest

from app.llm.client import FakeLlm, LlmReply, LlmUnavailable
from app.modules.agent import conversations
from app.modules.agent.conversations import ConversationNotFound
from app.modules.agent.scope import AgentScope


def _scope(survey_id, user="u1", partner=3, conversation_id=None):
    return AgentScope(partner_id=partner, user_id=user, survey_id=survey_id,
                      conversation_id=conversation_id)


def _filled(db, survey_id, n):
    convo = conversations.get_or_create(db, _scope(survey_id))
    for i in range(n):
        conversations.append(db, convo, "user" if i % 2 == 0 else "assistant", f"m{i}")
    return convo


def test_history_order_and_window(db):
    convo = _filled(db, 1701, 20)
    msgs = conversations.history(db, convo, last_n=12)
    assert [m["content"] for m in msgs] == [f"m{i}" for i in range(8, 20)]
    assert msgs[0]["role"] == "user"


def test_history_starts_with_summary_when_present(db):
    convo = _filled(db, 1702, 3)
    convo.summary = "They asked about HMIS."
    db.commit()
    msgs = conversations.history(db, convo)
    assert msgs[0] == {"role": "system", "content": "Earlier in this conversation: They asked about HMIS."}


def test_history_never_starts_with_tool_message(db):
    convo = conversations.get_or_create(db, _scope(1703))
    conversations.append(db, convo, "user", "q")
    conversations.append(db, convo, "assistant", "", tool_calls=[
        {"id": "c1", "type": "function", "function": {"name": "list_runs", "arguments": "{}"}}])
    conversations.append(db, convo, "tool", '{"runs": []}', tool_name="list_runs", tool_call_id="c1")
    conversations.append(db, convo, "assistant", "No runs yet.")
    msgs = conversations.history(db, convo, last_n=2)
    assert [m["role"] for m in msgs] == ["assistant"]
    full = conversations.history(db, convo, last_n=12)
    assert full[1]["tool_calls"][0]["id"] == "c1"
    assert full[2] == {"role": "tool", "tool_call_id": "c1", "content": '{"runs": []}'}


def test_conversation_of_other_user_404(db):
    convo = conversations.get_or_create(db, _scope(1704))
    assert conversations.get_or_create(db, _scope(1704, conversation_id=convo.id)).id == convo.id
    for other in (_scope(1704, user="u2", conversation_id=convo.id),
                  _scope(1704, partner=4, conversation_id=convo.id),
                  _scope(1705, conversation_id=convo.id),
                  _scope(1704, conversation_id="missing")):
        with pytest.raises(ConversationNotFound):
            conversations.get_or_create(db, other)


def test_summarise_folds_old_turns(db):
    convo = _filled(db, 1706, 30)
    fake = FakeLlm([LlmReply(content="They asked about deliveries in Bihar.")])
    conversations.maybe_summarise(db, convo, fake)
    db.refresh(convo)
    assert convo.summary == "They asked about deliveries in Bihar."
    assert convo.summarised_count == 18
    assert "m0" in fake.calls[0][-1]["content"] and "m29" not in fake.calls[0][-1]["content"]
    conversations.maybe_summarise(db, convo, FakeLlm([]))  # nothing new enough to fold


def test_summarise_skips_when_model_down_or_short(db):
    short = _filled(db, 1707, 10)
    conversations.maybe_summarise(db, short, FakeLlm([]))
    long = _filled(db, 1708, 30)
    conversations.maybe_summarise(db, long, FakeLlm([LlmUnavailable("down")]))
    db.refresh(long)
    assert long.summary is None and long.summarised_count == 0
