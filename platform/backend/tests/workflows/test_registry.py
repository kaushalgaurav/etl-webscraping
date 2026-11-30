"""Workflow type registry and the run-status rule (Task 2)."""
import pytest
from pydantic import BaseModel

from app.modules.workflows import registry
from app.modules.workflows.context import RunContext, StepResult
from app.modules.workflows.registry import Step, UnknownWorkflowType, WorkflowType


class _Cfg(BaseModel):
    pass


def _ok(ctx):
    return StepResult("succeeded")


def test_register_and_get():
    wt = WorkflowType(name="test_type", config_model=_Cfg, steps=(Step("a", _ok),))
    registry.register(wt)
    assert registry.get_type("test_type") is wt
    assert "test_type" in registry.registered()
    replacement = WorkflowType(name="test_type", config_model=_Cfg, steps=())
    registry.register(replacement)
    assert registry.get_type("test_type") is replacement


def test_unknown_type_raises():
    with pytest.raises(UnknownWorkflowType):
        registry.get_type("no_such_type")
    with pytest.raises(KeyError):
        registry.get_type("no_such_type")


def _ctx(results):
    return RunContext(db=None, workflow=None, run=None, config=_Cfg(), state={},
                      previous_run=None, steps_so_far=results, progress=lambda m: None)


def test_status_so_far():
    stop, cont = Step("s", _ok), Step("c", _ok, on_failure="continue")
    assert _ctx([(stop, StepResult("succeeded")), (stop, StepResult("partial"))]
                ).status_so_far() == "partial"
    assert _ctx([(stop, StepResult("succeeded")), (stop, StepResult("failed", error="x"))]
                ).status_so_far() == "failed"
    assert _ctx([(cont, StepResult("failed", error="x"))]).status_so_far() == "partial"
    assert _ctx([(stop, StepResult("skipped"))]).status_so_far() == "succeeded"
    assert _ctx([]).status_so_far() == "succeeded"


def test_step_result_defaults_are_not_shared():
    a, b = StepResult("succeeded"), StepResult("succeeded")
    a.warnings.append("w")
    assert b.warnings == [] and b.result == {}
