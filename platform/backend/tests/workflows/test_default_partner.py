"""No partner given = Nimbli, the default partner (a real row in the partners table).

Every row in the workflow and agent tables belongs to a partner; a request or
an internal caller that names none gets PLATFORM_DEFAULT_PARTNER_ID.
"""
import pytest
from fastapi.testclient import TestClient

from app.core.config import settings
from app.core.partner import resolve_partner_id
from app.main import app
from app.models import AgentAction, AgentConversation, Notification, Workflow
from app.modules.agent.conversations import get_or_create
from app.modules.agent.scope import AgentScope
from app.modules.workflows import notifications, service
from app.modules.workflows.scope import partner_filter

client = TestClient(app)
MANUAL = {"kind": "manual", "time": None, "weekday": None}
NIMBLI = settings.default_partner_id


def test_resolve_partner_id():
    assert resolve_partner_id(None) == NIMBLI
    assert resolve_partner_id(7) == 7


def test_new_rows_default_to_nimbli(db):
    wf = Workflow(type="t_default_partner", survey_id=2601, name="d", config={}, schedule=MANUAL)
    note = Notification(kind="k", title="t", body="b")
    db.add_all([wf, note]); db.commit()
    assert wf.partner_id == NIMBLI and note.partner_id == NIMBLI


@pytest.mark.parametrize("model, fields", [
    (Workflow, {"type": "t_null_partner", "survey_id": 2602, "name": "n", "config": {},
                "schedule": MANUAL}),
    (Notification, {"kind": "k", "title": "t", "body": "b"}),
    (AgentConversation, {"user_id": "u"}),
    (AgentAction, {"user_id": "u", "capability": "c", "action_type": "a", "summary": "s"}),
])
def test_partner_is_required(db, model, fields):
    # The column is NOT NULL; even an explicit None lands as Nimbli.
    assert model.__table__.c.partner_id.nullable is False
    row = model(partner_id=None, **fields)
    db.add(row); db.commit()
    assert row.partner_id == NIMBLI


def test_no_partner_filter_means_nimbli(db):
    wf = Workflow(type="t_filter_partner", partner_id=NIMBLI, survey_id=2603, name="f",
                  config={}, schedule=MANUAL)
    other = Workflow(type="t_filter_partner", partner_id=NIMBLI + 1000, survey_id=2603,
                     name="f", config={}, schedule=MANUAL)
    db.add_all([wf, other]); db.commit()
    ids = {w.id for w in db.query(Workflow).filter(Workflow.type == "t_filter_partner",
                                                    partner_filter(Workflow.partner_id, None))}
    assert ids == {wf.id}
    assert service.get_workflow(db, wf.id, None).id == wf.id


def test_notify_without_partner_goes_to_nimbli(db):
    note = notifications.notify(db, None, "run_finished", "t", "b")
    assert note.partner_id == NIMBLI
    assert note.id in {n.id for n in notifications.list_for(db, NIMBLI, None)}


def test_agent_scope_without_partner_is_nimbli(db):
    scope = AgentScope(partner_id=None, user_id="u-default", survey_id=2604)
    assert scope.partner_id == NIMBLI
    assert get_or_create(db, scope).partner_id == NIMBLI


def test_api_without_partner_sees_nimbli_rows(db):
    wf = Workflow(type="etl_refresh", partner_id=NIMBLI, survey_id=2605, name="api",
                  config={}, schedule=MANUAL)
    db.add(wf); db.commit()
    assert client.get(f"/workflows/{wf.id}").status_code == 200
    # Partners are not exposed for now: a partner_id in the address is ignored.
    assert client.get(f"/workflows/{wf.id}", params={"partner_id": NIMBLI + 1000}).status_code == 200
