"""Workflow types: what a workflow of each kind is configured with and which steps it runs."""
from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal

from pydantic import BaseModel

from app.modules.workflows.context import RunContext, StepResult


@dataclass(frozen=True)
class Step:
    name: str
    fn: Callable[[RunContext], StepResult]
    # "stop": a failure ends the run (only `always` steps still run after it).
    on_failure: Literal["stop", "continue"] = "stop"
    # Runs even after an earlier step stopped the run (report, notify).
    always: bool = False


@dataclass(frozen=True)
class WorkflowType:
    name: str
    config_model: type[BaseModel]
    steps: tuple[Step, ...]


class UnknownWorkflowType(KeyError):
    pass


_TYPES: dict[str, WorkflowType] = {}


def register(wt: WorkflowType) -> None:
    """Add a type; registering the same name again replaces it."""
    _TYPES[wt.name] = wt


def get_type(name: str) -> WorkflowType:
    try:
        return _TYPES[name]
    except KeyError:
        raise UnknownWorkflowType(name) from None


def registered() -> list[str]:
    return sorted(_TYPES)
