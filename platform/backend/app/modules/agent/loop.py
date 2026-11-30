"""One user message in, one reply out: the tool-calling loop.

The model chooses tools; the code runs them with the scope from the request
(never from the model's arguments), feeds results back, and checks every
number in the final answer against those results. A change is only ever a
pending action for a person to approve.
"""
import dataclasses
import json
import re
import logging

from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.llm import client as llm_client
from app.core.config import settings
from app.llm.client import DeadlineClient, LlmClient, ToolCall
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
    "to approve. A proposal contains exactly what its tool result says: describe it only "
    "that way, and if a tool can't do what the user asked, say so instead of claiming it "
    "did. If something required is missing, call ask_user.")
MAX_TOOL_CALLS = 8
MAX_ROUNDS = MAX_TOOL_CALLS + 2  # model calls per turn, whatever the model does
CUT_OFF = "I could not finish that in one go. Please ask a narrower question."
MAX_RESULT_CHARS = 6000
TABLE_INTRO = "Here is what the data shows:"
NOT_VERIFIED = ("I couldn't check every number in my answer against the data, so I won't show it. "
                "Please ask about a specific figure, place or period.")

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


def _cell(value) -> str:
    if isinstance(value, dict) and "value" in value:
        value = value["value"]
    if isinstance(value, (dict, list)):
        value = json.dumps(value, default=str, ensure_ascii=False)[:80]
    return "" if value is None else str(value).replace("|", "/").replace("\n", " ")


def _flat(row: dict) -> dict:
    """One level of nesting opened up: aggregate groups carry {"kpis": {id: {"value": v}}}."""
    out = {}
    for key, value in row.items():
        if isinstance(value, dict) and value and all(isinstance(v, dict) for v in value.values()):
            out.update({k: v for k, v in value.items()})
        else:
            out[key] = value
    return out


def _markdown(rows: list[dict], limit: int = 20) -> list[str]:
    rows = [_flat(r) for r in rows[:limit]]
    headers = list(dict.fromkeys(k for r in rows for k in r))
    return (["| " + " | ".join(headers) + " |", "|" + "---|" * len(headers)]
            + ["| " + " | ".join(_cell(r.get(h)) for h in headers) + " |" for r in rows])


def _tables(results: list[dict]) -> str:
    """Every read-tool result of the turn as Markdown tables, or a plain message
    when there is none: every number shown is a fact."""
    # Newest first: the last lookup is usually the answer; column lists come last.
    ordered = sorted(reversed([r for r in results if r]), key=lambda r: "columns" in r and "by_source" in r)
    shown = [_table(r).removeprefix(TABLE_INTRO).strip() for r in ordered]
    if not shown:
        return NOT_VERIFIED
    return f"{TABLE_INTRO}\n\n" + "\n\n".join(shown)


def _table(result: dict | None) -> str:
    """One read-tool result as Markdown tables: every number in it is a fact."""
    if not result:
        return f"{TABLE_INTRO}\n\n(no data)"
    parts = []
    scalars = {k: v for k, v in result.items() if not isinstance(v, (dict, list))}
    if scalars:
        parts.append("\n".join(["| field | value |", "|---|---|"]
                               + [f"| {k} | {_cell(v)} |" for k, v in scalars.items()]))
    for key, value in result.items():
        if isinstance(value, dict) and value and all(isinstance(v, dict) for v in value.values()):
            parts.append("\n".join(_markdown([{"name": k, **v} for k, v in value.items()])))
        elif isinstance(value, list) and value and all(isinstance(v, dict) for v in value):
            parts.append("\n".join(_markdown(value)))
    return f"{TABLE_INTRO}\n\n" + "\n\n".join(parts or ["(no data)"])


def _facts(results: list, past: list[dict], user_text: str, scope: AgentScope | None = None) -> list:
    """What numbers may come from: tool results (this turn's and earlier ones), the
    user's own words and the request's scope (the survey number). Never assistant
    text or the running summary — those were written by the model and would let an
    unchecked number vouch for itself."""
    earlier = [m.get("content") for m in past if m.get("role") == "tool"]
    return [results, earlier, user_text, {"survey_id": scope.survey_id if scope else None}]


NUDGE = ("You wrote about calling a tool instead of calling it. Call the tool now, "
         "or answer the user directly.")


def _names_a_tool(text: str, names) -> bool:
    """True when a reply talks about calling a tool rather than answering ("We need to
    call list_columns.") — gpt-oss sometimes sends its plan as the answer."""
    # Only snake_case names: "aggregate" is also an ordinary word in a real answer.
    return any(re.search(rf"\b{re.escape(n)}\b", text or "") for n in names if "_" in n)


def _call_dicts(calls: list[ToolCall]) -> list[dict]:
    return [{"id": c.id, "type": "function",
             "function": {"name": c.name, "arguments": c.raw_arguments}} for c in calls]


def handle_message(db: Session, scope: AgentScope, message: str,
                   client: LlmClient | None = None) -> AgentReply:
    client = DeadlineClient(client or llm_client.get_client(), settings.llm_chat_turn_seconds)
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
    reads: list[dict] = []
    nudged = False
    used = 0
    reply = None
    rounds = 0
    while True:
        rounds += 1
        if rounds > MAX_ROUNDS:
            reply = None
            break
        reply = client.chat(messages, tools=openai_tools if used < MAX_TOOL_CALLS else None,
                            reasoning="low", purpose="chat")
        if not reply.tool_calls:
            if not nudged and _names_a_tool(reply.content, tools):
                nudged = True
                messages += [{"role": "assistant", "content": reply.content},
                             {"role": "user", "content": NUDGE}]
                continue
            break
        messages.append({"role": "assistant", "content": reply.content,
                         "tool_calls": _call_dicts(reply.tool_calls)})
        conversations.append(db, convo, "assistant", reply.content,
                             tool_calls=_call_dicts(reply.tool_calls))
        asked = None
        for call in reply.tool_calls:
            if call.name == "ask_user":
                asked = (call.arguments or {}).get("fields") or []
                if isinstance(asked, dict):  # one field sent as an object, not a list
                    asked = [asked]
                asked = [f for f in asked if isinstance(f, dict)] if isinstance(asked, list) else []
                result = {"asked": True}
            elif used >= MAX_TOOL_CALLS:
                result = {"error": "Tool call limit reached; answer with what you have."}
            else:
                used += 1
                # gpt-oss sometimes leaks a channel marker into the name ("aggregate<|channel|>…").
                name = call.name.split("<|")[0].strip()
                entry = tools.get(name)
                result = _run_tool(db, scope, entry[1] if entry else None, call)
                if entry and not result.get("error"):  # a result may carry "error": null
                    if entry[1].kind == "propose" and result.get("pending_action"):
                        pending = result["pending_action"]
                    elif entry[1].kind == "read":
                        reads.append(result)
                        sources.append({"tool": name,
                                        "summary": str(result.get("summary") or name)[:200]})
                results.append(result)
            content = _dump(result)
            messages.append({"role": "tool", "tool_call_id": call.id, "content": content})
            conversations.append(db, convo, "tool", content, tool_name=call.name,
                                 tool_call_id=call.id)
        if asked is not None:
            text = reply.content.strip()
            if not text or unsupported_numbers(text, _facts(results, past, clean, scope)):
                text = "I need a bit more information."
            conversations.append(db, convo, "assistant", text)
            return AgentReply(conversation_id=convo.id, text=text, sources=sources,
                              pending_action=pending, needs_input=asked)

    text = reply.content.strip() if reply is not None else ""
    if reply is None:  # the model kept asking for tools: show what the tools returned
        text = _tables(reads) if reads else CUT_OFF
    elif not text or _names_a_tool(text, tools):  # no real answer: show what the tools returned
        text = _tables(reads) if reads else CUT_OFF
    facts = _facts(results, past, clean, scope)
    bad = unsupported_numbers(text, facts)
    if bad:
        retry = messages + [{"role": "assistant", "content": text},
                            {"role": "user", "content":
                             f"These numbers are not in the tool results: {', '.join(bad)}. "
                             "Rewrite your answer for the user using only numbers that appear in "
                             "the tool results (leave out any you calculated yourself). Reply with "
                             "the rewritten answer only; do not mention this instruction or apologise."}]
        second = client.chat(retry, tools=None, reasoning="low", purpose="chat")
        text = second.content.strip()
        if not text or unsupported_numbers(text, facts):
            log.warning("agent reply replaced by a table: unsupported numbers %s", bad)
            text = _tables(reads)
    conversations.append(db, convo, "assistant", text)
    conversations.maybe_summarise(db, convo, client)
    return AgentReply(conversation_id=convo.id, text=text, sources=sources,
                      pending_action=pending)
