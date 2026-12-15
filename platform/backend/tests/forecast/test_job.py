import pytest
from fastapi.testclient import TestClient

from app.core.config import settings
from app.main import app
from app.models import DashForecast, DashForecastRun, Job
from app.modules.dashboard import context, prepare
from app.modules.forecast import job, runner, store
from app.modules.jobs import service as jobs

client = TestClient(app)


@pytest.fixture
def no_workers(monkeypatch):
    monkeypatch.setattr(jobs._executor, "submit", lambda *a, **k: None)
    monkeypatch.setattr(jobs._forecast_executor, "submit", lambda *a, **k: None)


def test_run_stores_estimates_and_refusals(db, six_year_ctx, fake_backend):
    fake_backend.auto = True
    result = job.run(db, 1)
    assert result["status"] == "succeeded" and result["counts"]["estimated"] > 0
    assert set(result["counts"]) == {"series", "estimated", "irregular", "too_few", "break"}
    assert store.current(db, 1).merged_dataset_id == context.latest_merge(db, 1)
    statuses = {r.status for r in db.query(DashForecast).filter(DashForecast.run_id == result["run_id"])}
    assert "ok" in statuses


def test_named_figures_go_first_and_districts_in_their_own_chunk(db, six_year_ctx, fake_backend):
    from app.modules.forecast import series as series_mod
    fake_backend.auto = True
    job.run(db, 1)
    frame = fake_backend.last_input
    usable = series_mod.eligible(six_year_ctx["ctx"].figures)
    named = [f.id for f in usable if f.named]
    assert named and frame.iloc[0]["item_id"].split("|")[0] == named[0]
    kinds = frame.groupby("chunk")["item_id"].apply(lambda s: {i.split("|")[1].startswith("d:") for i in s})
    assert all(len(k) == 1 for k in kinds)    # a chunk never mixes districts with India/states


def test_budget_hit_keeps_partial(db, six_year_ctx, fake_backend):
    fake_backend.auto = True
    fake_backend.timed_out_after_chunks = 1
    result = job.run(db, 1)
    assert result["status"] == "partial"
    assert db.query(DashForecast).filter(DashForecast.run_id == result["run_id"]).count() > 0
    assert store.current(db, 1).id == result["run_id"]


def test_time_out_with_no_estimate_is_failed(db, six_year_ctx, fake_backend):
    fake_backend.timed_out_after_chunks = 0
    before = store.current(db, 1)
    result = job.run(db, 1)
    assert result["status"] == "failed"
    assert (store.current(db, 1) or before) == before


def test_missing_python_marks_unavailable(db, six_year_ctx, monkeypatch):
    runner.set_backend(None)
    monkeypatch.setattr(settings, "forecast_python", "")
    result = job.run(db, 1)
    assert result["status"] == "unavailable"
    run = db.get(DashForecastRun, result["run_id"])
    assert run.error and "forecast" in run.error.lower()


def test_other_error_marks_failed(db, six_year_ctx):
    def boom(frame, timeout):
        raise ValueError("kaboom")
    runner.set_backend(boom)
    try:
        result = job.run(db, 1)
    finally:
        runner.set_backend(None)
    assert result["status"] == "failed"


def test_nothing_merged_is_skipped(db, monkeypatch):
    from app.modules.dashboard_report.summary import SummaryError

    def none(db, sid):
        raise SummaryError("nothing merged")
    monkeypatch.setattr(context, "get_context", none)
    assert job.run(db, 1) == {"status": "skipped"}


def test_enqueue_skips_when_disabled_or_queued(db, monkeypatch):
    made = []
    monkeypatch.setattr(jobs, "enqueue", lambda db_, jt, **kw: made.append((jt, kw)))
    monkeypatch.setattr(settings, "forecast_enabled", False)
    job.enqueue(db, 41)
    assert made == []
    monkeypatch.setattr(settings, "forecast_enabled", True)
    job.enqueue(db, None)
    assert made == []
    job.enqueue(db, 41)
    assert made == [("dashboard_forecast", {"payload": {"survey_id": 41}})]
    db.add(Job(job_type="dashboard_forecast", status="queued", result={"request": {"survey_id": 42}}))
    db.commit()
    job.enqueue(db, 42)
    assert len(made) == 1


def test_merge_job_still_succeeds_when_forecast_enqueue_raises(db, monkeypatch, no_workers):
    def boom(*a):
        raise RuntimeError("x")
    monkeypatch.setattr(job, "enqueue", boom)
    prepare.enqueue_after_merge(db, 1)   # must not raise


def test_api_post_and_get(db, six_year_ctx, fake_backend, no_workers):
    r = client.post("/dashboards/1/forecast")
    assert r.status_code == 202 and r.json()["job_id"]
    fake_backend.auto = True
    job.run(db, 1)
    got = client.get("/dashboards/1/forecast").json()
    assert got["status"] in ("succeeded", "partial") and got["up_to_date"] is True
    six_year_ctx["merge"] = "m2"
    assert client.get("/dashboards/1/forecast").json()["up_to_date"] is False
