"""Bedrock chat client and JSON helper (Plan 2, Task 1). No real model is called."""
import json

import pytest
from pydantic import BaseModel
from werkzeug import Response

from app.llm.client import FakeLlm, LlmClient, LlmReply, LlmUnavailable
from app.llm.jsonreply import json_reply

TOOL = {"type": "function", "function": {"name": "get_kpi", "description": "x",
                                         "parameters": {"type": "object", "properties": {}}}}


def _ok(message, usage=None):
    return {"choices": [{"message": message}],
            "usage": usage or {"prompt_tokens": 11, "completion_tokens": 7}}


def _client(httpserver, **kw):
    calls = []
    client = LlmClient(base_url=httpserver.url_for("/v1"), model="openai.gpt-oss-120b",
                       api_key="test-key", timeout=5, retry_wait=0,
                       on_call=lambda *a: calls.append(a), **kw)
    return client, calls


def test_chat_sends_reasoning_and_tools(httpserver):
    httpserver.expect_request("/v1/chat/completions", method="POST").respond_with_json(
        _ok({"role": "assistant", "content": "hello"}))
    client, calls = _client(httpserver)
    reply = client.chat([{"role": "user", "content": "hi"}], tools=[TOOL], purpose="test")
    request, _ = httpserver.log[0]
    sent = json.loads(request.data)
    assert sent["reasoning_effort"] == "low" and sent["tools"] == [TOOL]
    assert sent["model"] == "openai.gpt-oss-120b" and "response_format" not in sent
    assert request.headers["Authorization"] == "Bearer test-key"
    assert reply.content == "hello" and reply.tool_calls == []
    assert (reply.input_tokens, reply.output_tokens) == (11, 7)
    assert calls[0][0] == "test" and calls[0][-1] is True


def test_tool_calls_parsed_and_bad_json_arguments_kept_raw(httpserver):
    httpserver.expect_request("/v1/chat/completions").respond_with_json(_ok({
        "role": "assistant", "content": None, "tool_calls": [
            {"id": "c1", "type": "function",
             "function": {"name": "get_kpi", "arguments": "{\"state\": \"Bihar\"}"}},
            {"id": "c2", "type": "function",
             "function": {"name": "get_kpi", "arguments": "{state: Bihar"}}]}))
    client, _ = _client(httpserver)
    reply = client.chat([{"role": "user", "content": "q"}], tools=[TOOL], purpose="test")
    assert reply.content == ""
    assert reply.tool_calls[0].arguments == {"state": "Bihar"}
    assert reply.tool_calls[1].arguments is None
    assert reply.tool_calls[1].raw_arguments == "{state: Bihar"


def test_retry_once_on_503_then_unavailable(httpserver):
    httpserver.expect_request("/v1/chat/completions").respond_with_response(
        Response("busy", status=503))
    client, calls = _client(httpserver)
    with pytest.raises(LlmUnavailable):
        client.chat([{"role": "user", "content": "q"}], purpose="test")
    assert len(httpserver.log) == 2
    assert calls[-1][-1] is False


def test_retry_once_on_429_then_ok(httpserver):
    httpserver.expect_ordered_request("/v1/chat/completions").respond_with_response(
        Response("slow down", status=429))
    httpserver.expect_ordered_request("/v1/chat/completions").respond_with_json(
        _ok({"role": "assistant", "content": "fine"}))
    client, _ = _client(httpserver)
    assert client.chat([{"role": "user", "content": "q"}], purpose="t").content == "fine"


def test_missing_key_unavailable(httpserver):
    client = LlmClient(base_url=httpserver.url_for("/v1"), model="m", api_key=None, timeout=5)
    with pytest.raises(LlmUnavailable, match="key"):
        client.chat([{"role": "user", "content": "q"}], purpose="test")
    assert httpserver.log == []


def test_unreachable_is_unavailable():
    client = LlmClient(base_url="http://127.0.0.1:9/v1", model="m", api_key="k", timeout=1,
                       retry_wait=0)
    with pytest.raises(LlmUnavailable):
        client.chat([{"role": "user", "content": "q"}], purpose="test")


class Facts(BaseModel):
    summary: str
    count: int


def test_json_reply_strips_fences():
    fake = FakeLlm([LlmReply(content='```json\n{"summary": "ok", "count": 2}\n```')])
    result = json_reply(fake, [{"role": "user", "content": "q"}], Facts, purpose="t")
    assert result == Facts(summary="ok", count=2)
    assert "Reply with JSON only" in fake.calls[0][-1]["content"]


def test_json_reply_retries_once_then_raises():
    fake = FakeLlm([LlmReply(content="not json"), LlmReply(content='{"summary": "x"}')])
    with pytest.raises(ValueError):
        json_reply(fake, [{"role": "user", "content": "q"}], Facts, purpose="t")
    assert len(fake.calls) == 2
    assert "did not match the schema" in fake.calls[1][-1]["content"]  # the error went back


def test_json_reply_second_try_succeeds():
    fake = FakeLlm([LlmReply(content="{bad"), LlmReply(content='{"summary": "x", "count": 1}')])
    assert json_reply(fake, [{"role": "user", "content": "q"}], Facts, purpose="t").count == 1


def test_fake_llm_accepts_callables_and_records():
    fake = FakeLlm([lambda messages: LlmReply(content=f"echo {len(messages)}")])
    assert fake.chat([{"role": "user", "content": "a"}], purpose="t").content == "echo 1"
    with pytest.raises(AssertionError):
        fake.chat([], purpose="t")


def test_no_retry_when_the_budget_has_no_room(httpserver):
    httpserver.expect_request("/v1/chat/completions").respond_with_response(
        Response("busy", status=503))
    client = LlmClient(base_url=httpserver.url_for("/v1"), model="m", api_key="k", timeout=60,
                       retry_wait=2.0)
    with pytest.raises(LlmUnavailable):
        client.chat([{"role": "user", "content": "q"}], purpose="t", timeout=1.0)
    assert len(httpserver.log) == 1


def test_requests_go_through_the_openai_sdk(httpserver):
    httpserver.expect_request("/v1/chat/completions", method="POST").respond_with_json(
        _ok({"role": "assistant", "content": "hello"}))
    client, _ = _client(httpserver)
    client.chat([{"role": "user", "content": "hi"}], purpose="test")
    request, _ = httpserver.log[0]
    assert request.headers["User-Agent"].startswith("OpenAI/Python")
    assert "response_format" not in json.loads(request.data)


@pytest.mark.parametrize("body, content_type", [
    ("<html>gateway</html>", "text/html"),
    ('{"choices": [', "application/json"),
    ('{"choices": [{"message": null}]}', "application/json"),
])
def test_unreadable_200_reply_is_unavailable_and_recorded(httpserver, body, content_type):
    httpserver.expect_request("/v1/chat/completions").respond_with_response(
        Response(body, status=200, content_type=content_type))
    client, calls = _client(httpserver)
    with pytest.raises(LlmUnavailable, match="unreadable"):
        client.chat([{"role": "user", "content": "q"}], purpose="test")
    assert len(httpserver.log) == 1  # not retried
    assert calls[-1][-1] is False
