"""dashboard_prepare: AI meaning suggestions after a merge (never numbers)."""
import json

import pytest
from fastapi.testclient import TestClient

from app.llm import client as llm
from app.llm.client import FakeLlm, LlmReply
from app.main import app
from app.models import DashFigureMeta, DashPrepareRun, Job
from app.modules.dashboard import config, meaning, prepare
from app.modules.jobs import service as jobs
from app.modules.web_warehouse import service as web_service
from tests.web_warehouse.helpers import new_survey, saved_table
from tests.web_warehouse.test_merge import merged, web

client = TestClient(app)


@pytest.fixture
def no_workers(monkeypatch):
    monkeypatch.setattr(jobs._executor, "submit", lambda *a, **k: None)


@pytest.fixture
def fake():
    def install(*replies):
        f = FakeLlm(list(replies))
        llm.set_client(f)
        return f
    yield install
    llm.set_client(None)


def _unknown(db, s, name, header):
    t = saved_table(db, s, ["District", header], [["Patna", "5"], ["Gaya", "3"]], name=name, year="2019-2020")
    web_service.build_clean(db, survey_id=s, table=t.key)
    web_service.build_master(db, survey_id=s, table=t.key)
    return t


def _survey(db):
    s = new_survey()
    merged(db, s, [], [_unknown(db, s, "Odd things", "Banana exports"),
                       _unknown(db, s, "Clinics", "Mango yield")])
    return s


def _ids(db, s):
    """Figures whose direction nobody knows yet."""
    from app.modules.dashboard_report import service as rs
    ctx = rs.load_context(db, s)
    ms = meaning.load(db, s, ctx.figures)
    pending = [f for f in prepare.gaps(ms) if ms[f].how["direction"] == "default"]
    return ctx, pending


def _reply(figures, steps=None):
    return LlmReply(content=json.dumps({"figures": figures, "steps": steps or []}))


def test_prepare_writes_assistant_guesses_with_fake_llm(db, fake):
    s = _survey(db)
    ctx, pending = _ids(db, s)
    assert len(pending) >= 2
    a, b = pending[:2]
    f = fake(_reply([{"id": a, "direction": "down", "theme": "Odd things"}, {"id": b, "direction": "up"}]))
    out = prepare.run(db, s)
    assert out["ai_calls"] == 1 and len(f.calls) == 1
    prompt = json.dumps(f.calls[0])
    assert "Never write numbers" in prompt
    ms = meaning.load(db, s, ctx.figures)
    assert (ms[a].direction, ms[a].how["direction"]) == ("down", "assistant")
    assert ms[a].theme == "Odd things"
    run = db.query(DashPrepareRun).filter(DashPrepareRun.survey_id == s).one()
    assert run.status == "succeeded" and run.ai_calls == 1


def test_person_and_dictionary_never_overwritten(db, fake):
    s = _survey(db)
    ctx, pending = _ids(db, s)
    a = pending[0]
    config.save(db, s, {"figures": {a: {"direction": "neutral"}}}, 0, "u", ctx.figures)
    kpi = next((f.id for f in ctx.figures if meaning.load(db, s, ctx.figures)[f.id].how["direction"] == "dictionary"),
               None)
    guesses = [{"id": a, "direction": "up"}] + ([{"id": kpi, "direction": "down"}] if kpi else [])
    fake(_reply(guesses))
    prepare.run(db, s)
    ms = meaning.load(db, s, ctx.figures)
    assert (ms[a].direction, ms[a].how["direction"]) == ("neutral", "person")
    if kpi:
        assert ms[kpi].how["direction"] == "dictionary"


def test_no_key_or_error_leaves_neutral_and_run_succeeds(db, fake):
    s = _survey(db)
    fake(RuntimeError("no key"))
    out = prepare.run(db, s)
    assert out["pending"] > 0 and out["ai_calls"] == 1
    run = db.query(DashPrepareRun).filter(DashPrepareRun.survey_id == s).one()
    assert run.status == "succeeded"


def test_invalid_guess_values_dropped(db, fake):
    s = _survey(db)
    ctx, pending = _ids(db, s)
    a, b = pending[:2]
    fake(_reply([{"id": a, "direction": "better"}, {"id": "nope", "direction": "up"},
                 {"id": b, "direction": "down"}]))
    prepare.run(db, s)
    ms = meaning.load(db, s, ctx.figures)
    assert ms[a].how["direction"] == "default"
    assert ms[b].how["direction"] == "assistant"
    assert not db.query(DashFigureMeta).filter(DashFigureMeta.survey_id == s,
                                               DashFigureMeta.figure_key == "nope").count()


def test_same_fingerprint_no_second_call(db, fake):
    s = _survey(db)
    _, pending = _ids(db, s)
    f = fake(_reply([{"id": pending[0], "direction": "up"}]))
    prepare.run(db, s)
    second = prepare.run(db, s)
    assert len(f.calls) == 1 and second["ai_calls"] == 0


def test_merge_job_enqueues_prepare(db, no_workers):
    s = new_survey()
    t = web(db, s, [["Patna", "5"], ["Gaya", "3"]])
    other = web(db, s, [["Patna", "7"]], name="Clinics")
    job = Job(job_type="merge", status="queued")
    db.add(job)
    db.commit()
    jobs._run(job.id, {"survey_id": s, "connectors": [], "web_tables": [t.key, other.key]})
    db.expire_all()
    assert db.get(Job, job.id).status == "succeeded"
    queued = [j for j in db.query(Job).filter(Job.job_type == "dashboard_prepare").all()
              if (j.result or {}).get("request", {}).get("survey_id") == s]
    assert len(queued) == 1
    prepare.enqueue_after_merge(db, s)      # one already queued: no second
    assert len([j for j in db.query(Job).filter(Job.job_type == "dashboard_prepare").all()
                if (j.result or {}).get("request", {}).get("survey_id") == s]) == 1


def test_prepare_endpoint_202(db, no_workers):
    s = _survey(db)
    resp = client.post(f"/dashboards/{s}/prepare")
    assert resp.status_code == 202 and resp.json()["job_id"]
    assert client.post(f"/dashboards/{new_survey()}/prepare").status_code == 404
