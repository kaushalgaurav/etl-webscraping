from app.models import DashForecast
from app.modules.forecast import store


def _row(key, place):
    return {"figure_key": key, "place_key": place, "freq": "year", "history": [],
            "status": "refused", "reason": "too_few"}


def test_finish_succeeded_replaces_older_runs(db):
    old = store.start_run(db, 7, "m1", None, "amazon/chronos-3-mini")
    store.save(db, old, [_row("hmis:x", "india")])
    store.finish(db, old, "succeeded", {}, 1.0)
    new = store.start_run(db, 7, "m2", None, "amazon/chronos-3-mini")
    store.save(db, new, [_row("hmis:x", "india")])
    store.finish(db, new, "partial", {}, 1.0)
    assert store.current(db, 7).id == new.id
    assert db.query(DashForecast).filter(DashForecast.survey_id == 7).count() == 1


def test_failed_run_keeps_previous_current(db):
    ok = store.start_run(db, 8, "m1", None, "m"); store.finish(db, ok, "succeeded", {}, 1.0)
    bad = store.start_run(db, 8, "m2", None, "m"); store.finish(db, bad, "failed", {}, 1.0, "boom")
    assert store.current(db, 8).id == ok.id


def test_reap_marks_running_failed(db):
    run = store.start_run(db, 9, "m1", None, "m")
    assert len(store.reap_interrupted(db)) >= 1
    db.refresh(run)
    assert run.status == "failed"


def test_rows_for_place_filters(db):
    run = store.start_run(db, 10, "m1", None, "m")
    store.save(db, run, [_row("a", "india"), _row("a", "s:Bihar")])
    assert [r.place_key for r in store.rows_for_place(db, run.id, "s:Bihar")] == ["s:Bihar"]
