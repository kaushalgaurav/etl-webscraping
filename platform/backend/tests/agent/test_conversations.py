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


def test_unknown_or_foreign_conversation_id_starts_a_fresh_one(db):
    convo = conversations.get_or_create(db, _scope(1704))
    assert conversations.get_or_create(db, _scope(1704, conversation_id=convo.id)).id == convo.id
    for other in (_scope(1704, user="u2", conversation_id=convo.id),
                  _scope(1704, partner=4, conversation_id=convo.id),
                  _scope(1705, conversation_id=convo.id),
                  _scope(1704, conversation_id="missing")):
        fresh = conversations.get_or_create(db, other)
        assert fresh.id != convo.id
        assert (fresh.partner_id, fresh.user_id, fresh.survey_id) == \
            (other.partner_id, other.user_id, other.survey_id)


def test_find_only_returns_the_callers_own_conversation(db):
    convo = conversations.get_or_create(db, _scope(1706))
    assert conversations.find(db, _scope(1706, conversation_id=convo.id)).id == convo.id
    assert conversations.find(db, _scope(1706, user="u2", conversation_id=convo.id)) is None
    with pytest.raises(ConversationNotFound):
        conversations.get_owned(db, _scope(1706, conversation_id="missing"))


def test_list_for_user_newest_first_with_titles(db):
    older = conversations.get_or_create(db, _scope(1707, user="lister"))
    conversations.append(db, older, "user", "What is the delivery rate in Bihar?")
    newer = conversations.get_or_create(db, _scope(1707, user="lister"))
    conversations.append(db, newer, "user", "x" * 200)
    conversations.append(db, newer, "assistant", "ok")
    conversations.get_or_create(db, _scope(1707, user="lister"))  # empty: not listed
    other_survey = conversations.get_or_create(db, _scope(1708, user="lister"))
    conversations.append(db, other_survey, "user", "hello")
    someone_else = conversations.get_or_create(db, _scope(1707, user="u2"))
    conversations.append(db, someone_else, "user", "hi")

    rows = conversations.list_for(db, _scope(1707, user="lister"))
    assert [r["id"] for r in rows] == [newer.id, older.id]
    assert rows[1]["title"] == "What is the delivery rate in Bihar?"
    assert len(rows[0]["title"]) <= 80 and rows[0]["title"].endswith("…")
    every_survey = conversations.list_for(db, _scope(None, user="lister"))
    assert {r["id"] for r in every_survey} == {newer.id, older.id, other_survey.id}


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
