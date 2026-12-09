"""Registered capabilities, their tools, and picking which ones a message needs."""
from pydantic import BaseModel

from app.llm.client import LlmClient, LlmUnavailable
from app.llm.jsonreply import json_reply
from app.modules.agent.capability import Capability, Tool
from app.modules.agent.scope import AgentScope

_CAPS: dict[str, Capability] = {}


def register(cap: Capability) -> None:
    """Add a capability; its tool names must not clash with another capability's."""
    taken = {t.name: c.name for c in _CAPS.values() if c.name != cap.name for t in c.tools}
    clashes = [t.name for t in cap.tools if t.name in taken]
    if clashes:
        raise ValueError(f"Tool name(s) already used by another capability: {', '.join(clashes)}")
    _CAPS[cap.name] = cap


def capabilities() -> list[Capability]:
    return list(_CAPS.values())


def get(name: str) -> Capability:
    return _CAPS[name]


def tools_for(caps: list[Capability], message: str | None = None) -> dict[str, tuple[Capability, Tool]]:
    return {tool.name: (cap, tool) for cap in caps
            for tool in (cap.tools_now(message) if cap.tools_now else cap.tools)}


def openai_tools(tools: list[Tool]) -> list[dict]:
    return [{"type": "function", "function": {"name": t.name, "description": t.description,
                                              "parameters": t.parameters}} for t in tools]


class _RouteChoice(BaseModel):
    capabilities: list[str]


def route(client: LlmClient, message: str, scope: AgentScope) -> list[Capability]:
    """The capabilities this message needs; all available ones when unsure."""
    available = [c for c in _CAPS.values() if c.available(scope)]
    if len(available) <= 1:
        return available
    listing = "\n".join(f"- {c.name}: {c.description}" for c in available)
    messages = [{"role": "system", "content":
                 "Pick which of these assistant capabilities the user's message needs.\n"
                 + listing},
                {"role": "user", "content": message}]
    try:
        choice = json_reply(client, messages, _RouteChoice, reasoning="low", purpose="route")
    except (LlmUnavailable, ValueError):
        return available
    chosen = [c for c in available if c.name in set(choice.capabilities)]
    return chosen or available
