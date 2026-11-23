"""What a step receives and returns, and how step results add up to a run status."""
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Literal

from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.models import Workflow, WorkflowRun

if TYPE_CHECKING:
    from app.modules.workflows.registry import Step


@dataclass
class StepResult:
    status: Literal["succeeded", "partial", "failed", "skipped"]
    result: dict = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    error: str | None = None


def overall_status(results: "list[tuple[Step, StepResult]]") -> str:
    """A run's status from its steps' results.

    A failed step that stops the run fails it; any other failure or partial
    step makes it partial; otherwise it succeeded (skipped steps count as fine).
    """
    if any(r.status == "failed" and s.on_failure == "stop" for s, r in results):
        return "failed"
    if any(r.status in ("failed", "partial") for _, r in results):
        return "partial"
    return "succeeded"


@dataclass
class RunContext:
    db: Session
    workflow: Workflow
    run: WorkflowRun
    config: BaseModel
    # Values steps hand to later steps; saved to run.state when the run ends.
    state: dict
    # The latest earlier run of this workflow that succeeded or was partial.
    previous_run: WorkflowRun | None
    steps_so_far: "list[tuple[Step, StepResult]]"
    progress: Callable[[str], None]

    def status_so_far(self) -> str:
        return overall_status(self.steps_so_far)
