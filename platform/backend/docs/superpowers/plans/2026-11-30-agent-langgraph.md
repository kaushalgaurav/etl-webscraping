# Assistant on LangGraph + OpenAI SDK Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Run the assistant's chat turn as a LangGraph graph and call Bedrock through the OpenAI SDK, with no change in behaviour.

**Architecture:** `app/llm/client.py` keeps its `chat()` interface but sends through `openai.OpenAI`. The turn becomes a parent graph (`start_turn` → `tool_agent`) whose `tool_agent` sub-graph holds today's loop as named steps. State is plain data; the DB session, client and tools travel in LangGraph's runtime context, so a checkpointer can be added later.

**Tech Stack:** Python 3.10, FastAPI, SQLAlchemy, `openai` 3.x, `langgraph` 1.2.x, pytest (+ pytest-httpserver).

**Spec:** `docs/superpowers/specs/2026-11-30-agent-langgraph-design.md`

## Global Constraints
- Never send `response_format` to Bedrock.
- No checkpointer, no new tables, no migrations, no LangChain chat models.
- `handle_message(db, scope, message, client=None) -> AgentReply` keeps its signature; `BASE_RULES`, `AgentReply`, `ASK_USER`, `_table`, `_names_a_tool` stay importable from `app.modules.agent.loop`.
- All 30 tests in `tests/agent/test_loop.py` and `tests/agent/test_api.py` pass unchanged.
- Pin versions in `requirements.txt`: `openai==3.57.0` (already in venv), `langgraph==1.2.24`.
- Commit only when the user asks (user rule); no commit steps below.
- Run tests with `venv/bin/python -m pytest` from `platform/backend/`.

## Review Focus
- The model being unreachable inside a graph step must still surface as `LlmUnavailable` (→ HTTP 503), not a LangGraph wrapper error — covered by `test_chat_model_unavailable_503`, `test_slow_model_hits_the_turn_deadline`.
- A model that keeps calling tools must stop at 10 model calls without hitting LangGraph's recursion limit — covered by `test_model_that_never_stops_calling_tools_is_cut_off`; Task 3 adds `test_turn_with_nudge_and_max_tools_fits_the_recursion_limit`.
- The SDK must reply with `content: null` / no `tool_calls` without crashing — covered by `test_tool_calls_parsed_and_bad_json_arguments_kept_raw`.
- The compiled graph is shared by concurrent requests: scope must come from each call's context, never from module state — covered by `test_model_cannot_change_scope`; Task 3 adds `test_graph_state_holds_no_session_or_client`.
- SDK retry must not double our retry (two requests max on 503) — covered by `test_retry_once_on_503_then_unavailable`.

---

### Task 1: Client on the OpenAI SDK

**Files:**
- Modify: `app/llm/client.py` (`LlmClient.__init__`, `_post` → `_create`, `chat`)
- Modify: `requirements.txt` (add `openai==3.57.0`)
- Test: `tests/llm/test_client.py`

**Interfaces:**
- Produces: unchanged `LlmClient.chat(messages, *, tools=None, reasoning="low", purpose, max_tokens=4000, timeout=None) -> LlmReply`; `retry_wait` and `RETRY_STATUSES` kept.

- [ ] **Step 1: Add the failing test** `test_requests_go_through_the_openai_sdk` in `tests/llm/test_client.py`: respond OK, call `chat`, assert `request.headers["User-Agent"].startswith("OpenAI/Python")` and `"response_format" not in json.loads(request.data)`.
- [ ] **Step 2: Run** `venv/bin/python -m pytest tests/llm/test_client.py -q` — expect that test to FAIL (User-Agent is python-requests).
- [ ] **Step 3: Implement.** In `__init__` build `self.sdk = openai.OpenAI(base_url=self.base_url, api_key=self.api_key or "missing", max_retries=0, timeout=timeout)`. Replace `_post` with `_create(body, timeout)` calling `self.sdk.chat.completions.create(**body, timeout=timeout)`. Keep our two-attempt loop and budget; retryable = `openai.APIConnectionError` (incl. timeout) or `openai.APIStatusError` with `status_code in RETRY_STATUSES`. Any other `openai.APIError` or a reply with no choices → `LlmUnavailable` with the reason (`HTTP <status>: <text[:200]>` for status errors). Build `LlmReply` from `completion.choices[0].message` (`content or ""`, `tool_calls` via `[c.model_dump() for c in msg.tool_calls or []]` into `_parse_tool_calls`) and `completion.usage`. Drop the `requests` import and `self.session`.
- [ ] **Step 4: Run** `venv/bin/python -m pytest tests/llm -q` — all PASS (the 11 existing + new).

### Task 2: Move loop helpers into focused modules

**Files:**
- Create: `app/modules/agent/tooling.py` — `MAX_TOOL_CALLS`, `MAX_ROUNDS`, `MAX_RESULT_CHARS`, `ASK_USER`, `NUDGE`, `dump_result`, `run_tool`, `names_a_tool`, `call_dicts`, `asked_fields(arguments) -> list[dict]` (the ask_user field normalisation now inline in the loop).
- Create: `app/modules/agent/answers.py` — `TABLE_INTRO`, `NOT_VERIFIED`, `CUT_OFF`, `table`, `tables`, `facts` (+ private `_cell`, `_flat`, `_markdown`).
- Modify: `app/modules/agent/loop.py` — import from the two modules; re-export `ASK_USER`, `_table = answers.table`, `_names_a_tool = tooling.names_a_tool` for existing imports.

**Interfaces:**
- Produces: `run_tool(db, scope, tool: Tool | None, call: ToolCall) -> dict`; `facts(results, past, user_text, scope) -> list`; `tables(reads: list[dict]) -> str`; `asked_fields(arguments: dict | None) -> list[dict]`.

- [ ] **Step 1: Move the code** (pure move + rename; no logic change).
- [ ] **Step 2: Run** `venv/bin/python -m pytest tests/agent -q` — all PASS.

### Task 3: The turn as a LangGraph graph

**Files:**
- Create: `app/modules/agent/graph.py`
- Modify: `app/modules/agent/loop.py` (`handle_message` builds context + initial state, invokes the graph, returns `AgentReply`)
- Modify: `requirements.txt` (add `langgraph==1.2.24`), `CLAUDE.md` (Agent section: one line on the graph and where a new flow plugs in)
- Test: `tests/agent/test_graph.py`

**Interfaces:**
- Consumes: Task 2 helpers; `conversations`, `registry`, `guard.unsupported_numbers`.
- Produces:
  - `TurnContext` dataclass (runtime only): `db: Session`, `scope: AgentScope`, `client: DeadlineClient`.
  - `TurnState` TypedDict (plain data only): `message` (raw input), `conversation_id`, `capabilities: list[str]` (routed names; tools are resolved from the registry by name in each node), `user_text` (redacted), `past`, `messages`, `results`, `reads`, `sources`, `pending`, `asked`, `used`, `rounds`, `nudged`, `reply` (`{"content": str, "tool_calls": list[dict]} | None`), `text`.
  - Nodes that run tools use `dataclasses.replace(ctx.scope, conversation_id=state["conversation_id"])` as the scope.
  - `build_graph()` → compiled parent graph, cached in a module global; nodes `start_turn`, `tool_agent`; sub-graph nodes `call_model`, `run_tools`, `nudge`, `ask_user`, `check_answer`, `finish`. Compiled with `checkpointer=None` and a comment marking the slot.
  - `run_turn(ctx: TurnContext, message: str) -> TurnState`, invoking with `context=ctx` and `config={"recursion_limit": 60}`.

- [ ] **Step 1: Write failing tests** in `tests/agent/test_graph.py` (reuse the `demo` capability fixture style from `test_loop.py`):
  - `test_graph_has_the_flow_steps`: `set(build_graph().get_graph(xray=True).nodes)` ⊇ `{"start_turn", "tool_agent:call_model", "tool_agent:run_tools", "tool_agent:nudge", "tool_agent:ask_user", "tool_agent:check_answer", "tool_agent:finish"}`.
  - `test_graph_state_holds_no_session_or_client`: run `run_turn` with a FakeLlm answering "Hi."; `json.dumps(state, default=str)` succeeds and no value in the state is a `Session`, `LlmClient` or `DeadlineClient`.
  - `test_turn_with_nudge_and_max_tools_fits_the_recursion_limit`: FakeLlm scripted with one plan-as-answer ("We need to call get_kpi."), then 12 tool calls, then text; `handle_message` returns a non-empty reply and `len(fake.calls) <= 10`.
- [ ] **Step 2: Run** `venv/bin/python -m pip install langgraph==1.2.24 && venv/bin/python -m pytest tests/agent/test_graph.py -q` — FAIL (no module `graph`).
- [ ] **Step 3: Implement `graph.py`.** Nodes take `(state, runtime: Runtime[TurnContext])` and return partial state updates. Routing after `call_model`: past `MAX_ROUNDS` → `check_answer` with `reply=None`; tool calls → `run_tools`; plan-as-answer and not `nudged` → `nudge`; else `check_answer`. After `run_tools`: `asked` set → `ask_user` else `call_model`. `ask_user` and `finish` end the graph. Each node keeps the DB writes the loop does today (`conversations.append` at the same points; `maybe_summarise` in `finish`). Logic of each branch is today's `handle_message`, moved, not changed.
- [ ] **Step 4: Rewire `loop.handle_message`** to: build `DeadlineClient` and `TurnContext`, call `run_turn` (the `start_turn` node gets/creates the conversation, redacts, routes and builds the messages), map the state to `AgentReply` (`needs_input=state["asked"]` when set).
- [ ] **Step 5: Run** `venv/bin/python -m pytest tests/agent tests/llm -q` — all PASS; then the full suite `venv/bin/python -m pytest -q` — all PASS (754 + new).
- [ ] **Step 6: Update** `requirements.txt` and the CLAUDE.md Agent paragraph.
