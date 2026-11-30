# Assistant on LangGraph + OpenAI SDK (short design)

Date: 2026-11-30 · Status: approved by the user ("proceed", option A)

## Why
The Nimbli assistant will grow from one flow (ETL: data questions, refresh, sources)
to three: survey creation and monitoring join the same assistant later. The user
wants LangGraph as the base that tracks where a conversation is in its flow, and
the official OpenAI SDK instead of hand-written `requests` calls to Bedrock.

## Goals
- The chat turn runs as a LangGraph graph with named steps.
- A parent graph routes into flows; today the only flow is the tool-calling agent.
  A later flow (survey creation, monitoring) is added as its own node/sub-graph.
- `app/llm/client.py` talks to Bedrock Mantle through the `openai` SDK.
- Behaviour unchanged: same replies, same safety rules. The 30 loop tests and the
  API tests pass unchanged.

## Non-goals
- No LangGraph state saver (checkpointer) yet: no new tables, no psycopg3. The
  graph is compiled with a slot for it; it is switched on when survey creation is
  designed (option A).
- No LangChain chat models, no prebuilt ReAct agent.
- No change to tools, capabilities, the number guard, actions or memory tables.

## Anti-goals
- Any number reaching the user without the guard.
- Scope (partner/user/survey) coming from anywhere but the request.
- Changes applied without a person's approval.
- Sending `response_format` to Bedrock.

## Approaches considered
- **A (picked).** Own small LangGraph graph; each step calls our OpenAI-SDK
  client; conversation memory stays in `agent_messages`, approvals in
  `agent_actions`; checkpointer added with survey creation.
- B. LangGraph prebuilt agent + LangChain `ChatOpenAI`: less code, but model
  calls go through LangChain, the Bedrock quirks and the number guard fit badly.
- C. LangGraph Postgres checkpointer now: new driver and tables before any flow
  needs them.

## Design
- **Client (`app/llm/client.py`)**: `openai.OpenAI(base_url, api_key, max_retries=0)`;
  `chat()` keeps its signature and `LlmReply`. Our own single retry stays (429/5xx/
  connection), because it must fit the chat turn's time budget. SDK errors map to
  `LlmUnavailable`. `FakeLlm`, `DeadlineClient`, `record_call` unchanged.
- **Graph (`app/modules/agent/graph.py`)**:
  - `TurnState` (TypedDict, plain data only, so a checkpointer can be added) and
    `TurnContext` (db session, scope, client, tools, conversation: runtime only).
  - Parent graph: `start_turn` (load conversation, redact, route capabilities,
    build system prompt) → `tool_agent` → END.
  - `tool_agent` sub-graph: `call_model` → `run_tools` | `nudge` | `check_answer`;
    `run_tools` → `call_model` | `ask_user`; `check_answer` (guard, one rewrite,
    table fallback) → `finish` (save, summarise).
- **`loop.py`** keeps `handle_message`, `BASE_RULES`, `AgentReply` as the public
  entry; helpers move to `agent/tooling.py` (tool running, limits) and
  `agent/answers.py` (fallback tables, facts). Imports used by tests keep working.
- `requirements.txt`: pin `openai` and `langgraph`.

## Left to the builder
File split details, node names, recursion limit (must allow 10 model calls).
