"""Sector calls use the ETL's own note and rule table (app/core/access.py): the note names a
`sector` instead of a `survey`; a user may reach only that sector, and changing it needs edit."""
import pytest
from fastapi.testclient import TestClient

from app.core import service_auth
from app.core.access import Rule, decide, Facts
from app.main import app
from tests.auth.notes import DROP, KEYS_SETTING, sign

KEYS = service_auth.parse_public_keys(KEYS_SETTING)


def note(**kw):
    claims = {"survey": None, "sector": 41, "access": "view"}
    claims.update(kw)
    return "Bearer " + sign(**claims)


def test_a_note_may_name_a_sector_instead_of_a_survey():
    caller = service_auth.verify(note(), keys=KEYS, audience="etl")
    assert caller.sector == 41 and caller.survey is None and caller.access == "view"


def test_a_note_names_a_survey_or_a_sector_not_both():
    with pytest.raises(service_auth.AuthError):
        service_auth.verify(note(survey=7), keys=KEYS, audience="etl")


def test_a_sector_note_still_needs_its_access():
    with pytest.raises(service_auth.AuthError):
        service_auth.verify(note(access=None), keys=KEYS, audience="etl")


def test_survey_notes_are_unchanged():
    caller = service_auth.verify("Bearer " + sign(survey=636, sector=DROP), keys=KEYS, audience="etl")
    assert caller.survey == 636 and caller.sector is None


def _caller(**kw):
    return service_auth.verify(note(**kw), keys=KEYS, audience="etl")


def test_sector_rules():
    view, edit = Rule("sector", access="view"), Rule("sector", access="edit")
    assert decide(view, _caller(), Facts(sector=41), lambda *a: None) is None
    assert decide(view, _caller(), Facts(sector=42), lambda *a: None) == "sector_mismatch"
    assert decide(edit, _caller(), Facts(sector=41), lambda *a: None) == "edit_required"
    assert decide(edit, _caller(access="edit"), Facts(sector=41), lambda *a: None) is None
    survey_note = service_auth.verify("Bearer " + sign(survey=41, sector=DROP), keys=KEYS, audience="etl")
    assert decide(view, survey_note, Facts(sector=41), lambda *a: None) == "sector_mismatch"
    admin = service_auth.verify(note(role="admin", sector=None, access=None), keys=KEYS, audience="etl")
    assert decide(edit, admin, Facts(sector=99), lambda *a: None) is None


def test_sector_routes_are_checked_in_enforce_mode(monkeypatch):
    from app.core.config import settings

    monkeypatch.setattr(settings, "auth_mode", "enforce")
    monkeypatch.setattr(settings, "auth_public_keys", KEYS_SETTING)
    client = TestClient(app)
    assert client.get("/sectors/41").status_code == 401
    r = client.get("/sectors/42", headers={"Authorization": note()})
    assert r.status_code == 403 and r.json()["code"] == "sector_mismatch"
    r = client.put("/sectors/41", json={"name": "x"}, headers={"Authorization": note()})
    assert r.status_code == 403 and r.json()["code"] == "edit_required"
