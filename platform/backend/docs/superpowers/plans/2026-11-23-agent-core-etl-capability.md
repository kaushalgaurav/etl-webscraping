# Agent Core + ETL Capability Implementation Plan (Plan 2 of 2)

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A chat endpoint for Nimbli that answers questions about a survey's dashboard from stored data, and proposes changes to its refresh (add/remove a source, schedule, run now) that apply only on approval, built so survey creation and monitoring plug in later as more capabilities.

**Architecture:** `app/llm/` is a small client for gpt-oss-120b on Bedrock (OpenAI-compatible Chat Completions over `requests`), plus a JSON helper, a number guard and a redaction hook. `app/modules/agent/` is a capability-agnostic core: scope, capability registry, tool-calling loop, pending actions, conversations, a RAG store. `agent/capabilities/etl/` is the first capability, calling Plan 1's workflow service functions. The report's model-written summary is added to Plan 1's report step.

**Tech Stack:** FastAPI, SQLAlchemy 2, Pydantic v2, `requests`, pgvector (Postgres) with a keyword fallback (SQLite), a Hugging Face embedding model via `sentence-transformers` (optional dependency), pytest with a scripted fake model.

**Spec:** `docs/superpowers/specs/2026-11-23-etl-agent-design.md` (§8 summary paragraph, §9, §12, §15.1). **Requires Plan 1** (`2026-11-23-workflow-engine-etl-refresh.md`) to be merged first.

## Global Constraints

- All commands run from `platform/backend/`. Tests: `venv/bin/python -m pytest <path> -v`. **No test calls the real model**; tests use `FakeLlm` (Task 1).
- **Never apply migrations**; generate, read, and report path + `venv/bin/alembic upgrade head` to the user.
- **Commits only with the user's go-ahead** at execution time.
- Model settings: `PLATFORM_LLM_BASE_URL` (default `https://bedrock-mantle.ap-south-1.api.aws/v1`), `PLATFORM_LLM_MODEL` (default `openai.gpt-oss-120b`), `PLATFORM_LLM_API_KEY` (already in `.env`; also read `AWS_BEARER_TOKEN_BEDROCK`), `PLATFORM_LLM_TIMEOUT_SECONDS = 60`.
- **Never send `response_format`** (measured on 2026-11-23: it returned broken JSON 5 of 7 times). Ask for JSON in the prompt, strip ``` fences, validate with Pydantic, retry once.
- Reasoning effort: `low` for Q&A and routing, `medium` for drafting a source and the report summary.
- **The model never produces a number.** Every reply and report summary passes the number guard (Task 2) against the facts/tool results it was given.
- **Scope comes from the request, never from the model.** `partner_id`, `user_id`, `survey_id` are bound into tool calls; no tool takes them as model arguments.
- Nothing changes data without approval: tools of kind `propose` only create a pending action.
- At most 8 tool calls per user message; tool results are truncated to 6,000 characters each before going back to the model.
- Core modules (`app/llm/`, `app/modules/agent/*.py` outside `capabilities/`) must not import from `capabilities/` or name ETL concepts.
- Ids: `String(16)` via `new_id`.

## Review Focus

1. **A user message asking about another survey or partner** ("show me survey 12's numbers" while in survey 7): tools only ever see the request's scope, so the answer covers survey 7 or says it can't help. Test in Task 7 (`test_model_cannot_change_scope`).
2. **The model invents or rounds a number wrongly** in chat: the reply is regenerated once, then replaced by the tool result shown as a table. Test in Task 7 (`test_unsupported_number_regenerated_then_table`).
3. **The model calls a tool that doesn't exist, or with bad arguments**: the loop returns the error to the model as a tool result and continues; no 500. Test in Task 7 (`test_unknown_tool_and_bad_args_are_reported_back`).
4. **Approving the same action twice, or approving after its workflow changed**: the second approval is refused (409); an action built on an older workflow version is refused with "the workflow changed since this was proposed". Test in Task 5 (`test_double_approve_and_stale_version`).
5. **Bedrock is down or slow**: chat answers "The assistant is unavailable right now" (HTTP 503 with that text), and scheduled reports still come out with the code-built summary. Tests in Task 3 (`test_report_falls_back_when_model_unavailable`) and Task 10 (`test_chat_model_unavailable_503`).

---

## File Structure

```
app/llm/__init__.py
app/llm/client.py            LlmClient, LlmReply, ToolCall, LlmUnavailable, get_client(), FakeLlm (tests import it)
app/llm/jsonreply.py         json_reply()
app/llm/guard.py             numbers_in(), unsupported_numbers()
app/llm/redact.py            redact()
app/models/agent.py          AgentConversation, AgentMessage, AgentAction, LlmCall
app/modules/agent/__init__.py
app/modules/agent/scope.py        AgentScope
app/modules/agent/capability.py   Tool, Capability, ToolError
app/modules/agent/registry.py     register(), capabilities(), route()
app/modules/agent/actions.py      create_pending(), approve(), reject()
app/modules/agent/conversations.py  get_or_create(), history(), append(), maybe_summarise()
app/modules/agent/loop.py         AgentReply, handle_message()
app/modules/agent/rag/store.py    Doc, Hit, VectorStore, KeywordStore, PgVectorStore, get_store()
app/modules/agent/rag/embed.py    embed()
app/modules/agent/rag/indexer.py  index_catalogue(), index_run()
app/modules/agent/schemas.py, router.py
app/modules/agent/capabilities/__init__.py   registers enabled capabilities
app/modules/agent/capabilities/etl/__init__.py  CAPABILITY
app/modules/agent/capabilities/etl/tools.py     read + propose tool handlers
app/modules/agent/capabilities/etl/actions.py   action handlers
app/modules/agent/capabilities/etl/sample.py    sample_fetch() (dry run, nothing persisted)
app/modules/agent/capabilities/etl/prompt.py    context block
app/modules/workflows/etl/narrative.py          model_summary()
Modify: app/core/config.py, app/models/__init__.py, app/routes/__init__.py, app/modules/workflows/runner.py (listeners),
        app/modules/workflows/etl/report.py + steps.py (model summary), app/modules/kpi/router.py + service.py (shared aggregate)
Tests:  tests/llm/test_*.py, tests/agent/test_*.py
Eval:   tests/agent_eval/questions.yaml, scripts/run_agent_eval.py (manual, real model)
```

---

### Task 1: Model client

**Files:**
- Create: `app/llm/__init__.py`, `app/llm/client.py`, `app/llm/jsonreply.py`
- Modify: `app/core/config.py` (the four LLM settings in Global Constraints)
- Test: `tests/llm/__init__.py`, `tests/llm/test_client.py`

**Interfaces:**
- Produces:
  - `ToolCall(id: str, name: str, arguments: dict | None, raw_arguments: str)`: `arguments` is None when the model's JSON didn't parse.
  - `LlmReply(content: str, tool_calls: list[ToolCall], input_tokens: int, output_tokens: int, latency_ms: int)`.
  - `class LlmUnavailable(Exception)`: network error, timeout, 5xx, 429 after one retry, or missing key.
  - `class LlmClient`: `chat(messages: list[dict], *, tools: list[dict] | None = None, reasoning: Literal["low","medium","high"] = "low", purpose: str, max_tokens: int = 4000) -> LlmReply`. POSTs `{base_url}/chat/completions` with `model`, `messages`, `tools` (OpenAI function format), `reasoning_effort`, `max_tokens`; `Authorization: Bearer <key>`. One retry on 429/5xx after 2 s. Logs every call through an injectable `on_call(purpose, model, input_tokens, output_tokens, latency_ms, ok)` hook (Task 4 wires it to the `llm_calls` table).
  - `get_client() -> LlmClient` (module singleton, overridable with `set_client(client)` for tests).
  - `FakeLlm(LlmClient)`: built from a list of scripted `LlmReply` objects (or callables taking `messages`), returned in order; records every `messages` list it received in `.calls`.
  - `json_reply(client, messages, model: type[T], *, reasoning="medium", purpose: str) -> T`: appends "Reply with JSON only, no markdown, matching this schema: <model.model_json_schema()>"; strips one surrounding ``` / ```json fence; `model.model_validate_json`; on failure, one retry with the validation error appended; then raises `ValueError`.

- [ ] **Step 1: Write the failing tests** (use `pytest-httpserver`, already in `requirements-dev.txt`, as a fake endpoint): `test_chat_sends_reasoning_and_tools` (request body has `reasoning_effort == "low"`, `tools`, no `response_format`), `test_tool_calls_parsed_and_bad_json_arguments_kept_raw`, `test_retry_once_on_503_then_unavailable`, `test_missing_key_unavailable`, `test_json_reply_strips_fences`, `test_json_reply_retries_once_then_raises`.
- [ ] **Step 2: Run** `venv/bin/python -m pytest tests/llm/test_client.py -v`. Expected: FAIL.
- [ ] **Step 3: Implement** (read `check_llm.py` for the request shape that was measured to work).
- [ ] **Step 4: Run** the tests. Expected: PASS.
- [ ] **Step 5: Commit** `feat(llm): Bedrock chat client, JSON helper, fake for tests`

---

### Task 2: Number guard and redaction

**Files:**
- Create: `app/llm/guard.py`, `app/llm/redact.py`
- Test: `tests/llm/test_guard.py`, `tests/llm/test_redact.py`

**Interfaces:**
- Produces:
  - `numbers_in(text: str) -> list[float]`: reads `12,34,567` and `1,234,567`, decimals, `%`, a leading `+`/`-`, and `lakh`/`crore` words (`4.2 lakh` → 420000, `1.1 crore` → 11000000). Ignores numbers inside a financial-year label (`2024-2025`, `2024-25`) and standalone years 1900–2100.
  - `unsupported_numbers(text: str, facts: object, *, small_int_max: int = 10) -> list[str]`: every number in `text` must match a number found anywhere in `facts` (walk dicts/lists; numbers inside strings too), allowing rounding to 0, 1 or 2 decimals and the same value scaled as lakh/crore; integers ≤ `small_int_max` are allowed (counts like "3 KPIs rose"). Returns the offending number strings as written.
  - `redact(text: str) -> str`: replaces Indian mobile numbers (`(\+91[\s-]?)?[6-9]\d{9}`), emails, and 12-digit Aadhaar-shaped numbers (`\d{4}\s?\d{4}\s?\d{4}`) with `[phone]`, `[email]`, `[id]`.

- [ ] **Step 1: Write the failing tests**

```python
def test_reads_indian_and_western_grouping():
    assert numbers_in("12,34,567 and 1,234,567") == [1234567.0, 1234567.0]
def test_lakh_crore():
    assert numbers_in("4.2 lakh births, 1.1 crore people") == [420000.0, 11000000.0]
def test_years_ignored():
    assert numbers_in("In 2024-2025 and 2023, coverage was 88.5%") == [88.5]
def test_rounded_value_supported():
    assert unsupported_numbers("Coverage is 88.5%", {"value": 88.4612}) == []
def test_invented_number_caught():
    assert unsupported_numbers("Coverage is 91%", {"value": 88.46}) == ["91%"]
def test_small_counts_allowed():
    assert unsupported_numbers("3 KPIs rose", {}) == []
def test_redact():
    assert redact("call 9876543210 or a@b.in, id 1234 5678 9012") == "call [phone] or [email], id [id]"
```

- [ ] **Step 2: Run** `venv/bin/python -m pytest tests/llm/test_guard.py tests/llm/test_redact.py -v`. Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** the tests. Expected: PASS.
- [ ] **Step 5: Commit** `feat(llm): number guard and redaction`

---

### Task 3: Model-written report summary

**Files:**
- Create: `app/modules/workflows/etl/narrative.py`
- Modify: `app/modules/workflows/etl/report.py` (Summary section: model paragraph first when present, then `summary_text`), `app/modules/workflows/etl/steps.py` (`report` step calls `model_summary`), `app/core/config.py` (`llm_report_summary: bool = True`)
- Test: `tests/agent/__init__.py`, `tests/agent/test_narrative.py`

**Interfaces:**
- Consumes: `get_client`, `LlmUnavailable`, `unsupported_numbers`; Plan 1 `build_diff` output and the headline rows.
- Produces: `model_summary(facts: dict) -> str | None`. `facts = {"diff": diff, "headlines": [...]}`. System prompt: "Write 1–2 short paragraphs for a public-health official summarising this refresh. Use only numbers present in the facts. No advice, no speculation about causes." Reasoning `medium`, purpose `"report_summary"`. Returns None when the setting is off, the model is unavailable, or `unsupported_numbers(text, facts)` is non-empty (logged at WARNING with the numbers).

- [ ] **Step 1: Write the failing tests** `test_summary_used_when_numbers_check_out` (FakeLlm text uses only fact numbers → returned), `test_summary_dropped_on_invented_number`, `test_report_falls_back_when_model_unavailable` (Review Focus 5: FakeLlm raises `LlmUnavailable` → None, and `build_sections` still has the code summary).
- [ ] **Step 2: Run** `venv/bin/python -m pytest tests/agent/test_narrative.py -v`. Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** the tests plus `tests/workflows -q`. Expected: PASS.
- [ ] **Step 5: Commit** `feat(etl-workflow): model-written report summary behind the number guard`

---

### Task 4: Agent tables

**Files:**
- Create: `app/models/agent.py`
- Modify: `app/models/__init__.py`; `app/llm/client.py` (default `on_call` writes an `LlmCall` row in its own session; failures to log never break a call)
- Test: `tests/agent/test_models.py`

**Interfaces:**
- Produces:
  - `AgentConversation`: `id`, `partner_id`, `user_id: str(64)`, `survey_id: int|None` (index), `summary: Text|None` (running summary of older turns), `created_at`, `updated_at`.
  - `AgentMessage`: `id`, `conversation_id` FK (index), `role: str(16)` (`user|assistant|tool`), `content: Text`, `tool_name: str(64)|None`, `tool_call_id: str(64)|None`, `tool_calls: JSON|None`, `created_at`.
  - `AgentAction`: `id`, `partner_id`, `user_id`, `survey_id: int|None`, `conversation_id: str|None`, `capability: str(32)`, `action_type: str(64)`, `payload: JSON`, `preview: JSON|None`, `summary: Text` (plain description shown on the button), `based_on: JSON|None` (e.g. `{"workflow_id": ..., "version": 3}`), `status: str(16)` (`pending|approved|rejected|failed`), `result: JSON|None`, `error: Text|None`, `decided_by: str(64)|None`, `decided_at`, `created_at`.
  - `LlmCall`: `id`, `purpose: str(32)`, `model: str(64)`, `input_tokens: int`, `output_tokens: int`, `latency_ms: int`, `ok: bool`, `created_at`.

- [ ] **Step 1: Write the failing test** `test_agent_rows_round_trip` (one of each; `AgentAction.status` defaults `pending`).
- [ ] **Step 2: Run** `venv/bin/python -m pytest tests/agent/test_models.py -v`. Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** the test. Expected: PASS.
- [ ] **Step 5: Generate the migration** `venv/bin/alembic revision --autogenerate -m "agent tables"`; read it (creates only these four tables); do not apply.
- [ ] **Step 6: Commit** `feat(agent): conversation, message, action and model-call tables`

---

### Task 5: Core: scope, capabilities, registry, pending actions

**Files:**
- Create: `app/modules/agent/__init__.py`, `scope.py`, `capability.py`, `registry.py`, `actions.py`
- Test: `tests/agent/test_core.py` (registers a fake capability `"demo"`)

**Interfaces:**
- Produces:
  - `AgentScope` (frozen dataclass): `partner_id: int | None`, `user_id: str`, `survey_id: int | None`, `conversation_id: str | None = None`, `extras: dict = {}`.
  - `class ToolError(Exception)`: a message the model should see ("No run with that id for this survey").
  - `Tool` (frozen dataclass): `name: str`, `description: str`, `parameters: dict` (JSON Schema object), `handler: Callable[[Session, AgentScope, dict], dict]`, `kind: Literal["read","propose"]`.
  - `Capability` (frozen dataclass): `name: str`, `description: str` (one line, for routing), `tools: tuple[Tool, ...]`, `action_handlers: dict[str, Callable[[Session, AgentScope, AgentAction], dict]]`, `context: Callable[[Session, AgentScope], str] | None = None`, `available: Callable[[AgentScope], bool] = lambda s: True` (e.g. ETL needs `survey_id`).
  - `registry.register(cap)`, `registry.capabilities() -> list[Capability]`, `registry.get(name) -> Capability`, `registry.tools_for(caps) -> dict[str, tuple[Capability, Tool]]` (tool names must be unique across capabilities, else `ValueError` at register time), `registry.openai_tools(tools) -> list[dict]` (`{"type": "function", "function": {name, description, parameters}}`).
  - `registry.route(client, message: str, scope: AgentScope) -> list[Capability]`: available capabilities; with exactly one, return it without a model call; with several, `json_reply` (reasoning `low`, purpose `"route"`) choosing names from the list, falling back to all available on error or empty choice.
  - `actions.create_pending(db, scope, *, capability: str, action_type: str, payload: dict, summary: str, preview: dict | None = None, based_on: dict | None = None) -> AgentAction`.
  - `actions.approve(db, action_id: str, scope: AgentScope) -> AgentAction`: 404 if missing or another partner's; `ActionNotPending` (→ 409) if not `pending`; calls the capability's handler; handler `ToolError`/`StaleAction` → status `failed` with the message (→ 409 for `StaleAction`); success → `approved` + `result`, `decided_by`, `decided_at`.
  - `actions.reject(db, action_id, scope) -> AgentAction`.
  - `class StaleAction(Exception)`: raised by handlers when `based_on` no longer matches.

- [ ] **Step 1: Write the failing tests** `test_duplicate_tool_names_refused`, `test_route_single_capability_no_model_call` (FakeLlm with no script; `.calls == []`), `test_route_several_uses_model_and_falls_back`, `test_approve_runs_handler_once`, `test_double_approve_and_stale_version` (Review Focus 4), `test_other_org_cannot_approve`.
- [ ] **Step 2: Run** `venv/bin/python -m pytest tests/agent/test_core.py -v`. Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** the tests. Expected: PASS.
- [ ] **Step 5: Commit** `feat(agent): scope, capability registry, routing hook, pending actions`

---

### Task 6: Conversations

**Files:**
- Create: `app/modules/agent/conversations.py`
- Test: `tests/agent/test_conversations.py`

**Interfaces:**
- Produces:
  - `get_or_create(db, scope) -> AgentConversation` (an existing `scope.conversation_id` must belong to the same org/user/survey, else 404).
  - `append(db, conversation, role, content, *, tool_name=None, tool_call_id=None, tool_calls=None) -> AgentMessage`.
  - `history(db, conversation, last_n: int = 12) -> list[dict]`: OpenAI-format messages, oldest first, preceded by `{"role": "system", "content": "Earlier in this conversation: <summary>"}` when a summary exists. Never starts with an orphan `tool` message.
  - `maybe_summarise(db, conversation, client) -> None`: when there are more than 24 messages not covered by the summary, `client.chat` (reasoning `low`, purpose `"summarise"`) folds the oldest ones into `conversation.summary`; on `LlmUnavailable`, do nothing.

- [ ] **Step 1: Write the failing tests** `test_history_order_and_window`, `test_history_never_starts_with_tool_message`, `test_conversation_of_other_user_404`, `test_summarise_folds_old_turns`.
- [ ] **Step 2: Run** `venv/bin/python -m pytest tests/agent/test_conversations.py -v`. Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** the tests. Expected: PASS.
- [ ] **Step 5: Commit** `feat(agent): conversation storage and history window`

---

### Task 7: The agent loop

**Files:**
- Create: `app/modules/agent/loop.py`
- Test: `tests/agent/test_loop.py` (fake capability with a read tool returning `{"value": 88.46}`, a propose tool, and FakeLlm scripts)

**Interfaces:**
- Consumes: Tasks 1, 2, 5, 6.
- Produces:
  - `AgentReply` (Pydantic): `conversation_id: str`, `text: str`, `sources: list[dict]` (`{"tool", "summary"}` per read-tool call), `pending_action: dict | None` (`{"id", "summary", "preview"}`), `needs_input: list[dict] | None` (`{"field", "label", "options": list[str] | None}`).
  - `handle_message(db, scope: AgentScope, message: str, client: LlmClient | None = None) -> AgentReply`:
    1. `conversation = get_or_create`; `append(user, redact(message))`.
    2. `caps = route(...)`; tools = their tools + the core tool `ask_user` (`{"fields": [{"field", "label", "options"}]}`), which ends the turn with `needs_input`.
    3. System prompt = base rules (below) + each capability's `context(db, scope)` block.
    4. Loop up to 8 tool calls: `client.chat(..., tools, reasoning="low", purpose="chat")`; for each tool call, look up the tool (unknown → tool result `{"error": "Unknown tool '<name>'"}`); arguments that didn't parse or fail the schema's required keys → `{"error": "..."}`; `ToolError` → `{"error": msg}`; any other exception → `{"error": "The tool failed."}` (logged). Handlers get `scope` from the request, never from arguments. Propose-tool results carry the created action; remember the last one for `pending_action`. Results are JSON, truncated to 6,000 characters.
    5. Final text: `unsupported_numbers(text, all tool results of this turn + the last 12 messages)`. Non-empty → one regeneration with "These numbers are not in the tool results: … Use only numbers from tool results." Still failing → replace the text with "Here is what the data shows:" plus a Markdown table built from the last read-tool result.
    6. Persist assistant/tool messages; `maybe_summarise`.
    7. `LlmUnavailable` propagates (the router turns it into 503).
  - Base rules text (exact): "You are the Nimbli assistant for one partner and one survey. Use tools for every fact and number; never state a number that is not in a tool result. If the user asks about another survey or partner, say you can only help with the current one. Changes (adding or removing a source, schedule, running a refresh) are only ever proposed for the user to approve. If something required is missing, call ask_user."

- [ ] **Step 1: Write the failing tests**

```python
def test_answer_uses_tool_result(db): ...                  # model calls read tool, then answers "88.5%" -> reply text kept, sources has 1 entry
def test_model_cannot_change_scope(db):                     # Review Focus 1
    # model calls the read tool with {"survey_id": 12}; handler records the scope it received -> survey_id == 7
def test_unsupported_number_regenerated_then_table(db): ... # Review Focus 2: two replies with "91%" -> final text starts "Here is what the data shows:" and has a table
def test_unknown_tool_and_bad_args_are_reported_back(db):   # Review Focus 3: second model call's messages include both {"error": ...} tool results; no exception
def test_propose_tool_sets_pending_action(db): ...
def test_ask_user_returns_needs_input(db): ...
def test_tool_call_limit(db): ...                           # model keeps calling tools -> stops after 8, replies with what it has
def test_user_message_redacted_before_model(db): ...        # FakeLlm.calls[0] contains "[phone]", not the number
```

- [ ] **Step 2: Run** `venv/bin/python -m pytest tests/agent/test_loop.py -v`. Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** the tests. Expected: PASS.
- [ ] **Step 5: Commit** `feat(agent): tool-calling loop with scope binding, guard, ask-back`

---

### Task 8: RAG store and indexing

**Files:**
- Create: `app/modules/agent/rag/__init__.py`, `store.py`, `embed.py`, `indexer.py`
- Modify: `app/modules/workflows/runner.py` (add `add_listener(fn: Callable[[Session, WorkflowRun], None])`; call listeners after a run finishes, catching and logging their errors), `app/core/config.py` (`embedding_model: str = "intfloat/multilingual-e5-small"`, `rag_backend: Literal["auto","pgvector","keyword"] = "auto"`), `requirements.txt` (`pgvector==0.3.6`; `sentence-transformers` goes in a new `requirements-rag.txt`, because it pulls in torch)
- Test: `tests/agent/test_rag.py` (keyword backend only)

**Interfaces:**
- Produces:
  - `Doc(collection: str, doc_key: str, text: str, metadata: dict, partner_id: int | None | None, survey_id: int | None)`; `Hit(doc: Doc, score: float)`.
  - `VectorStore` protocol: `upsert(db, docs: list[Doc]) -> int`, `delete(db, collection: str, *, partner_id=None, survey_id=None) -> int`, `search(db, collection: str, query: str, *, partner_id: int | None, survey_id: int | None, k: int = 8) -> list[Hit]`. Search returns docs where (`partner_id` is None or equals) and (`survey_id` is None or equals).
  - `KeywordStore`: stores docs in table `agent_documents` (columns as `Doc` + `id`, `updated_at`; unique `(collection, doc_key, partner_id, survey_id)`), scores with `difflib.SequenceMatcher` + token overlap, like `merging/semantic.py`.
  - `PgVectorStore`: same table plus `embedding vector(384)`; `search` orders by cosine distance; used when the DB is Postgres, the `vector` extension exists and `sentence-transformers` imports. `get_store(db)` picks per `rag_backend` (`auto` = pgvector when possible, else keyword) and logs which.
  - `embed(texts: list[str], *, is_query: bool) -> list[list[float]]` (e5 prefixes: `"query: "` / `"passage: "`; model loaded lazily once).
  - `index_catalogue(db) -> int`: collection `indicators` from `constants/hmis_indicators.tsv` (key = `variable`, text = `indicator | programme | grouping`), the 28 cards (`dashboard_kpis.KPIS`: key = id, text = name + meaning), and the template catalogue (`kpi_catalog.load_catalog()`); collection `sources` from `modules/sources/seed_sources.json` (name, publisher, theme, notes). All with `partner_id=None`, `survey_id=None`.
  - `index_run(db, run: WorkflowRun) -> None` (registered as a runner listener in `capabilities/etl/__init__.py`): collection `runs`, one doc per finished run, text = `summary_text(run.summary)` plus finding lines, scoped to the workflow's org and survey; also collection `columns`: one doc per measure column of the survey's `dashboard_master` (Census `*_census`, HMIS and `web_*` columns; text = the column name turned into words, plus the HMIS label from `hmis_indicators.tsv` when the column matches a `variable`), replaced on every run. (There is no ready list of Census column labels in `constants/`, so they come from the merged data itself.)
  - The `agent_documents` migration is hand-edited after autogenerate: on Postgres, `CREATE EXTENSION IF NOT EXISTS vector` and the `embedding` column; on SQLite, no `embedding` column. Generate, edit, read; do not apply.

- [ ] **Step 1: Write the failing tests** `test_keyword_search_finds_institutional_deliveries` (index a few HMIS rows; query "institutional deliveries" → top hit is the right variable), `test_scope_filter_hides_other_survey_and_org`, `test_upsert_replaces_same_key`, `test_runner_listener_called_and_errors_swallowed`.
- [ ] **Step 2: Run** `venv/bin/python -m pytest tests/agent/test_rag.py -v`. Expected: FAIL.
- [ ] **Step 3: Implement.** Expose `POST /agent/index` (admin, re-runs `index_catalogue`) in Task 10's router.
- [ ] **Step 4: Run** the tests. Expected: PASS.
- [ ] **Step 5: Generate and hand-edit the migration** as above. Do not apply.
- [ ] **Step 6: Commit** `feat(agent): RAG store (pgvector + keyword fallback), catalogue and run indexing`

---

### Task 9: ETL capability

**Files:**
- Create: `app/modules/agent/capabilities/__init__.py` (imports and registers `etl.CAPABILITY`; future `survey`, `monitoring` go here), `capabilities/etl/__init__.py`, `tools.py`, `actions.py`, `sample.py`, `prompt.py`
- Modify: `app/modules/kpi/service.py` + `app/modules/kpi/router.py`: move the body of `aggregate_kpis` into `kpi/service.aggregate_for_survey(db, body: KpiAggregateRequest) -> dict` (router calls it; behaviour unchanged; the existing tests and `/kpi/aggregate` stay as they are)
- Test: `tests/agent/test_etl_capability.py`

**Interfaces:**
- Consumes: Plan 1 `workflows.service` (`get_workflow`, `update_workflow`, `create_workflow`), `runner.start_run`, `snapshots.query`, `etl.adopt.draft_from_history`, `etl.config` models; Task 5 `create_pending`, `StaleAction`; Task 8 `get_store`.
- Produces: `CAPABILITY = Capability(name="etl", description="Questions about this survey's dashboard data, its refreshes and history; adding or removing data sources; refresh schedule.", available=lambda s: s.survey_id is not None, ...)`.

  **Read tools** (the scope's survey's `etl_refresh` workflow is looked up by the handler; no workflow → `ToolError("This survey has no automatic refresh yet. I can set one up from its past fetches (propose_setup_refresh).")`):

  | Tool | Parameters | Returns |
  |---|---|---|
  | `get_refresh_setup` | — | sources (key, label, refresh policy, last status/time), schedule, next run, last run status |
  | `list_runs` | `limit` (≤20) | id, date, status, trigger, one-line summary |
  | `get_run` | `run_id` (or `"latest"`) | steps, findings, diff (`run.summary`), report available |
  | `query_history` | `metric_key`, `group_level`, `group_key?`, `period?`, `run_id?` | snapshot rows (≤200) |
  | `find_indicator` | `text` | top 5 from collections `indicators` + `columns`, each marked `in_this_survey` (key present in the latest snapshots or dashboard columns) |
  | `aggregate` | `column`, `agg` (`sum`/`mean`), `group_by` (`none`/`state`/`district`), `period?` | `aggregate_for_survey` result, trimmed to the top 50 groups |
  | `find_source` | `text` | top 5 from collection `sources` plus known hosts (Census API, HMIS, data.gov.in, any web URL) |

  **Propose tools** (create an action via `create_pending`; `based_on = {"workflow_id", "version"}`):

  | Tool | Parameters | Action type and what approval does |
  |---|---|---|
  | `propose_setup_refresh` | `schedule?` | `setup_refresh`: `draft_from_history` → `create_workflow` |
  | `propose_add_source` | either `request` (a `FetchRequest` dict without `survey_id`), or `page_url` + `tables` (list of `WebTableMapping`) | First `sample_fetch` (preview attached; a failed sample → `ToolError` with the reason, no action). `add_source`: append the source (refresh policy defaulted as in adopt), re-validate `EtlConfig`, `update_workflow` (version bump) |
  | `propose_remove_source` | `key` | `remove_source`: remove it, re-validate (mergeability may refuse: return that message) |
  | `propose_schedule` | `kind`, `time?`, `weekday?` | `set_schedule`: `update_workflow(schedule=...)` |
  | `propose_run_now` | — | `run_now`: `start_run(..., "manual")`; `RunInProgress` → `ToolError("A refresh is already running.")` |

  Every action handler first checks `workflow.version == action.based_on["version"]`, else raises `StaleAction("The refresh setup changed since this was proposed; ask again.")`.
  - `sample.sample_fetch(db, survey_id: int, source: FetchSource | WebSource) -> dict` (`{"rows", "columns", "preview": first 20 rows, "warnings"}`), **writing nothing to warehouse tables**: Census → `ingestion_service.ingest_with_params("census_india", config)` limited to one state (the request's state, else state 10); CSV/API/HTML → `ingest_from_url(url, connector_override)`; HMIS → `hmis_reports.iter_chunks(path, max_files_per_chunk=1, plan=hmis_reports.plan_chunks(path)[:1])`, first chunk only; Website → `create_scan` + `run_scan`, preview of the matching findings (the scan stays in staging and expires as usual).
  - `prompt.context(db, scope) -> str`: survey id, whether a refresh exists, its sources and the latest run's date and status, in ≤ 15 lines. Adds: "HMIS values are cumulative within a financial year; compare the same period across years. Census is 2011."

- [ ] **Step 1: Write the failing tests** (Plan 1 tables populated directly; `sample_fetch` and `start_run` monkeypatched): `test_get_refresh_setup_without_workflow_suggests_setup`, `test_query_history_scoped_to_survey`, `test_propose_add_source_runs_sample_and_creates_action`, `test_failed_sample_creates_no_action`, `test_approve_add_source_bumps_version`, `test_approve_remove_source_refused_when_unmergeable`, `test_approve_run_now_while_running`, `test_sample_fetch_writes_nothing` (row counts of `census_raw`/`hmis_raw`/`datasets` unchanged, with the connectors faked at their lowest level).
- [ ] **Step 2: Run** `venv/bin/python -m pytest tests/agent/test_etl_capability.py -v`. Expected: FAIL.
- [ ] **Step 3: Implement**, including the `aggregate_for_survey` extraction. Run `venv/bin/python -m pytest -q` to confirm the KPI endpoint still behaves the same.
- [ ] **Step 4: Run** the tests. Expected: PASS.
- [ ] **Step 5: Commit** `feat(agent): ETL capability (history, sources, schedule, run now)`

---

### Task 10: Agent API and evaluation set

**Files:**
- Create: `app/modules/agent/schemas.py`, `app/modules/agent/router.py`, `tests/agent_eval/questions.yaml`, `scripts/run_agent_eval.py`
- Modify: `app/routes/__init__.py` (include the router), `CLAUDE.md` (an "Agent (`modules/agent/`)" section: core vs capabilities, how to add one, the guard and scope rules, settings)
- Test: `tests/agent/test_api.py`

**Interfaces:**
- Produces (every endpoint takes `partner_id` and `user_id`, which the portal supplies, as query params; `partner_id` is optional (None = no partner)):

| Method & path | Body | Returns |
|---|---|---|
| `POST /agent/chat` | `{survey_id?, conversation_id?, message}` (message 1–4,000 chars) | `AgentReply`; **503** `{"detail": "The assistant is unavailable right now."}` on `LlmUnavailable` |
| `POST /agent/actions/{id}/approve` | — | the action; 404 / 409 as in Task 5 |
| `POST /agent/actions/{id}/reject` | — | the action |
| `GET /agent/conversations/{id}` | — | messages (user/assistant only) |
| `POST /agent/index` | — | `{"indexed": n}` |

  `questions.yaml`: about 30 entries `{question, survey_id, expect_tools: [...], expect_in_answer: [...] | null, expect_action: str | null}` covering: what's new, a KPI's latest value, a KPI two years ago, why a run was partial, which sources, add NFHS district data (web), add a data.gov.in resource, change to weekly, run now, a question about another survey (expects the refusal), an ambiguous request (expects `ask_user`). `scripts/run_agent_eval.py --survey <id>` runs them against the real model and a real database, prints pass/fail per question and the total cost from `llm_calls`. It is never run by pytest.

- [ ] **Step 1: Write the failing tests** `test_chat_round_trip_with_fake_model`, `test_chat_model_unavailable_503` (Review Focus 5), `test_approve_and_reject_endpoints`, `test_message_too_long_422`, `test_conversation_of_other_user_404`.
- [ ] **Step 2: Run** `venv/bin/python -m pytest tests/agent/test_api.py -v`. Expected: FAIL.
- [ ] **Step 3: Implement.** The tests inject `FakeLlm` with `set_client`.
- [ ] **Step 4: Run** the tests, then the whole suite `venv/bin/python -m pytest -q`. Expected: all PASS.
- [ ] **Step 5: Real-model smoke check (costs a few rupees; needs `PLATFORM_LLM_API_KEY`; ask the user before running):** `venv/bin/python scripts/run_agent_eval.py --survey <a survey with a workflow> --limit 5`. Report the pass rate and cost.
- [ ] **Step 6: Commit** `feat(agent): chat and approval API, evaluation set`

---

## Adding survey creation and monitoring later (no change to the core)

- **Survey creation:** `agent/capabilities/survey/` with tools such as `get_questionnaire_examples` (RAG over the questionnaire library), `draft_survey` (`json_reply` → a validated survey model), and `ask_user` for missing brief fields (topic, population, region, languages, length). One propose tool, `propose_publish_survey`, whose action handler calls the Nimbli survey app. `available = lambda s: True` (no survey yet). Register it in `capabilities/__init__.py`; routing switches on automatically when a second capability exists.
- **Monitoring:** a `monitoring` workflow type registered with Plan 1's engine (its own config model and steps: pull field progress → metric snapshots by enumerator/day → `compare_runs` thresholds → notifications), plus `agent/capabilities/monitoring/` read tools over its snapshots and runs. Same scheduler, pool, snapshots, checks, notifications and report builder.

## After Plan 2

Report to the user: the migration file paths (Tasks 4 and 8) and `venv/bin/alembic upgrade head`; that `pip install -r requirements-rag.txt` and the Postgres `vector` extension turn on semantic search (keyword search works without them); and the endpoint list in Task 10 for the portal team's chat panel.
