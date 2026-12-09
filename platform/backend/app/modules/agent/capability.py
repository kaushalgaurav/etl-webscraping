"""What a capability brings: tools the model may call, and handlers for approved actions.

A `read` tool answers from stored data. A `propose` tool only creates a
pending action; the change happens in the action handler, after a person
approves it. Tool handlers get the scope from the request, so the model can
never point a tool at another survey or partner.
"""
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Literal

from sqlalchemy.orm import Session

from app.models import AgentAction
from app.modules.agent.scope import AgentScope


class ToolError(Exception):
    """A message the model should see ("No run with that id for this survey")."""


@dataclass(frozen=True)
class Tool:
    name: str
    description: str
    parameters: dict  # JSON Schema object
    handler: Callable[[Session, AgentScope, dict], dict]
    kind: Literal["read", "propose"] = "read"


def _always(scope: AgentScope) -> bool:
    return True


@dataclass(frozen=True)
class Capability:
    name: str
    description: str  # one line, used for routing
    tools: tuple[Tool, ...]
    action_handlers: dict[str, Callable[[Session, AgentScope, AgentAction], dict]] = \
        field(default_factory=dict)
    context: Callable[[Session, AgentScope], str] | None = None
    available: Callable[[AgentScope], bool] = _always
    # The tools offered right now, when a setting chooses among `tools` (all of them,
    # used to check names don't clash); None = all of `tools`.
    tools_now: Callable[[str | None], tuple[Tool, ...]] | None = None  # given the user's message
