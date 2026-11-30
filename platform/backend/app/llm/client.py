"""Chat Completions client for Bedrock Mantle (through the OpenAI SDK), plus a
scripted fake for tests.

Bedrock Mantle speaks the OpenAI Chat Completions API, so the official `openai`
SDK talks to it with only `base_url` and the API key changed. The SDK's own
retries are off: our single retry has to fit the chat turn's time budget.

Measured on 2026-11-23 (`check_llm.py`): `response_format` JSON modes returned
broken JSON 5 of 7 times on this endpoint, so it is never sent; callers that
need JSON use `jsonreply.json_reply`, which asks for it in the prompt.
"""
import json
import logging
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Literal

import openai

from app.core.config import settings
from app.db.session import SessionLocal

log = logging.getLogger(__name__)

Reasoning = Literal["low", "medium", "high"]
OnCall = Callable[[str, str, int, int, int, bool], None]


class LlmUnavailable(Exception):
    """The model can't be reached right now (or no key is configured)."""


@dataclass
class ToolCall:
    id: str
    name: str
    arguments: dict | None  # None when the model's JSON didn't parse
    raw_arguments: str


@dataclass
class LlmReply:
    content: str = ""
    tool_calls: list[ToolCall] = field(default_factory=list)
    input_tokens: int = 0
    output_tokens: int = 0
    latency_ms: int = 0


def _parse_tool_calls(raw: list | None) -> list[ToolCall]:
    calls = []
    for item in raw or []:
        fn = item.get("function") or {}
        text = fn.get("arguments") or ""
        try:
            arguments = json.loads(text) if text.strip() else {}
            if not isinstance(arguments, dict):
                arguments = None
        except ValueError:
            arguments = None
        calls.append(ToolCall(id=item.get("id") or "", name=fn.get("name") or "",
                              arguments=arguments, raw_arguments=text))
    return calls


class LlmClient:
    RETRY_STATUSES = {429, 500, 502, 503, 504}

    def __init__(self, base_url: str, model: str, api_key: str | None, timeout: float = 60,
                 retry_wait: float = 2.0, on_call: OnCall | None = None):
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.api_key = api_key
        self.timeout = timeout
        self.retry_wait = retry_wait
        self.on_call = on_call
        self.sdk = openai.OpenAI(base_url=self.base_url, api_key=api_key or "missing",
                                 max_retries=0, timeout=timeout)

    def _record(self, purpose: str, input_tokens: int, output_tokens: int, latency_ms: int,
                ok: bool) -> None:
        if self.on_call is None:
            return
        try:
            self.on_call(purpose, self.model, input_tokens, output_tokens, latency_ms, ok)
        except Exception:  # noqa: BLE001 — logging a call must never break it
            log.warning("recording an LLM call failed", exc_info=True)

    def _create(self, body: dict, timeout: float):
        return self.sdk.chat.completions.create(**body, timeout=timeout)

    def _retryable(self, exc: Exception) -> bool:
        if isinstance(exc, openai.APIConnectionError):  # includes timeouts
            return True
        return isinstance(exc, openai.APIStatusError) and exc.status_code in self.RETRY_STATUSES

    @staticmethod
    def _reason(exc: Exception) -> str:
        if isinstance(exc, openai.APIStatusError):
            return f"HTTP {exc.status_code}: {exc.response.text[:200]}"
        return f"{type(exc).__name__}: {exc}"

    @staticmethod
    def _reply(completion, latency: int) -> LlmReply:
        message = completion.choices[0].message
        usage = completion.usage
        return LlmReply(content=message.content or "",
                        tool_calls=_parse_tool_calls(
                            [c.model_dump() for c in message.tool_calls or []]),
                        input_tokens=int(getattr(usage, "prompt_tokens", 0) or 0),
                        output_tokens=int(getattr(usage, "completion_tokens", 0) or 0),
                        latency_ms=latency)

    def chat(self, messages: list[dict], *, tools: list[dict] | None = None,
             reasoning: Reasoning = "low", purpose: str, max_tokens: int = 4000,
             timeout: float | None = None) -> LlmReply:
        """`timeout` is the whole call's budget (both attempts); default `self.timeout`."""
        budget = min(timeout, self.timeout) if timeout else self.timeout
        if not self.api_key:
            raise LlmUnavailable("No model API key is configured (PLATFORM_LLM_API_KEY).")
        body = {"model": self.model, "messages": messages, "reasoning_effort": reasoning,
                "max_tokens": max_tokens}
        if tools:
            body["tools"] = tools
        started = time.monotonic()
        completion, error = None, None
        for attempt in range(2):
            left = budget - (time.monotonic() - started)
            if left <= 0.5:
                error = error or "out of time"
                break
            try:
                completion, error = self._create(body, left), None
                break
            except openai.APIError as exc:
                error = self._reason(exc)
                if not self._retryable(exc) or attempt == 1:
                    break
            except ValueError as exc:  # a 200 whose body is not JSON: not worth a retry
                error = f"unreadable reply: {exc}"
                break
            if time.monotonic() - started + self.retry_wait >= budget:
                break  # no time for a retry
            time.sleep(self.retry_wait)
        latency = int((time.monotonic() - started) * 1000)
        if error is not None:
            self._record(purpose, 0, 0, latency, False)
            raise LlmUnavailable(f"The model did not answer ({error}).")
        try:
            reply = self._reply(completion, latency)
        except (AttributeError, IndexError, TypeError, ValueError) as exc:
            # e.g. a gateway's HTML page sent with status 200, or no message in the reply
            self._record(purpose, 0, 0, latency, False)
            raise LlmUnavailable(f"The model sent an unreadable reply: {exc}") from exc
        self._record(purpose, reply.input_tokens, reply.output_tokens, latency, True)
        return reply


class FakeLlm(LlmClient):
    """Returns scripted replies in order; records the messages of every call."""

    def __init__(self, replies: list):
        super().__init__(base_url="http://fake", model="fake", api_key="fake")
        self.replies = list(replies)
        self.calls: list[list[dict]] = []
        self.tools_seen: list[list[dict] | None] = []
        self.timeouts: list[float | None] = []

    def chat(self, messages, *, tools=None, reasoning="low", purpose, max_tokens=4000,
             timeout=None):
        self.calls.append([dict(m) for m in messages])
        self.tools_seen.append(tools)
        self.timeouts.append(timeout)
        assert self.replies, "FakeLlm ran out of scripted replies"
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply(messages) if callable(reply) else reply


def record_call(purpose: str, model: str, input_tokens: int, output_tokens: int,
                latency_ms: int, ok: bool) -> None:
    """Log one model call to `llm_calls`, in its own session. Never raises."""
    try:
        from app.models import LlmCall
        db = SessionLocal()
        try:
            db.add(LlmCall(purpose=purpose[:32], model=model[:64], input_tokens=input_tokens,
                           output_tokens=output_tokens, latency_ms=latency_ms, ok=ok))
            db.commit()
        finally:
            db.close()
    except Exception:  # noqa: BLE001
        log.warning("could not record an LLM call", exc_info=True)


class DeadlineClient:
    """Wraps a client so every call fits in what is left of one overall budget
    (one chat turn); past the deadline a call fails as unavailable."""

    def __init__(self, inner: LlmClient, seconds: float):
        self.inner = inner
        self.deadline = time.monotonic() + seconds

    def remaining(self) -> float:
        return self.deadline - time.monotonic()

    def chat(self, messages, **kwargs) -> LlmReply:
        left = self.remaining()
        if left <= 0.05:
            raise LlmUnavailable("The model is taking too long right now.")
        kwargs["timeout"] = min(kwargs.get("timeout") or left, left)
        return self.inner.chat(messages, **kwargs)


_client: LlmClient | None = None


def get_client() -> LlmClient:
    global _client
    if _client is None:
        _client = LlmClient(settings.llm_base_url, settings.llm_model, settings.llm_api_key,
                            timeout=settings.llm_timeout_seconds, on_call=record_call)
    return _client


def set_client(client: LlmClient | None) -> None:
    """Swap the client (tests); None goes back to the configured one."""
    global _client
    _client = client
