"""How to ask a data feed again: its address, method, body, safe headers, any
anonymous token step before it, and (once verified) the state it can drill into.

Learned during a Search from the requests the browser recorded. A token's value
is used only in memory to find which earlier reply carried it; templates store
where the token comes from, never the token.
"""
import json
from dataclasses import dataclass
from typing import Literal
from urllib.parse import parse_qsl, urlsplit

from pydantic import BaseModel

TOKEN_MARK = "<token>"
STATE_KEYS = ("state_code", "statecode", "state_id", "stateid", "st_code", "state")
_KEEP = {"content-type", "accept", "origin", "referer"}
_DROP_PREFIXES = ("x-amz-", "x-forwarded-", "x-real-ip", "x-client-ip")


def safe_headers(headers: dict) -> dict[str, str]:
    """The request headers a template may keep: content type, accept, origin,
    referer, the site's own `x-*` headers, and `authorization` masked."""
    out: dict[str, str] = {}
    for name, value in (headers or {}).items():
        key = name.lower()
        if key == "authorization":
            out[key] = ("Bearer " if str(value).startswith("Bearer ") else "") + TOKEN_MARK
        elif key in _KEEP or (key.startswith("x-") and not key.startswith(_DROP_PREFIXES)):
            out[key] = value
    return out


@dataclass
class RecordedCall:
    """One request the page made while the browser had it open (kept in memory)."""
    url: str
    method: str
    body: str | None
    status: int
    headers: dict          # already safe_headers()
    text_head: str         # first 4 KB of the reply, for finding a token
    real_auth: str | None  # the real authorization value, in memory only


class TokenStep(BaseModel):
    url: str
    method: str
    body: str | None = None
    headers: dict = {}
    where: str  # "whole" (the reply is the token) or a JSON path like "$.data.token"
    header: str = "authorization"
    prefix: str = ""


class StateParam(BaseModel):
    where: Literal["body", "query"]
    key: str
    values: list[tuple[str, str]] = []  # (code, state name)


class FeedTemplate(BaseModel):
    url: str
    method: str = "GET"
    body: str | None = None
    headers: dict = {}
    path: str = "$"
    token: TokenStep | None = None
    state_param: StateParam | None = None
    replay: Literal["http", "browser"] = "http"


def state_key(body: str | None, url: str) -> tuple[str, str] | None:
    """("body"|"query", key) for the first key that names a state code."""
    try:
        data = json.loads(body) if body else None
    except ValueError:
        data = None
    if isinstance(data, dict):
        for key in data:
            if key.lower() in STATE_KEYS:
                return "body", key
    for key, _ in parse_qsl(urlsplit(url).query, keep_blank_values=True):
        if key.lower() in STATE_KEYS:
            return "query", key
    return None


def _json_path(data, value: str, path: str = "$") -> str | None:
    if isinstance(data, dict):
        for k, v in data.items():
            hit = _json_path(v, value, f"{path}.{k}")
            if hit:
                return hit
    elif isinstance(data, list):
        for i, v in enumerate(data):
            hit = _json_path(v, value, f"{path}[{i}]")
            if hit:
                return hit
    elif isinstance(data, str) and data == value:
        return path
    return None


def _token_step(calls: list[RecordedCall], upto: int, auth: str) -> TokenStep | None:
    prefix = "Bearer " if auth.startswith("Bearer ") else ""
    value = auth[len(prefix):]
    if not value or value in ("null", "undefined"):
        return None
    for call in reversed(calls[:upto]):
        if call.status != 200 or value not in call.text_head:
            continue
        if call.text_head.strip().strip('"') == value:
            where = "whole"
        else:
            try:
                where = _json_path(json.loads(call.text_head), value)
            except ValueError:
                where = None
            if where is None:
                continue
        return TokenStep(url=call.url, method=call.method, body=call.body,
                         headers=call.headers, where=where, prefix=prefix)
    return None


def learn(locator: dict, calls: list[RecordedCall]) -> FeedTemplate:
    """The template for one feed table, from its locator and the recorded calls."""
    request = locator.get("request") or {}
    method = (request.get("method") or "GET").upper()
    body = request.get("body")
    headers = dict(request.get("headers") or {})
    template = FeedTemplate(url=locator["feed_url"], method=method, body=body,
                            headers={k: v for k, v in headers.items() if k != "authorization"},
                            path=locator.get("path") or "$")
    if "authorization" not in headers:
        return template
    # The successful call for this feed holds the real token (in memory only).
    index = next((i for i, c in enumerate(calls)
                  if c.url == template.url and c.method == method and c.body == body
                  and c.status == 200 and c.real_auth), None)
    step = _token_step(calls, index, calls[index].real_auth) if index is not None else None
    if step is None:
        return template.model_copy(update={"replay": "browser"})
    return template.model_copy(update={"token": step})
