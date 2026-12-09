"""One user message in, one reply out.

The turn runs as a LangGraph graph (`agent/graph.py`): the model chooses tools,
the code runs them with the scope from the request (never from the model's
arguments), feeds results back, and checks every number in the final answer
against those results. A change is only ever a pending action for a person to
approve.
"""
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.core.config import settings
from app.helpers import turn_cache
from app.llm import client as llm_client
from app.llm.client import DeadlineClient, LlmClient
from app.modules.agent.answers import table as _table  # noqa: F401 (used by tests)
from app.modules.agent.graph import BASE_RULES, TurnContext, run_turn  # noqa: F401
from app.modules.agent.scope import AgentScope
from app.modules.agent.tooling import ASK_USER  # noqa: F401 (used by tests)
from app.modules.agent.tooling import names_a_tool as _names_a_tool  # noqa: F401


class AgentReply(BaseModel):
    conversation_id: str = Field(description=(
        "**Always store it** and send it with the next message: an unknown or foreign id "
        "started a fresh chat, and this is the new one."))
    text: str = Field(description=(
        "Markdown, including GitHub tables: render with a Markdown renderer, sanitize HTML. When "
        "the assistant can't verify its own wording it answers with the data as tables, starting "
        "\"Here are the numbers I found:\"."))
    sources: list[dict] = Field(default=[], description=(
        "`[{tool, summary}]`: which look-ups were used. Not for users (backend detail); debug only."))
    pending_action: dict | None = Field(default=None, description=(
        "A proposed change: `{id, summary, preview}` (`preview` `{before, after}` can be null). "
        "Show a card with Approve / Reject."))
    method: list[dict] | None = Field(default=None, description=(
        "Query mode only: how the answer's numbers were worked out, `[{explain, sql}]` in order. "
        "Not shown by default: users get the answer only. For an audit or debug view."))
    needs_input: list[dict] | None = Field(default=None, description=(
        "`[{field, label, options?}]`: show the labels (options as quick-reply chips). The user's "
        "answer is simply the next chat message."))

    model_config = {"json_schema_extra": {"examples": [{
        "conversation_id": "2277525bb8a9",
        "text": "The last refresh ran on 29 Nov …\n\n| State | Deliveries |\n|---|---|\n| Bihar | 1,234 |",
        "sources": [{"tool": "aggregate", "summary": "Institutional deliveries by state"}],
        "pending_action": None, "needs_input": None}]}}


def handle_message(db: Session, scope: AgentScope, message: str,
                   client: LlmClient | None = None) -> AgentReply:
    client = DeadlineClient(client or llm_client.get_client(), settings.llm_chat_turn_seconds)
    with turn_cache.active():  # the survey's data is read once per reply, not per lookup
        state = run_turn(TurnContext(db=db, scope=scope, client=client), message)
    return AgentReply(conversation_id=state["conversation_id"], text=state["text"],
                      sources=state["sources"], pending_action=state["pending"],
                      method=[m for m in state.get("methods") or [] if "rows" not in m] or None,
                      needs_input=state["asked"])
