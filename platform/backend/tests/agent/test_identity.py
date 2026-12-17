"""Nima takes the person from the signed note and keeps their old chats (spec §7.5)."""
import pytest
from fastapi.testclient import TestClient

from app.core import access
from app.core.config import settings
from app.llm import client as llm_client
from app.llm.client import FakeLlm, LlmReply
from app.main import app
from app.models import AgentAction, AgentConversation, AgentMessage
from app.modules.agent import identity
from tests.auth import notes

client = TestClient(app)
S = 636


@pytest.fixture
def enforce(monkeypatch):
    monkeypatch.setattr(settings, "auth_mode", "enforce")
    monkeypatch.setattr(settings, "auth_public_keys", notes.KEYS_SETTING)
    access.reset_counters()


@pytest.fixture
def fake():
    llm_client.set_client(FakeLlm([LlmReply(content="Hello.") for _ in range(3)]))
    yield
    llm_client.set_client(None)


def _conversation(db, user, survey=S, question="hi") -> AgentConversation:
    convo = AgentConversation(user_id=user, survey_id=survey)
    db.add(convo)
    db.flush()
    db.add(AgentMessage(conversation_id=convo.id, role="user", content=question))
    db.commit()
    return convo


def _action(db, user, survey=S) -> AgentAction:
    action = AgentAction(user_id=user, survey_id=survey, capability="etl", action_type="run_now",
                         summary="Refresh now", payload={}, status="pending")
    db.add(action)
    db.commit()
    return action


def test_adopt_moves_rows_once(db):
    _conversation(db, "lokesh.sa")
    _conversation(db, "lokesh.sa")
    _action(db, "lokesh.sa")
    assert identity.adopt(db, "lokesh.sa", "113", None) == 3
    assert identity.adopt(db, "lokesh.sa", "113", None) == 0
    assert db.query(AgentConversation).filter_by(user_id="lokesh.sa").count() == 0


def test_chat_uses_note_person(db, enforce, fake):
    r = client.post("/agent/chat", params={"user_id": "someone"}, json={"survey_id": S, "message": "hi"},
                    headers=notes.bearer(sub="501"))
    assert r.status_code == 200, r.text
    assert db.get(AgentConversation, r.json()["conversation_id"]).user_id == "501"


def test_old_history_follows_person(db, enforce):
    """The old name comes from the signed note (legacy_user), never from the address."""
    convo = _conversation(db, "old.name.7")
    r = client.get("/agent/conversations", params={"survey_id": S},
                   headers=notes.bearer(sub="502", legacy_user="old.name.7"))
    assert r.status_code == 200
    assert convo.id in {c["id"] for c in r.json()}
    db.expire_all()
    assert db.get(AgentConversation, convo.id).user_id == "502"


def test_address_user_id_never_moves_history(db, enforce):
    convo = _conversation(db, "victim.name")
    client.get("/agent/conversations", params={"user_id": "victim.name", "survey_id": S},
               headers=notes.bearer(sub="510"))
    db.expire_all()
    assert db.get(AgentConversation, convo.id).user_id == "victim.name"


def test_admin_keeps_old_history(db, enforce):
    convo = _conversation(db, "admin.old")
    client.get("/agent/conversations", params={"survey_id": S},
               headers=notes.bearer(role="admin", sub="1", survey=None, access=None, legacy_user="admin.old"))
    db.expire_all()
    assert db.get(AgentConversation, convo.id).user_id == "1"


def test_limits_count_note_person(db, enforce, fake, monkeypatch):
    monkeypatch.setattr(settings, "llm_user_daily_messages", 1)
    _conversation(db, "503")
    r = client.post("/agent/chat", params={"user_id": "other"}, json={"survey_id": S, "message": "again"},
                    headers=notes.bearer(sub="503"))
    assert r.status_code == 429


def test_approve_other_persons_action(db, enforce):
    action = _action(db, "999")
    r = client.post(f"/agent/actions/{action.id}/approve", headers=notes.bearer(sub="504", access="edit"))
    assert r.status_code == 403 and r.json()["code"] == "not_yours"


def test_viewer_cannot_approve(db, enforce):
    action = _action(db, "505")
    r = client.post(f"/agent/actions/{action.id}/reject", headers=notes.bearer(sub="505"))
    assert r.status_code == 403 and r.json()["code"] == "edit_required"


def test_owner_with_edit_can_reject(db, enforce):
    action = _action(db, "506")
    r = client.post(f"/agent/actions/{action.id}/reject", headers=notes.bearer(sub="506", access="edit"))
    assert r.status_code == 200, r.text


def test_off_mode_still_takes_user_id(db, fake):
    r = client.post("/agent/chat", params={"user_id": "u-off"}, json={"survey_id": S, "message": "hi"})
    assert r.status_code == 200
    assert db.get(AgentConversation, r.json()["conversation_id"]).user_id == "u-off"


def test_off_mode_without_user_id_400(db):
    r = client.get("/agent/conversations")
    assert r.status_code == 400


def test_system_note_never_adopts(db, enforce):
    convo = _conversation(db, "someone.else")
    client.get("/agent/conversations", params={"survey_id": S},
               headers=notes.bearer(role="system", sub="system:poll", legacy_user="someone.else"))
    db.expire_all()
    assert db.get(AgentConversation, convo.id).user_id == "someone.else"


def test_numeric_legacy_user_never_adopted(db, enforce):
    convo = _conversation(db, "777")
    client.get("/agent/conversations", params={"survey_id": S},
               headers=notes.bearer(sub="508", legacy_user="777"))
    db.expire_all()
    assert db.get(AgentConversation, convo.id).user_id == "777"
