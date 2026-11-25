"""One user message in, one reply out: the tool-calling loop.

The model chooses tools; the code runs them with the scope from the request
(never from the model's arguments), feeds results back, and checks every
number in the final answer against those results. A change is only ever a
pending action for a person to approve.
"""
import dataclasses
import json
import logging

from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.llm import client as llm_client
from app.llm.client import LlmClient, ToolCall
from app.llm.guard import unsupported_numbers
from app.llm.redact import redact
from app.modules.agent import conversations, registry
from app.modules.agent.capability import Tool, ToolError
from app.modules.agent.scope import AgentScope

log = logging.getLogger(__name__)

BASE_RULES = (
    "You are the Nimbli assistant for one partner and one survey. Use tools for every fact "
    "and number; never state a number that is not in a tool result. If the user asks about "
    "another survey or partner, say you can only help with the current one. Changes (adding "
    "or removing a source, schedule, running a refresh) are only ever proposed for the user "
    "to approve. If something required is missing, call ask_user.")
MAX_TOOL_CALLS = 8
MAX_RESULT_CHARS = 6000
TABLE_INTRO = "Here is what the data shows:"

ASK_USER = {"type": "function", "function": {
    "name": "ask_user",
    "description": "Ask the user for something you need before you can continue.",
    "parameters": {"type": "object", "required": ["fields"], "properties": {"fields": {
        "type": "array", "items": {"type": "object", "required": ["field", "label"],
                                   "properties": {"field": {"type": "string"},
                                                  "label": {"type": "string"},
                                                  "options": {"type": "array",
                                                              "items": {"type": "string"}}}}}}}}}


class AgentReply(BaseModel):
    conversation_id: str
    text: str
    sources: list[dict] = []
    pending_action: dict | None = None
    needs_input: list[dict] | None = None


def _dump(result) -> str:
    text = json.dumps(result, default=str, ensure_ascii=False)
    if len(text) <= MAX_RESULT_CHARS:
        return text
    return json.dumps({"truncated": True, "partial": text[:MAX_RESULT_CHARS - 60]},
                      ensure_ascii=False)[:MAX_RESULT_CHARS]


def _run_tool(db: Session, scope: AgentScope, tool: Tool | None, call: ToolCall) -> dict:
    if tool is None:
        return {"error": f"Unknown tool '{call.name}'"}
    if call.arguments is None:
        return {"error": f"The arguments were not valid JSON: {call.raw_arguments[:200]}"}
    missing = [k for k in tool.parameters.get("required", []) if k not in call.arguments]
    if missing:
        return {"error": f"Missing required argument(s): {', '.join(missing)}"}
    # Scope is the request's; strip any attempt to pass it as an argument.
    args = {k: v for k, v in call.arguments.items()
            if k not in ("partner_id", "user_id", "survey_id", "conversation_id")}
    try:
        return tool.handler(db, scope, args)
    except ToolError as exc:
        db.rollback()
        return {"error": str(exc)}
    except Exception:  # noqa: BLE001
        db.rollback()
        log.exception("agent tool %s failed", call.name)
        return {"error": "The tool failed."}


def _table(result: dict | None) -> str:
    if not result:
        return f"{TABLE_INTRO}\n\n(no data)"
    rows = result.get("rows") if isinstance(result.get("rows"), list) else None
    if rows and all(isinstance(r, dict) for r in rows):
        headers = list(dict.fromkeys(k for r in rows[:20] for k in r))
        lines = ["| " + " | ".join(headers) + " |", "|" + "---|" * len(headers)]
        lines += ["| " + " | ".join(str(r.get(h, "")) for h in headers) + " |" for r in rows[:20]]
    else:
        flat = {k: v for k, v in result.items() if not isinstance(v, (dict, list))}
        lines = ["| field | value |", "|---|---|"] + [f"| {k} | {v} |" for k, v in flat.items()]
    return f"{TABLE_INTRO}\n\n" + "\n".join(lines)


def _call_dicts(calls: list[ToolCall]) -> list[dict]:
    return [{"id": c.id, "type": "function",
             "function": {"name": c.name, "arguments": c.raw_arguments}} for c in calls]


def handle_message(db: Session, scope: AgentScope, message: str,
                   client: LlmClient | None = None) -> AgentReply:
    client = client or llm_client.get_client()
    convo = conversations.get_or_create(db, scope)
    scope = dataclasses.replace(scope, conversation_id=convo.id)
    clean = redact(message)
    past = conversations.history(db, convo)
    conversations.append(db, convo, "user", clean)

    caps = registry.route(client, clean, scope)
    tools = registry.tools_for(caps)
    openai_tools = registry.openai_tools([t for _, t in tools.values()]) + [ASK_USER]
    contexts = [c.context(db, scope) for c in caps if c.context]
    system = "\n\n".join([BASE_RULES] + [c for c in contexts if c])
    messages = [{"role": "system", "content": system}] + past + [{"role": "user", "content": clean}]

    results: list = []
    sources: list[dict] = []
    pending = None
    last_read = None
    used = 0
    reply = None
    while True:
        reply = client.chat(messages, tools=openai_tools if used < MAX_TOOL_CALLS else None,
                            reasoning="low", purpose="chat")
        if not reply.tool_calls:
            break
        messages.append({"role": "assistant", "content": reply.content,
                         "tool_calls": _call_dicts(reply.tool_calls)})
        conversations.append(db, convo, "assistant", reply.content,
                             tool_calls=_call_dicts(reply.tool_calls))
        asked = None
        for call in reply.tool_calls:
            if call.name == "ask_user":
                asked = (call.arguments or {}).get("fields") or []
                result = {"asked": True}
            elif used >= MAX_TOOL_CALLS:
                result = {"error": "Tool call limit reached; answer with what you have."}
            else:
                used += 1
                entry = tools.get(call.name)
                result = _run_tool(db, scope, entry[1] if entry else None, call)
                if entry and "error" not in result:
                    if entry[1].kind == "propose" and result.get("pending_action"):
                        pending = result["pending_action"]
                    elif entry[1].kind == "read":
                        last_read = result
                        sources.append({"tool": call.name,
                                        "summary": str(result.get("summary") or call.name)[:200]})
                results.append(result)
            content = _dump(result)
            messages.append({"role": "tool", "tool_call_id": call.id, "content": content})
            conversations.append(db, convo, "tool", content, tool_name=call.name,
                                 tool_call_id=call.id)
        if asked is not None:
            text = reply.content.strip() or "I need a bit more information."
            conversations.append(db, convo, "assistant", text)
            return AgentReply(conversation_id=convo.id, text=text, sources=sources,
                              pending_action=pending, needs_input=asked)

    text = reply.content.strip()
    facts = [results, [m.get("content") for m in past], clean]
    bad = unsupported_numbers(text, facts)
    if bad:
        retry = messages + [{"role": "assistant", "content": text},
                            {"role": "user", "content":
                             f"These numbers are not in the tool results: {', '.join(bad)}. "
                             "Use only numbers from tool results."}]
        second = client.chat(retry, tools=None, reasoning="low", purpose="chat")
        text = second.content.strip()
        if unsupported_numbers(text, facts):
            log.warning("agent reply replaced by a table: unsupported numbers %s", bad)
            text = _table(last_read)
    conversations.append(db, convo, "assistant", text)
    conversations.maybe_summarise(db, convo, client)
    return AgentReply(conversation_id=convo.id, text=text, sources=sources,
                      pending_action=pending)
