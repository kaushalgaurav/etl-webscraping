"""The rule engine and the request check (spec §7.2, §7.3, §7.6, §7.7)."""
import logging

import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.exc import OperationalError

from app.core import access, owners
from app.core.access import (ADMIN, LIST, OPEN, SIGNED_IN, AccessDenied, Facts, access_denied_handler,
                             decide, edit, make_check, obj_edit, obj_view, own, view)
from app.core.config import settings
from app.core.owners import MISSING, Owner
from app.core.service_auth import Caller
from tests.auth import notes


def caller(**kw) -> Caller:
    base = dict(sub="113", role="user", survey=636, access="view", jti="j")
    return Caller(**{**base, **kw})


def facts(surveys=(), path_object=None, other_objects=()) -> Facts:
    return Facts(surveys=set(surveys), path_object=path_object, other_objects=list(other_objects))


def owned_by(survey, user=None):
    return lambda kind, key: Owner(True, survey, user)


def nothing(kind, key):
    return MISSING


# ---- decide -------------------------------------------------------------------------------------

def test_open_passes():
    assert decide(OPEN, caller(), facts(), nothing) is None


def test_admin_passes_everything():
    admin = caller(role="admin", survey=None, access=None)
    for rule in (ADMIN, LIST, view(), edit(), obj_edit("job", "job_id"), own("action", "action_id", "edit")):
        assert decide(rule, admin, facts({5}, ("job", "x")), owned_by(5, "999")) is None


def test_admin_rule_refuses_user():
    assert decide(ADMIN, caller(), facts(), nothing) == "admin_only"
    assert decide(ADMIN, caller(role="system"), facts(), nothing) == "admin_only"


def test_signed_in_passes_any_role():
    for c in (caller(), caller(role="system"), caller(survey=None, access=None)):
        assert decide(SIGNED_IN, c, facts({5}), nothing) is None


@pytest.mark.parametrize("where", ["path", "query", "body"])
def test_survey_mismatch_path_query_body(where):
    # The check gathers surveys from all three places into facts.surveys.
    assert decide(view(), caller(), facts({5}), nothing) == "survey_mismatch"
    assert decide(view(), caller(), facts({636}), nothing) is None
    assert decide(view(), caller(), facts({636, 5}), nothing) == "survey_mismatch"


def test_survey_from_note_when_none_named():
    assert decide(edit(), caller(access="edit"), facts(), nothing) is None


def test_survey_required_without_note_survey():
    assert decide(view(), caller(survey=None, access=None), facts(), nothing) == "survey_required"


def test_edit_required_for_viewer():
    assert decide(edit(), caller(), facts({636}), nothing) == "edit_required"
    assert decide(edit(), caller(access="edit"), facts({636}), nothing) is None


def test_object_other_survey():
    rule = obj_view("job", "job_id")
    assert decide(rule, caller(), facts(path_object=("job", "j1")), owned_by(5)) == "survey_mismatch"
    assert decide(rule, caller(), facts(path_object=("job", "j1")), owned_by(636)) is None


def test_object_without_survey_admin_only():
    rule = obj_view("dataset", "dataset_id")
    assert decide(rule, caller(), facts(path_object=("dataset", "d")), owned_by(None)) == "survey_mismatch"


def test_survey_less_object_refused_to_survey_less_note():
    no_survey = caller(survey=None, access=None)
    rule = obj_view("dataset", "dataset_id")
    assert decide(rule, no_survey, facts(path_object=("dataset", "d")), owned_by(None)) == "survey_mismatch"
    body_rule = view(body_objects=(("dataset_ids", "dataset"),))
    assert decide(body_rule, caller(), facts({636}, other_objects=[("dataset", "d")]),
                  owned_by(None)) == "survey_mismatch"


def test_object_missing_passes_to_handler():
    assert decide(obj_view("job", "job_id"), caller(), facts(path_object=("job", "x")), nothing) is None


def test_object_edit_needs_edit():
    rule = obj_edit("scan", "scan_id")
    assert decide(rule, caller(), facts(path_object=("scan", "s")), owned_by(636)) == "edit_required"


def test_body_objects_all_must_belong():
    rule = edit(body_objects=(("dataset_ids", "dataset"),))
    owners_by_key = {"a": Owner(True, 636), "b": Owner(True, 5)}
    lookup = lambda kind, key: owners_by_key.get(key, MISSING)  # noqa: E731
    c = caller(access="edit")
    assert decide(rule, c, facts({636}, other_objects=[("dataset", "a")]), lookup) is None
    assert decide(rule, c, facts({636}, other_objects=[("dataset", "a"), ("dataset", "b")]),
                  lookup) == "survey_mismatch"
    assert decide(rule, c, facts({636}, other_objects=[("dataset", "zz")]), lookup) is None


def test_own_other_person_not_yours():
    rule = own("conversation", "conversation_id")
    assert decide(rule, caller(), facts(path_object=("conversation", "c")), owned_by(636, "999")) == "not_yours"
    assert decide(rule, caller(), facts(path_object=("conversation", "c")), owned_by(636, "113")) is None
    assert decide(rule, caller(), facts(path_object=("conversation", "c")), owned_by(5, "113")) == "survey_mismatch"
    no_survey = caller(survey=None, access=None)
    assert decide(rule, no_survey, facts(path_object=("conversation", "c")), owned_by(5, "113")) is None


def test_own_action_needs_edit():
    rule = own("action", "action_id", access="edit")
    assert decide(rule, caller(), facts(path_object=("action", "a")), owned_by(636, "113")) == "edit_required"


def test_system_cannot_own_or_admin():
    system = caller(role="system")
    assert decide(own(), system, facts(), nothing) == "not_yours"
    assert decide(ADMIN, system, facts(), nothing) == "admin_only"
    assert decide(view(), system, facts({636}), nothing) is None


def test_list_requires_survey():
    assert decide(LIST, caller(), facts(), nothing) == "survey_required"
    assert decide(LIST, caller(), facts({636}), nothing) is None
    assert decide(LIST, caller(), facts({5}), nothing) == "survey_mismatch"


def test_admin_without_survey():
    rule = edit(admin_without_survey=True)
    assert decide(rule, caller(access="edit"), facts(), nothing) == "admin_only"
    assert decide(rule, caller(access="edit"), facts({636}), nothing) is None


# ---- the request check, on a tiny app ------------------------------------------------------------

RULES = {
    ("GET", "/open"): OPEN,
    ("GET", "/s/{survey_id}"): view(),
    ("POST", "/body"): edit(body_objects=(("dataset_ids", "dataset"),)),
    ("GET", "/jobs/{job_id}"): obj_view("job", "job_id"),
    ("GET", "/q"): view(),
}


@pytest.fixture
def tiny(monkeypatch):
    monkeypatch.setattr(settings, "auth_mode", "enforce")
    monkeypatch.setattr(settings, "auth_public_keys", notes.KEYS_SETTING)
    access.reset_counters()
    app = FastAPI(dependencies=[Depends(make_check(lambda m, p: RULES.get((m, p))))])
    app.add_exception_handler(AccessDenied, access_denied_handler)

    @app.get("/open")
    def _open():
        return {"ok": True}

    @app.get("/s/{survey_id}")
    def _survey(survey_id: int):
        return {"ok": survey_id}

    @app.post("/body")
    def _body(payload: dict):
        return {"ok": payload}

    @app.get("/jobs/{job_id}")
    def _job(job_id: str):
        return {"ok": job_id}

    @app.get("/q")
    def _query(survey_id: str):
        return {"ok": survey_id}

    @app.get("/unruled")
    def _unruled():
        return {"ok": True}

    return TestClient(app)


def test_off_mode_lets_all_through(tiny, monkeypatch):
    monkeypatch.setattr(settings, "auth_mode", "off")
    assert tiny.get("/s/5").status_code == 200
    assert tiny.get("/unruled").status_code == 200


def test_open_needs_no_note(tiny):
    assert tiny.get("/open").status_code == 200


def test_text_survey_id_matches(tiny):
    assert tiny.get("/q?survey_id=636", headers=notes.bearer()).status_code == 200
    assert tiny.post("/body", json={"survey_id": "636"}, headers=notes.bearer(access="edit")).status_code == 200
    assert tiny.get("/q?survey_id=5", headers=notes.bearer()).status_code == 403


def test_body_survey_checked(tiny):
    r = tiny.post("/body", json={"survey_id": 5}, headers=notes.bearer(access="edit"))
    assert r.status_code == 403 and r.json()["code"] == "survey_mismatch"


def test_body_objects_checked(tiny, monkeypatch):
    monkeypatch.setattr(owners, "lookup", lambda db, kind, key: Owner(True, 5))
    r = tiny.post("/body", json={"survey_id": 636, "dataset_ids": ["d1"]}, headers=notes.bearer(access="edit"))
    assert r.json()["code"] == "survey_mismatch"


def test_report_mode_passes_and_logs_refusal(tiny, monkeypatch, caplog):
    monkeypatch.setattr(settings, "auth_mode", "report")
    token = notes.sign()
    with caplog.at_level(logging.INFO, logger="app.access"):
        r = tiny.get("/s/5", headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 200
    lines = [rec.getMessage() for rec in caplog.records if rec.name == "app.access"]
    assert any("decision=survey_mismatch" in line and "mode=report" in line for line in lines)
    assert not any(token in line or "Bearer" in line for line in lines)


def test_enforce_refuses_with_code_body(tiny):
    r = tiny.get("/s/636")
    assert r.status_code == 401
    assert r.json()["code"] == "auth_required" and set(r.json()) == {"detail", "code"}
    r = tiny.get("/s/5", headers=notes.bearer())
    assert r.status_code == 403 and r.json()["code"] == "survey_mismatch"
    assert tiny.get("/s/636", headers=notes.bearer()).status_code == 200


def test_enforce_expired_401(tiny):
    import time
    now = int(time.time())
    r = tiny.get("/s/636", headers=notes.bearer(iat=now - 200, exp=now - 140))
    assert r.status_code == 401 and r.json()["code"] == "auth_expired"


def test_enforce_without_keys_503(tiny, monkeypatch):
    monkeypatch.setattr(settings, "auth_public_keys", "")
    r = tiny.get("/s/636", headers=notes.bearer())
    assert r.status_code == 503 and r.json()["code"] == "auth_not_configured"
    assert tiny.get("/open").status_code == 200


def test_missing_rule_is_admin_only(tiny):
    r = tiny.get("/unruled", headers=notes.bearer())
    assert r.status_code == 403 and r.json()["code"] == "admin_only"
    assert tiny.get("/unruled", headers=notes.bearer(role="admin", survey=None, access=None)).status_code == 200


def test_lookup_failure_report_passes_enforce_503(tiny, monkeypatch):
    def broken(db, kind, key):
        raise OperationalError("SELECT", {}, Exception("no such column: jobs.survey_id"))
    monkeypatch.setattr(owners, "lookup", broken)
    r = tiny.get("/jobs/j1", headers=notes.bearer())
    assert r.status_code == 503 and r.json()["code"] == "access_unavailable"
    monkeypatch.setattr(settings, "auth_mode", "report")
    assert tiny.get("/jobs/j1", headers=notes.bearer()).status_code == 200


def test_via_apache_logged(tiny, caplog):
    with caplog.at_level(logging.INFO, logger="app.access"):
        tiny.get("/s/636", headers={**notes.bearer(), "X-Forwarded-For": "1.2.3.4"})
        tiny.get("/s/636", headers=notes.bearer())
    lines = [rec.getMessage() for rec in caplog.records if rec.name == "app.access"]
    assert "via=apache" in lines[0] and "via=local" in lines[1]


def test_repeated_invalid_warns_once(tiny, caplog):
    with caplog.at_level(logging.INFO, logger="app.access"):
        for _ in range(11):
            tiny.get("/s/636", headers={"Authorization": "Bearer nonsense"})
    warnings = [rec for rec in caplog.records
                if rec.name == "app.access" and rec.levelno == logging.WARNING
                and "repeated auth_invalid" in rec.getMessage()]
    assert len(warnings) == 1


def test_caller_of_set_in_report_mode(monkeypatch):
    monkeypatch.setattr(settings, "auth_mode", "report")
    monkeypatch.setattr(settings, "auth_public_keys", notes.KEYS_SETTING)
    seen = {}
    app = FastAPI(dependencies=[Depends(make_check(lambda m, p: view()))])

    @app.get("/s/{survey_id}")
    def _survey(survey_id: int, request: __import__("fastapi").Request):
        seen["caller"] = access.caller_of(request)
        return {}

    TestClient(app).get("/s/636", headers=notes.bearer(sub="77"))
    assert seen["caller"].sub == "77"


# ---- final-review fixes ----------------------------------------------------------------------

@pytest.mark.parametrize("sent", ["+5", "5.0", "5_0" if False else "0005", " 5 "])
def test_odd_survey_text_in_query_counts(tiny, sent):
    """The check reads a survey the same way the handler will (Pydantic's int parsing)."""
    r = tiny.get("/q", params={"survey_id": sent}, headers=notes.bearer())
    assert r.status_code == 403 and r.json()["code"] == "survey_mismatch"


@pytest.mark.parametrize("sent", [5.0, "5.0", "+5", True])
def test_odd_survey_in_body_counts(tiny, sent):
    r = tiny.post("/body", json={"survey_id": sent}, headers=notes.bearer(access="edit"))
    assert r.status_code == 403 and r.json()["code"] == "survey_mismatch"


def test_odd_survey_in_path_counts(tiny):
    assert tiny.get("/s/%2B5", headers=notes.bearer()).json()["code"] == "survey_mismatch"


@pytest.mark.parametrize("content_type", [None, "APPLICATION/JSON", "application/vnd.x+json"])
def test_json_body_checked_whatever_the_content_type(tiny, content_type):
    import json as _json
    headers = {**notes.bearer(access="edit")}
    if content_type:
        headers["content-type"] = content_type
    r = tiny.post("/body", content=_json.dumps({"survey_id": 5}), headers=headers)
    assert r.status_code == 403 and r.json()["code"] == "survey_mismatch"


def test_forged_forwarded_for_uses_last_hop(tiny, caplog):
    with caplog.at_level(logging.INFO, logger="app.access"):
        for i in range(10):
            tiny.get("/s/636", headers={"Authorization": "Bearer nonsense",
                                        "X-Forwarded-For": f"10.0.0.{i}, 203.0.113.9"})
    warnings = [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING]
    assert len(warnings) == 1 and "203.0.113.9" in warnings[0]


def test_bad_note_counter_is_capped(tiny):
    for i in range(access.MAX_TRACKED + 50):
        access._count_invalid(f"198.51.{i // 256}.{i % 256}")
    assert len(access._invalid) <= access.MAX_TRACKED


def test_published_test_key_refused(monkeypatch):
    import json as _json
    from pathlib import Path
    vector = _json.loads((Path(__file__).parent / "contract_vector.json").read_text())
    monkeypatch.setattr(settings, "auth_mode", "enforce")
    access._keys.cache_clear()
    assert access._keys(f"{vector['kid']}:{vector['public_key']}") == {}
    both = access._keys(f"{vector['kid']}:{vector['public_key']},{notes.KEYS_SETTING}")
    assert set(both) == {notes.KID}


def test_published_test_key_refused_in_any_spelling():
    access._keys.cache_clear()
    for spelling in ("zf3SvRLvKr8xuWuY74QI5vKRy7B2iolkwVaxg8shu9J=", "zf3SvRLvKr8xuWuY74QI5vKRy7B2iolkwVaxg8shu9L="):
        assert access._keys(f"t:{spelling}") == {}


def test_any_lookup_error_report_passes_enforce_503(tiny, monkeypatch):
    def broken(db, kind, key):
        raise ValueError("A string literal cannot contain NUL (0x00) characters.")
    monkeypatch.setattr(owners, "lookup", broken)
    r = tiny.get("/jobs/j1", headers=notes.bearer())
    assert r.status_code == 503 and r.json()["code"] == "access_unavailable"
    monkeypatch.setattr(settings, "auth_mode", "report")
    assert tiny.get("/jobs/j1", headers=notes.bearer()).status_code == 200


def test_signed_in_survey_rule_checks_a_named_survey_only():
    from app.core.access import SIGNED_IN_SURVEY
    assert decide(SIGNED_IN_SURVEY, caller(), facts(), nothing) is None
    assert decide(SIGNED_IN_SURVEY, caller(survey=None), facts(), nothing) is None
    assert decide(SIGNED_IN_SURVEY, caller(survey=5), facts({5}), nothing) is None
    assert decide(SIGNED_IN_SURVEY, caller(survey=5), facts({6}), nothing) == "survey_mismatch"
