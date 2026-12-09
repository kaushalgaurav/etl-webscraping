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
    msgs = conversations.history(db, convo, turns=6)  # the last 6 questions and their answers
    assert [m["content"] for m in msgs] == [f"m{i}" for i in range(8, 20)]
    assert msgs[0]["role"] == "user"


def test_history_starts_with_summary_when_present(db):
    convo = _filled(db, 1702, 3)
    convo.summary = "They asked about HMIS."
    db.commit()
    msgs = conversations.history(db, convo)
    assert msgs[0] == {"role": "system", "content": "Earlier in this conversation: They asked about HMIS."}


def _turn(db, convo, question, lookups, answer):
    conversations.append(db, convo, "user", question)
    for n in range(lookups):
        cid = f"{question}-{n}"
        conversations.append(db, convo, "assistant", "", tool_calls=[
            {"id": cid, "type": "function", "function": {"name": "aggregate", "arguments": "{}"}}])
        conversations.append(db, convo, "tool", f'{{"value": {n + 100}}}', tool_name="aggregate",
                             tool_call_id=cid)
    conversations.append(db, convo, "assistant", answer)


def test_history_keeps_lookups_of_the_latest_question_only(db):
    convo = conversations.get_or_create(db, _scope(1703))
    _turn(db, convo, "q1", 1, "a1")
    _turn(db, convo, "q2", 1, "a2")
    msgs = conversations.history(db, convo)
    assert [m["role"] for m in msgs] == ["user", "assistant", "user", "assistant", "tool", "assistant"]
    assert [m["content"] for m in msgs if m["role"] == "user"] == ["q1", "q2"]
    assert msgs[3]["tool_calls"][0]["id"] == "q2-0"
    assert msgs[4] == {"role": "tool", "tool_call_id": "q2-0", "content": '{"value": 100}'}


def test_many_lookups_do_not_push_out_the_previous_question(db):
    """A question that needed 8 lookups used to fill the whole window (12 messages)."""
    convo = conversations.get_or_create(db, _scope(1709))
    _turn(db, convo, "Deliveries in Bihar?", 1, "Bihar: 18,45,230.")
    _turn(db, convo, "Compare its districts", 8, "Patna is highest.")
    msgs = conversations.history(db, convo)
    assert msgs[0] == {"role": "user", "content": "Deliveries in Bihar?"}
    assert sum(1 for m in msgs if m["role"] == "tool") == 8


def test_recent_tool_results_cover_every_question_in_the_window(db):
    convo = conversations.get_or_create(db, _scope(1710))
    _turn(db, convo, "q1", 1, "a1")
    _turn(db, convo, "q2", 2, "a2")
    assert conversations.recent_tool_results(db, convo) == [
        '{"value": 100}', '{"value": 100}', '{"value": 101}']
    assert conversations.recent_tool_results(db, convo, turns=1) == ['{"value": 100}', '{"value": 101}']


def test_history_never_starts_with_tool_message(db):
    convo = conversations.get_or_create(db, _scope(1711))
    conversations.append(db, convo, "tool", '{"runs": []}', tool_name="list_runs", tool_call_id="c0")
    conversations.append(db, convo, "user", "q")
    conversations.append(db, convo, "assistant", "No runs yet.")
    assert [m["role"] for m in conversations.history(db, convo)] == ["user", "assistant"]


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


def test_summarise_twice_at_once_folds_once(db):
    """The summary runs after the reply; two quick messages can start it twice."""
    from app.db.session import SessionLocal
    convo = _filled(db, 1712, 30)
    other = SessionLocal()  # the second run, in its own session, read the chat first
    try:
        stale = other.get(type(convo), convo.id)
        assert stale.summarised_count == 0
        conversations.maybe_summarise(db, convo, FakeLlm([LlmReply(content="First.")]))
        conversations.maybe_summarise(other, stale, FakeLlm([LlmReply(content="Second.")]))
    finally:
        other.close()
    db.refresh(convo)
    assert (convo.summary, convo.summarised_count) == ("First.", 18)


def test_summarise_later_uses_its_own_session_and_never_raises(db):
    from app.llm import client as llm_client
    convo = _filled(db, 1713, 30)
    llm_client.set_client(FakeLlm([LlmReply(content="Folded.")]))
    try:
        conversations.summarise_later(convo.id)
        llm_client.set_client(FakeLlm([RuntimeError("boom")]))
        conversations.summarise_later(convo.id)  # nothing left to fold: no call, no error
        conversations.summarise_later("missing")
    finally:
        llm_client.set_client(None)
    db.refresh(convo)
    assert convo.summary == "Folded."
