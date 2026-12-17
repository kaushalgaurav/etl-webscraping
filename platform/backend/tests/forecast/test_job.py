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
    assert set(result["counts"]) == {"series", "estimated", "irregular", "too_few", "break", "outdated"}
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
    result = job.run(db, 104)            # a survey with no earlier run: the partial one is accepted
    assert result["status"] == "partial"
    assert db.query(DashForecast).filter(DashForecast.run_id == result["run_id"]).count() > 0
    assert store.current(db, 104).id == result["run_id"]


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


def test_availability_is_checked_before_the_expensive_build(db, six_year_ctx, monkeypatch):
    from app.modules.forecast import series as series_mod
    runner.set_backend(None)
    monkeypatch.setattr(settings, "forecast_python", "")
    monkeypatch.setattr(series_mod, "build", lambda *a: (_ for _ in ()).throw(AssertionError("built first")))
    assert job.run(db, 1)["status"] == "unavailable"


def test_no_chunks_means_the_worker_is_not_started(db, six_year_ctx, fake_backend, monkeypatch):
    from app.modules.forecast import series as series_mod
    monkeypatch.setattr(series_mod, "build", lambda ctx, figs: ([], []))
    fake_backend.last_input = None
    assert job.run(db, 1)["status"] == "succeeded" and fake_backend.last_input is None


def test_run_is_stamped_with_the_merge_read_before_loading(db, six_year_ctx, fake_backend, monkeypatch):
    fake_backend.auto = True
    real = context.get_context

    def loading_while_a_newer_merge_lands(db_, sid):
        six_year_ctx["merge"] = "m2"          # a merge commits while the context loads
        return real(db_, sid)
    monkeypatch.setattr(context, "get_context", loading_while_a_newer_merge_lands)
    six_year_ctx["merge"] = "m1"
    result = job.run(db, 1)
    assert db.get(DashForecastRun, result["run_id"]).merged_dataset_id == "m1"


def test_a_weaker_partial_run_keeps_the_previous_good_one(db, six_year_ctx, fake_backend):
    fake_backend.auto = True
    good = job.run(db, 2 + 100)       # survey id 102: its own history
    assert good["status"] == "succeeded"
    fake_backend.timed_out_after_chunks = 1
    weak = job.run(db, 102)
    assert weak["status"] == "failed" and "kept" in db.get(DashForecastRun, weak["run_id"]).error
    assert store.current(db, 102).id == good["run_id"]


def test_partial_run_records_why(db, six_year_ctx, fake_backend):
    fake_backend.auto = True
    fake_backend.timed_out_after_chunks = 1
    result = job.run(db, 103)         # nothing earlier: partial is accepted
    assert result["status"] == "partial" and db.get(DashForecastRun, result["run_id"]).error


def test_non_finite_model_output_is_dropped(db, six_year_ctx, fake_backend):
    nan = float("nan")
    fake_backend.reply = {"KPI-10|india": [(nan, nan, nan)] * 2}
    fake_backend.auto = True
    result = job.run(db, 1)
    keys = {r.figure_key for r in db.query(DashForecast).filter(DashForecast.run_id == result["run_id"],
                                                              DashForecast.place_key == "india",
                                                              DashForecast.status == "ok")}
    from app.modules.dashboard import config
    assert config.key_maps(db, 1, six_year_ctx["ctx"].figures)[0]["KPI-10"] not in keys


def test_progress_is_logged_for_the_terminal(db, six_year_ctx, fake_backend, caplog):
    import logging
    fake_backend.auto = True
    with caplog.at_level(logging.INFO, logger="app"):
        job.run(db, 105)
    text = caplog.text
    assert "forecast survey 105: started" in text and "series to estimate" in text and "succeeded" in text


def test_unavailable_is_logged_as_a_warning(db, six_year_ctx, monkeypatch, caplog):
    import logging
    runner.set_backend(None)
    monkeypatch.setattr(settings, "forecast_python", "")
    with caplog.at_level(logging.INFO, logger="app"):
        job.run(db, 106)
    assert any(r.levelno == logging.WARNING and "unavailable" in r.getMessage() for r in caplog.records)


def test_worker_crash_after_some_chunks_is_partial_with_its_error(db, six_year_ctx, caplog):
    """Review: a crash read as 'Time budget reached' and its error was thrown away."""
    def crashes_after_one_chunk(frame, timeout):
        first = frame[frame["chunk"] == 0]
        rows = [{"item_id": i, "step": s, "lo": 1.0, "mid": 2.0, "hi": 3.0}
                for i in first["item_id"].unique() for s in range(1, 9)]
        import pandas as pd
        return pd.DataFrame(rows), runner.Stopped("crash", "ValueError: something in chunk 1")
    runner.set_backend(crashes_after_one_chunk)
    try:
        result = job.run(db, 905)   # a survey with no earlier run
    finally:
        runner.set_backend(None)
    error = db.get(DashForecastRun, result["run_id"]).error
    assert result["status"] == "partial" and "stopped with an error" in error and "chunk 1" in error
    assert "Time budget" not in error and "something in chunk 1" in caplog.text


def test_worker_crash_with_nothing_written_is_failed(db, six_year_ctx):
    def crashes(frame, timeout):
        raise runner.ForecastFailed("ValueError: boom")
    runner.set_backend(crashes)
    try:
        result = job.run(db, 906)
    finally:
        runner.set_backend(None)
    assert result["status"] == "failed" and "boom" in db.get(DashForecastRun, result["run_id"]).error


def test_post_reuses_a_run_already_queued(db, six_year_ctx, no_workers):
    first = client.post("/dashboards/1/forecast").json()["job_id"]
    assert client.post("/dashboards/1/forecast").json()["job_id"] == first


def test_building_series_counts_against_the_time_budget(db, six_year_ctx, fake_backend, monkeypatch):
    from app.modules.forecast import series as series_mod
    clock = {"now": 1000.0}
    monkeypatch.setattr(job.time, "monotonic", lambda: clock["now"])
    real_build = series_mod.build

    def slow_build(*a, **k):
        clock["now"] += 300
        return real_build(*a, **k)
    monkeypatch.setattr(series_mod, "build", slow_build)
    seen = []
    fake_backend.auto = True
    real_call = fake_backend.__call__
    monkeypatch.setattr(runner, "_backend", lambda frame, timeout: (seen.append(timeout), real_call(frame, timeout))[1])
    job.run(db, 907, budget_seconds=1000)
    assert seen and seen[0] == pytest.approx(700)
