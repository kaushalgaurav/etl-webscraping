"""Starting the engine with the app (Task 14)."""
from sqlalchemy.exc import ProgrammingError

from app.modules.workflows import lifecycle, runner, scheduler


def test_missing_tables_skip_engine_instead_of_crashing(monkeypatch, caplog):
    def no_tables(db):
        raise ProgrammingError("SELECT", {}, Exception('relation "workflow_runs" does not exist'))

    started = []
    monkeypatch.setattr(runner, "reap_interrupted_runs", no_tables)
    monkeypatch.setattr(scheduler, "start", lambda: started.append(True))
    assert lifecycle.start() is False
    assert started == []
    assert "alembic upgrade head" in caplog.text


def test_start_reaps_then_starts_scheduler(monkeypatch):
    order = []
    monkeypatch.setattr(runner, "reap_interrupted_runs", lambda db: order.append("reap") or 0)
    monkeypatch.setattr(scheduler, "start", lambda: order.append("scheduler"))
    assert lifecycle.start() is True
    assert order == ["reap", "scheduler"]
