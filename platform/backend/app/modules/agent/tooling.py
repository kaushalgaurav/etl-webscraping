"""Running the model's tool calls: limits, the ask_user tool, and tool-call helpers.

The scope always comes from the request; any scope key the model puts in its
arguments is dropped before the tool runs.
"""
import json
import logging
import re

from sqlalchemy.orm import Session

from app.llm.client import ToolCall
from app.modules.agent.capability import Tool, ToolError
from app.modules.agent.scope import AgentScope

log = logging.getLogger(__name__)

MAX_TOOL_CALLS = 10  # 8 until 2026-12-08: refused queries (each with its fix) and the answer check use steps
LIMIT_REACHED = ("Tool call limit reached. Answer with what you have; if it doesn't answer the question, say "
                 "you couldn't finish working it out this time and what you did find. Never say the data "
                 "lacks something because of this.")
MAX_ROUNDS = MAX_TOOL_CALLS + 2  # model calls per turn, whatever the model does
MAX_RESULT_CHARS = 6000
SCOPE_KEYS = ("partner_id", "user_id", "survey_id", "conversation_id")

NUDGE = ("You wrote about calling a tool instead of calling it. Call the tool now, "
         "or answer the user directly.")

ASK_USER = {"type": "function", "function": {
    "name": "ask_user",
    "description": "Ask the user for something you need before you can continue, such as a "
                   "missing choice for a change. Not for a period, level or indicator the tools "
                   "can choose themselves (aggregate uses the latest period by default): for a "
                   "broad question, look at the data and answer.",
    "parameters": {"type": "object", "required": ["fields"], "properties": {"fields": {
        "type": "array", "items": {"type": "object", "required": ["field", "label"],
                                   "properties": {"field": {"type": "string"},
                                                  "label": {"type": "string"},
                                                  "options": {"type": "array",
                                                              "items": {"type": "string"}}}}}}}}}


def dump_result(result) -> str:
    """A tool result as the text sent back to the model, cut to MAX_RESULT_CHARS."""
    text = json.dumps(result, default=str, ensure_ascii=False)
    if len(text) <= MAX_RESULT_CHARS:
        return text
    return json.dumps({"truncated": True, "partial": text[:MAX_RESULT_CHARS - 60]},
                      ensure_ascii=False)[:MAX_RESULT_CHARS]


def run_tool(db: Session, scope: AgentScope, tool: Tool | None, call: ToolCall) -> dict:
    """Run one tool call; any problem comes back as {"error": ...} for the model to see."""
    if tool is None:
        return {"error": f"Unknown tool '{call.name}'"}
    if call.arguments is None:
        return {"error": f"The arguments were not valid JSON: {call.raw_arguments[:200]}"}
    missing = [k for k in tool.parameters.get("required", []) if k not in call.arguments]
    if missing:
        return {"error": f"Missing required argument(s): {', '.join(missing)}"}
    args = {k: v for k, v in call.arguments.items() if k not in SCOPE_KEYS}
    try:
        return tool.handler(db, scope, args)
    except ToolError as exc:
        db.rollback()
        return {"error": str(exc)}
    except Exception:  # noqa: BLE001
        db.rollback()
        log.exception("agent tool %s failed", call.name)
        return {"error": "The tool failed."}


def clean_tool_name(name: str) -> str:
    """gpt-oss sometimes leaks a channel marker into the name ("aggregate<|channel|>…")."""
    return name.split("<|")[0].strip()


def asked_fields(arguments: dict | None) -> list[dict]:
    """The fields of an ask_user call; one field sent as an object is accepted too."""
    asked = (arguments or {}).get("fields") or []
    if isinstance(asked, dict):
        asked = [asked]
    return [f for f in asked if isinstance(f, dict)] if isinstance(asked, list) else []


def names_a_tool(text: str, names) -> bool:
    """True when a reply talks about calling a tool rather than answering ("We need to
    call list_columns.") — gpt-oss sometimes sends its plan as the answer."""
    # Only snake_case names: "aggregate" is also an ordinary word in a real answer.
    return any(re.search(rf"\b{re.escape(n)}\b", text or "") for n in names if "_" in n)


def call_dicts(calls: list[ToolCall]) -> list[dict]:
    """Tool calls in the Chat Completions message format."""
    return [{"id": c.id, "type": "function",
             "function": {"name": c.name, "arguments": c.raw_arguments}} for c in calls]

