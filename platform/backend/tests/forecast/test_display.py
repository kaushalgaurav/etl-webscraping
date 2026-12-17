import pytest
from sqlalchemy.exc import OperationalError

from app.modules.dashboard import config, service
from app.modules.dashboard.scope import Filters
from app.modules.forecast import display, estimate, store

KEY_FIG = "KPI-10"


def _state(db, flt=None):
    return service._State(db, 1, flt or Filters(state="Bihar"))


def _for(db, flt=None):
    st = _state(db, flt)
    return display.for_scope(db, st.ctx, 1, st.scope, st.figures, st.meanings)


def test_ready_has_estimates_with_sentences(db, ctx_with_run):
    status, found = _for(db)
    assert status == "ready" and KEY_FIG in found
    fe = found[KEY_FIG]
    assert fe.status == "ok" and fe.sentence.startswith("Estimate for") and fe.numbers
    assert [e.step for e in fe.estimates] == [1, 2] and fe.history[-1][0] == "2019-2020"


def test_india_and_district_scopes_use_their_own_place(db, ctx_with_run):
    assert _for(db, Filters())[0] == "ready"
    assert _for(db, Filters(state="Bihar", district="Patna"))[0] == "ready"


def test_refused_rows_are_not_returned(db, ctx_with_run):
    _, found = _for(db)
    run = store.current(db, 1)
    refused = [r.figure_key for r in db.query(type(store.rows_for_place(db, run.id, "s:Bihar")[0]))
               .filter_by(run_id=run.id, status="refused")]
    to_key = config.key_maps(db, 1, _state(db).ctx.figures)[1]
    assert all(to_key[k] not in found for k in refused if k in to_key)


def _no_queued_runs(db):
    from app.models import Job
    db.query(Job).filter(Job.job_type == "dashboard_forecast").delete()
    db.commit()


def _queue_run(db, survey_id):
    from app.models import Job
    db.add(Job(job_type="dashboard_forecast", status="queued", result={"request": {"survey_id": survey_id}}))
    db.commit()


def test_stale_run_shows_updating(db, ctx_with_run, monkeypatch):
    monkeypatch.setattr(display, "latest_merge", lambda db_, sid: "newer")
    _queue_run(db, 1)
    assert _for(db) == ("updating", {})


def test_stale_run_with_nothing_queued_is_none_not_updating_forever(db, ctx_with_run, monkeypatch):
    """Review: no run would ever come, yet the Dashboard said 'Estimates are being updated'."""
    monkeypatch.setattr(display, "latest_merge", lambda db_, sid: "newer")
    _no_queued_runs(db)
    assert _for(db) == ("none", {})


def test_estimates_turned_off_show_none(db, ctx_with_run, monkeypatch):
    from app.core.config import settings
    from app.modules.forecast import runner
    runner.set_backend(None)
    monkeypatch.setattr(settings, "forecast_enabled", False)
    _queue_run(db, 1)
    assert _for(db) == ("none", {})


def test_interrupted_run_is_queued_again_at_startup(db, ctx_with_run, monkeypatch):
    """Review: a restart mid-run left the survey without estimates until the next merge."""
    import importlib

    from app.core.config import settings
    from app.modules.jobs import service as jobs
    init_db = importlib.import_module("app.db.init_db")
    _no_queued_runs(db)
    monkeypatch.setattr(settings, "forecast_enabled", True)
    monkeypatch.setattr(jobs._forecast_executor, "submit", lambda *a, **k: None)
    monkeypatch.setattr(display, "latest_merge", lambda db_, sid: "m2")
    store.start_run(db, 1, "m2", "job-x", "m")
    init_db._reap_forecast_runs(db)
    assert _for(db) == ("updating", {})


def test_flat_irregular_history_is_not_shown(db, ctx_with_run):
    """Review: 'Too irregular to estimate: values have moved between 0 and 0.'"""
    from app.models import DashForecast
    run = store.current(db, 1)
    key = config.key_maps(db, 1, _state(db).ctx.figures)[0][KEY_FIG]
    for r in db.query(DashForecast).filter_by(run_id=run.id, place_key="s:Bihar", figure_key=key):
        r.status, r.history = "irregular", [["2018-2019", 0.0], ["2019-2020", 0.0]]
    db.commit()
    assert KEY_FIG not in _for(db)[1]


def test_older_year_is_older_period(db, ctx_with_run):
    status, found = _for(db, Filters(state="Bihar", period="2018-2019|MonthUpToMarch"))
    assert status == "older_period" and found == {}


def test_part_year_of_latest_year_still_ready(db, ctx_with_run):
    assert _for(db, Filters(state="Bihar", period="2019-2020|MonthUpToJune"))[0] == "ready"


def test_missing_tables_is_none(db, ctx_with_run, monkeypatch):
    def boom(*a):
        raise OperationalError("select", {}, Exception("no such table"))
    monkeypatch.setattr(store, "current", boom)
    assert _for(db) == ("none", {})


def test_quarterly_history_is_summed_into_years(db, ctx_with_run, monkeypatch):
    st = _state(db)
    key = config.key_maps(db, 1, st.ctx.figures)[0]["deliveries_hmis"]
    run = store.start_run(db, 1, "m1", None, "m")
    hist = [[f"{y} Q{q}", 10.0] for y in ("2017-2018", "2018-2019") for q in range(1, 5)] + [["2019-2020 Q1", 10.0]]
    rows = [{"figure_key": key, "place_key": "s:Bihar", "freq": "quarter", "history": hist,
             "target": t, "step": i, "value": 40.0, "low": 30.0, "high": 50.0, "status": "ok", "reason": None}
            for i, t in ((1, "2019-2020"), (2, "2020-2021"))]
    store.save(db, run, rows)
    store.finish(db, run, "succeeded", {}, 1.0)
    _, found = _for(db)
    assert found["deliveries_hmis"].history == [("2017-2018", 40.0), ("2018-2019", 40.0)]
    assert found["deliveries_hmis"].sentence.startswith("Estimate for 2019-2020: about 40")


def test_irregular_has_history_and_no_estimate_numbers(db, ctx_with_run):
    st = _state(db)
    key = config.key_maps(db, 1, st.ctx.figures)[0]["pct_anc4_hmis"]
    run = store.start_run(db, 1, "m1", None, "m")
    hist = [["2017-2018", 10.0], ["2018-2019", 60.0]]
    rows = [{"figure_key": key, "place_key": "s:Bihar", "freq": "year", "history": hist, "target": t,
             "step": i, "value": 30.0, "low": 0.0, "high": 90.0, "status": "irregular", "reason": None}
            for i, t in ((1, "2019-2020"), (2, "2020-2021"))]
    store.save(db, run, rows)
    store.finish(db, run, "succeeded", {}, 1.0)
    _, found = _for(db)
    fe = found["pct_anc4_hmis"]
    assert fe.status == "irregular" and fe.sentence.startswith("Too irregular to estimate")


def test_unavailable_run_shows_none_not_updating_forever(db, ctx_with_run):
    """Review fix: a run that ended unavailable/failed for the latest merge must not read as 'being updated'."""
    run = store.start_run(db, 77, "m1", None, "m")
    store.finish(db, run, "unavailable", {}, 0.1, "The forecast environment is not set up.")
    st = _state(db)
    assert display.for_scope(db, st.ctx, 77, st.scope, st.figures, st.meanings) == ("none", {})
    _no_queued_runs(db)
    assert display.for_scope(db, st.ctx, 78, st.scope, st.figures, st.meanings) == ("none", {})   # never run
    _queue_run(db, 78)
    assert display.for_scope(db, st.ctx, 78, st.scope, st.figures, st.meanings) == ("updating", {})


def test_summary_reports_the_last_failed_run_when_nothing_is_current(db, six_year_ctx):
    from app.modules.forecast import job
    run = store.start_run(db, 79, "m1", None, "m")
    store.finish(db, run, "unavailable", {}, 0.1, "not set up")
    got = job.summary(db, 79)
    assert got["status"] == "unavailable" and got["error"] == "not set up" and got["up_to_date"] is False


def test_outdated_data_says_so_and_shows_no_estimate(db, ctx_with_run, monkeypatch):
    """The data ends in 2019-2020 but it is 2026: no estimate, and the screen says why."""
    from datetime import date

    from app.modules.forecast import job, series
    monkeypatch.setattr(series, "today", lambda: date(2026, 12, 15))
    result = job.run(db, 107)
    assert result["counts"]["outdated"] > 0 and result["counts"]["estimated"] == 0
    st = _state(db)
    status, found = display.for_scope(db, st.ctx, 107, st.scope, st.figures, st.meanings)
    assert (status, found) == ("outdated", {})
    assert display.outdated_note(db, 107, st.scope) == (
        "No estimates: the latest data is for 2019-2020, too far back to estimate the coming years.")
