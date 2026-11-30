"""Runner: step order, failure policy, overlap rules, reaper (Task 3)."""
import pytest
from pydantic import BaseModel

from app.models import Workflow, WorkflowRun, WorkflowStep
from app.modules.workflows import registry, runner
from app.modules.workflows.context import StepResult
from app.modules.workflows.registry import Step, WorkflowType


class FlowCfg(BaseModel):
    label: str


def ok(ctx):
    ctx.state.setdefault("seen", []).append(ctx.run.id)
    return StepResult("succeeded", result={"n": 1})


def boom(ctx):
    raise RuntimeError("source exploded")


def bad(ctx):
    return StepResult("failed", error="nope")


def _workflow(db, type_name, steps, config=None):
    registry.register(WorkflowType(name=type_name, config_model=FlowCfg, steps=tuple(steps)))
    wf = Workflow(type=type_name, partner_id=None, survey_id=None, name=type_name,
                  config=config if config is not None else {"label": "x"},
                  schedule={"kind": "manual", "time": None, "weekday": None})
    db.add(wf); db.commit()
    return wf


def _run_now(db, wf):
    run = runner.start_run(db, wf.id, "manual", submit=False)
    runner.execute_run(run.id)
    db.expire_all()
    run = db.get(WorkflowRun, run.id)
    steps = db.query(WorkflowStep).filter_by(run_id=run.id).order_by(WorkflowStep.position).all()
    return run, steps


def test_steps_run_in_order_and_are_recorded(db):
    wf = _workflow(db, "t_order", [Step("a", ok), Step("b", ok), Step("c", ok)])
    run, steps = _run_now(db, wf)
    assert run.status == "succeeded"
    assert [s.position for s in steps] == [0, 1, 2]
    assert [s.name for s in steps] == ["a", "b", "c"]
    assert all(s.started_at and s.finished_at for s in steps)
    assert run.state["seen"] == [run.id] * 3
    assert run.started_at and run.finished_at and run.workflow_version == 1


def test_stop_failure_skips_rest_but_runs_always_steps(db):
    wf = _workflow(db, "t_stop", [Step("ok", ok), Step("boom", boom), Step("later", ok),
                                  Step("report", ok, always=True)])
    run, steps = _run_now(db, wf)
    assert run.status == "failed"
    assert [s.status for s in steps] == ["succeeded", "failed", "skipped", "succeeded"]
    assert "source exploded" in steps[1].error


def test_continue_failure_gives_partial(db):
    wf = _workflow(db, "t_cont", [Step("bad", bad, on_failure="continue"), Step("ok", ok)])
    run, steps = _run_now(db, wf)
    assert run.status == "partial"
    assert [s.status for s in steps] == ["failed", "succeeded"]


def test_manual_run_while_running_raises(db):
    wf = _workflow(db, "t_busy_manual", [Step("a", ok)])
    db.add(WorkflowRun(workflow_id=wf.id, workflow_version=1, trigger="manual", status="running"))
    db.commit()
    with pytest.raises(runner.RunInProgress):
        runner.start_run(db, wf.id, "manual", submit=False)


def test_scheduled_run_while_running_is_skipped(db):
    wf = _workflow(db, "t_busy_sched", [Step("a", ok)])
    db.add(WorkflowRun(workflow_id=wf.id, workflow_version=1, trigger="manual", status="queued"))
    db.commit()
    run = runner.start_run(db, wf.id, "schedule", submit=False)
    assert run.status == "skipped" and run.trigger == "schedule"


def test_reap_marks_interrupted_and_allows_new_run(db):
    wf = _workflow(db, "t_reap", [Step("a", ok)])
    stuck = WorkflowRun(workflow_id=wf.id, workflow_version=1, trigger="schedule", status="running")
    db.add(stuck); db.commit()
    assert runner.reap_interrupted_runs(db) >= 1
    db.refresh(stuck)
    assert stuck.status == "interrupted"
    assert "server restarted" in stuck.error and stuck.finished_at
    fresh = runner.start_run(db, wf.id, "manual", submit=False)
    assert fresh.status == "queued"


def test_invalid_config_fails_run_without_steps(db):
    wf = _workflow(db, "t_badcfg", [Step("a", ok)], config={"wrong": 1})
    run, steps = _run_now(db, wf)
    assert run.status == "failed"
    assert "label" in run.error
    assert steps == []


def test_previous_run_is_latest_good_run(db):
    seen = {}

    def remember(ctx):
        seen[ctx.run.id] = ctx.previous_run.id if ctx.previous_run else None
        return StepResult("succeeded")

    wf = _workflow(db, "t_prev", [Step("r", remember)])
    first, _ = _run_now(db, wf)
    second, _ = _run_now(db, wf)
    assert seen[first.id] is None
    assert seen[second.id] == first.id


def test_progress_is_visible_while_running(db):
    def talk(ctx):
        ctx.progress("halfway")
        from app.db.session import SessionLocal
        other = SessionLocal()
        try:
            assert other.get(WorkflowRun, ctx.run.id).state.get("progress") == "halfway"
        finally:
            other.close()
        return StepResult("succeeded")

    wf = _workflow(db, "t_progress", [Step("talk", talk)])
    run, steps = _run_now(db, wf)
    assert steps[0].status == "succeeded", steps[0].error


def test_database_allows_one_active_run_per_workflow(db):
    from sqlalchemy.exc import IntegrityError
    wf = _workflow(db, "t_one_active", [Step("a", ok)])
    db.add(WorkflowRun(workflow_id=wf.id, workflow_version=1, trigger="manual", status="queued"))
    db.commit()
    db.add(WorkflowRun(workflow_id=wf.id, workflow_version=1, trigger="manual", status="running"))
    with pytest.raises(IntegrityError):
        db.commit()
    db.rollback()
    for _ in range(2):  # finished runs don't count
        db.add(WorkflowRun(workflow_id=wf.id, workflow_version=1, trigger="manual",
                           status="succeeded"))
    db.commit()


def test_racing_starts_second_is_refused(db, monkeypatch):
    """Both presses pass the 'is one going?' check before either inserts."""
    wf = _workflow(db, "t_race", [Step("a", ok)])
    first = runner.start_run(db, wf.id, "manual", submit=False)
    monkeypatch.setattr(runner, "_busy_run", lambda db_, workflow_id: None)
    with pytest.raises(runner.RunInProgress):
        runner.start_run(db, wf.id, "manual", submit=False)
    skipped = runner.start_run(db, wf.id, "schedule", submit=False)
    assert skipped.status == "skipped"
    assert db.get(WorkflowRun, first.id).status == "queued"
