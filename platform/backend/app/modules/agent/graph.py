"""One chat turn as a LangGraph graph.

    start_turn ──► tool_agent ──► END
                      │
     call_model ──┬── tool calls ──► run_tools ──┬── ask_user ──► END
         ▲        │                              └──► call_model
         │        ├── "I'll call X" (once) ──► nudge ──► call_model
         │        └── answer / cut off ──► check_answer ──► finish ──► END

`start_turn` loads the conversation and picks the capabilities; `tool_agent` is
the ETL flow (the model picks tools, the code runs them, the number guard checks
the answer). A later flow with its own steps (survey creation, monitoring) is
added as another sub-graph node after `start_turn`.

The state holds plain data only. The DB session, the scope and the model client
travel in the runtime context, so a checkpointer can be added later (the
`checkpointer=None` slot in `build_graph`) without the state holding live objects.
"""
import dataclasses
import logging
from dataclasses import dataclass
from typing import TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.runtime import Runtime
from sqlalchemy.orm import Session

from app.llm.client import DeadlineClient, ToolCall
from app.llm.guard import unsupported_numbers
from app.llm.redact import redact
from app.models import AgentConversation
from app.modules.agent import answers, conversations, registry, tooling
from app.modules.agent.capability import Capability, Tool
from app.modules.agent.scope import AgentScope

BASE_RULES = (
    "Your name is Nima; you are the Nimbli portal's assistant for one partner and one "
    "survey. If asked your name, say Nima. Use tools for every fact "
    "and number; never state a number that is not in a tool result. If the user asks about "
    "another survey or partner, say you can only help with the current one. Changes (adding "
    "or removing a source, schedule, running a refresh) are only ever proposed for the user "
    "to approve. A proposal contains exactly what its tool result says: describe it only "
    "that way, and if a tool can't do what the user asked, say so instead of claiming it "
    "did. If something required is missing, call ask_user.")
REWRITE = ("These numbers are not in the tool results: {bad}. Rewrite your answer for the user "
           "using only numbers that appear in the tool results (leave out any you calculated "
           "yourself). Reply with the rewritten answer only; do not mention this instruction "
           "or apologise.")
NEED_MORE = "I need a bit more information."
RECURSION_LIMIT = 60  # graph steps per turn; a turn needs at most ~25

log = logging.getLogger(__name__)


@dataclass
class TurnContext:
    """Live objects for one turn. Never put these in the state."""
    db: Session
    scope: AgentScope
    client: DeadlineClient


class TurnState(TypedDict, total=False):
    message: str                 # the user's message as typed
    conversation_id: str
    capabilities: list[str]      # routed capability names
    user_text: str               # the message with personal details removed
    past: list[dict]             # history window sent to the model
    messages: list[dict]         # this turn's model conversation
    results: list[dict]          # every tool result (facts for the number guard)
    reads: list[dict]            # read-tool results (the fallback tables)
    sources: list[dict]
    pending: dict | None         # a proposed change waiting for approval
    asked: list[dict] | None     # fields the model asked the user for
    used: int                    # tool calls run
    rounds: int                  # model calls made
    nudged: bool
    cut_off: bool
    reply: dict | None           # last model reply: {"content", "calls": [ToolCall as dict]}
    text: str                    # the answer shown to the user


# ---------- helpers ----------

def _scope(state: TurnState, ctx: TurnContext) -> AgentScope:
    return dataclasses.replace(ctx.scope, conversation_id=state["conversation_id"])


def _convo(state: TurnState, ctx: TurnContext) -> AgentConversation:
    return ctx.db.get(AgentConversation, state["conversation_id"])


def _tools(state: TurnState) -> dict[str, tuple[Capability, Tool]]:
    return registry.tools_for([registry.get(name) for name in state["capabilities"]])


def _facts(state: TurnState, ctx: TurnContext) -> list:
    return answers.facts(state["results"], state["past"], state["user_text"], ctx.scope)


# ---------- parent graph ----------

def start_turn(state: TurnState, runtime: Runtime[TurnContext]) -> TurnState:
    ctx = runtime.context
    convo = conversations.get_or_create(ctx.db, ctx.scope)
    scope = dataclasses.replace(ctx.scope, conversation_id=convo.id)
    clean = redact(state["message"])
    past = conversations.history(ctx.db, convo)
    conversations.append(ctx.db, convo, "user", clean)
    caps = registry.route(ctx.client, clean, scope)
    contexts = [c.context(ctx.db, scope) for c in caps if c.context]
    system = "\n\n".join([BASE_RULES] + [c for c in contexts if c])
    return {"conversation_id": convo.id, "capabilities": [c.name for c in caps],
            "user_text": clean, "past": past,
            "messages": [{"role": "system", "content": system}, *past,
                         {"role": "user", "content": clean}],
            "results": [], "reads": [], "sources": [], "pending": None, "asked": None,
            "used": 0, "rounds": 0, "nudged": False, "cut_off": False, "reply": None,
            "text": ""}


# ---------- tool_agent sub-graph (the ETL flow) ----------

def call_model(state: TurnState, runtime: Runtime[TurnContext]) -> TurnState:
    rounds = state["rounds"] + 1
    if rounds > tooling.MAX_ROUNDS:
        return {"rounds": rounds, "reply": None, "cut_off": True}
    tools = _tools(state)
    offered = registry.openai_tools([t for _, t in tools.values()]) + [tooling.ASK_USER]
    reply = runtime.context.client.chat(
        state["messages"], tools=offered if state["used"] < tooling.MAX_TOOL_CALLS else None,
        reasoning="low", purpose="chat")
    return {"rounds": rounds,
            "reply": {"content": reply.content,
                      "calls": [dataclasses.asdict(c) for c in reply.tool_calls]}}


def after_model(state: TurnState) -> str:
    reply = state["reply"]
    if state["cut_off"]:
        return "check_answer"
    if reply["calls"]:
        return "run_tools"
    if not state["nudged"] and tooling.names_a_tool(reply["content"], _tools(state)):
        return "nudge"
    return "check_answer"


def nudge(state: TurnState) -> TurnState:
    return {"nudged": True,
            "messages": [*state["messages"],
                         {"role": "assistant", "content": state["reply"]["content"]},
                         {"role": "user", "content": tooling.NUDGE}]}


def run_tools(state: TurnState, runtime: Runtime[TurnContext]) -> TurnState:
    ctx = runtime.context
    convo, scope, tools = _convo(state, ctx), _scope(state, ctx), _tools(state)
    reply = state["reply"]
    calls = [ToolCall(**c) for c in reply["calls"]]
    call_dicts = tooling.call_dicts(calls)
    messages = [*state["messages"], {"role": "assistant", "content": reply["content"],
                                     "tool_calls": call_dicts}]
    conversations.append(ctx.db, convo, "assistant", reply["content"], tool_calls=call_dicts)
    results, reads, sources = list(state["results"]), list(state["reads"]), list(state["sources"])
    pending, used, asked = state["pending"], state["used"], None
    for call in calls:
        if call.name == "ask_user":
            asked = tooling.asked_fields(call.arguments)
            result = {"asked": True}
        elif used >= tooling.MAX_TOOL_CALLS:
            result = {"error": "Tool call limit reached; answer with what you have."}
        else:
            used += 1
            name = tooling.clean_tool_name(call.name)
            entry = tools.get(name)
            result = tooling.run_tool(ctx.db, scope, entry[1] if entry else None, call)
            if entry and not result.get("error"):  # a result may carry "error": null
                if entry[1].kind == "propose" and result.get("pending_action"):
                    pending = result["pending_action"]
                elif entry[1].kind == "read":
                    reads.append(result)
                    sources.append({"tool": name,
                                    "summary": str(result.get("summary") or name)[:200]})
            results.append(result)
        content = tooling.dump_result(result)
        messages.append({"role": "tool", "tool_call_id": call.id, "content": content})
        conversations.append(ctx.db, convo, "tool", content, tool_name=call.name,
                             tool_call_id=call.id)
    return {"messages": messages, "results": results, "reads": reads, "sources": sources,
            "pending": pending, "used": used, "asked": asked}


def after_tools(state: TurnState) -> str:
    return "ask_user" if state["asked"] is not None else "call_model"


def ask_user(state: TurnState, runtime: Runtime[TurnContext]) -> TurnState:
    ctx = runtime.context
    text = state["reply"]["content"].strip()
    if not text or unsupported_numbers(text, _facts(state, ctx)):
        text = NEED_MORE
    conversations.append(ctx.db, _convo(state, ctx), "assistant", text)
    return {"text": text}


def check_answer(state: TurnState, runtime: Runtime[TurnContext]) -> TurnState:
    """The number guard: rewrite once, then fall back to the data as tables."""
    ctx = runtime.context
    reply, reads = state["reply"], state["reads"]
    text = reply["content"].strip() if reply is not None else ""
    if reply is None or not text or tooling.names_a_tool(text, _tools(state)):
        text = answers.tables(reads) if reads else answers.CUT_OFF  # no real answer
    facts = _facts(state, ctx)
    bad = unsupported_numbers(text, facts)
    if bad:
        retry = [*state["messages"], {"role": "assistant", "content": text},
                 {"role": "user", "content": REWRITE.format(bad=", ".join(bad))}]
        text = ctx.client.chat(retry, tools=None, reasoning="low", purpose="chat").content.strip()
        if not text or unsupported_numbers(text, facts):
            log.warning("agent reply replaced by a table: unsupported numbers %s", bad)
            text = answers.tables(reads)
    return {"text": text}


def finish(state: TurnState, runtime: Runtime[TurnContext]) -> TurnState:
    ctx = runtime.context
    convo = _convo(state, ctx)
    conversations.append(ctx.db, convo, "assistant", state["text"])
    conversations.maybe_summarise(ctx.db, convo, ctx.client)
    return {}


def _tool_agent():
    g = StateGraph(TurnState, context_schema=TurnContext)
    for node in (call_model, nudge, run_tools, ask_user, check_answer, finish):
        g.add_node(node.__name__, node)
    g.add_edge(START, "call_model")
    g.add_conditional_edges("call_model", after_model, ["run_tools", "nudge", "check_answer"])
    g.add_edge("nudge", "call_model")
    g.add_conditional_edges("run_tools", after_tools, ["ask_user", "call_model"])
    g.add_edge("check_answer", "finish")
    g.add_edge("ask_user", END)
    g.add_edge("finish", END)
    return g.compile()


_graph = None


def build_graph():
    """The compiled turn graph (built once, shared by all requests)."""
    global _graph
    if _graph is None:
        g = StateGraph(TurnState, context_schema=TurnContext)
        g.add_node("start_turn", start_turn)
        g.add_node("tool_agent", _tool_agent())
        g.add_edge(START, "start_turn")
        g.add_edge("start_turn", "tool_agent")
        g.add_edge("tool_agent", END)
        # Slot for a checkpointer (saved state per conversation): add it when a flow
        # needs to pause and resume across messages (survey creation).
        _graph = g.compile(checkpointer=None)
    return _graph


def run_turn(ctx: TurnContext, message: str) -> TurnState:
    return build_graph().invoke({"message": message}, context=ctx,
                                config={"recursion_limit": RECURSION_LIMIT})
