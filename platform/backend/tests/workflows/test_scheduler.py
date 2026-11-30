"""Scheduler: next slot maths, claim-and-advance, catch-up (Task 4)."""
import itertools
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from app.models import Workflow, WorkflowRun
from app.modules.workflows import runner
from app.modules.workflows.scheduler import default_slot, next_run_after, tick

IST = ZoneInfo("Asia/Kolkata")
_survey_ids = itertools.count(4000)
DAILY = {"kind": "daily", "time": "02:30", "weekday": None}


def test_daily_next_slot():
    after = datetime(2026, 11, 23, 1, 0, tzinfo=IST)
    got = next_run_after(DAILY, after)
    assert got == datetime(2026, 11, 23, 2, 30, tzinfo=IST)
    assert got.utcoffset() == timedelta(0)  # returned in UTC


def test_next_run_after_exact_slot_moves_forward():
    at = datetime(2026, 11, 23, 2, 30, tzinfo=IST)
    assert next_run_after(DAILY, at) == at + timedelta(days=1)


def test_daily_after_slot_goes_to_tomorrow():
    after = datetime(2026, 11, 23, 9, 0, tzinfo=IST)
    assert next_run_after(DAILY, after) == datetime(2026, 11, 24, 2, 30, tzinfo=IST)


def test_weekly_next_slot():
    monday = datetime(2026, 11, 23, 10, 0, tzinfo=IST)
    weekly = {"kind": "weekly", "time": "03:00", "weekday": 2}
    assert next_run_after(weekly, monday) == datetime(2026, 11, 25, 3, 0, tzinfo=IST)
    # Same weekday, slot already passed -> next week.
    wed_late = datetime(2026, 11, 25, 4, 0, tzinfo=IST)
    assert next_run_after(weekly, wed_late) == datetime(2026, 12, 2, 3, 0, tzinfo=IST)


def test_manual_has_no_next():
    assert next_run_after({"kind": "manual", "time": None, "weekday": None},
                          datetime.now(timezone.utc)) is None


def test_default_slot_in_window():
    for wid in ("a1", "b2", "c3", "zz", "0123456789ab"):
        slot = default_slot(wid)
        h, m = map(int, slot.split(":"))
        assert 1 <= h <= 4 and 0 <= m <= 59
        assert default_slot(wid) == slot  # stable


class _NoPool:
    def submit(self, *args, **kwargs):
        return None


def _wf(db, name, schedule, next_run_at, enabled=True):
    wf = Workflow(type="etl_refresh", partner_id=None, survey_id=next(_survey_ids), name=name, config={},
                  schedule=schedule, next_run_at=next_run_at, enabled=enabled)
    db.add(wf); db.commit()
    return wf


def _runs(db, wf):
    return db.query(WorkflowRun).filter_by(workflow_id=wf.id).all()


def test_tick_catch_up_runs_once(db, monkeypatch):
    monkeypatch.setattr(runner, "_executor", _NoPool())
    now = datetime(2026, 11, 23, 12, 0, tzinfo=timezone.utc)
    wf = _wf(db, "catchup", DAILY, now - timedelta(days=3))
    started = tick(db, now)
    assert len([r for r in _runs(db, wf) if r.id in started]) == 1
    tick(db, now)
    assert len(_runs(db, wf)) == 1
    db.refresh(wf)
    assert wf.next_run_at.replace(tzinfo=wf.next_run_at.tzinfo or timezone.utc) > now


def test_tick_ignores_disabled_and_manual(db, monkeypatch):
    monkeypatch.setattr(runner, "_executor", _NoPool())
    now = datetime(2026, 11, 24, 12, 0, tzinfo=timezone.utc)
    off = _wf(db, "off", DAILY, now - timedelta(hours=1), enabled=False)
    manual = _wf(db, "manual", {"kind": "manual", "time": None, "weekday": None}, None)
    tick(db, now)
    assert _runs(db, off) == [] and _runs(db, manual) == []


def test_tick_skips_workflow_claimed_by_someone_else(db, monkeypatch):
    """Two schedulers (two app processes) waking together start one run."""
    monkeypatch.setattr(runner, "_executor", _NoPool())
    now = datetime(2026, 11, 25, 12, 0, tzinfo=timezone.utc)
    wf = _wf(db, "claimed", DAILY, now - timedelta(minutes=5))
    from app.db.session import SessionLocal
    other = SessionLocal()
    try:
        tick(other, now)
    finally:
        other.close()
    tick(db, now)
    assert len(_runs(db, wf)) == 1
