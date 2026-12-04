#!/usr/bin/env python
"""Check that gpt-oss-120b on AWS Bedrock answers, and what it can do.

Runs a handful of small calls (a few rupees in total) and prints PASS / FAIL
for each, with the time taken:

    1. models     : does the key work, and can it see the model?
    2. chat       : one plain question, one answer
    3. reasoning  : the "think less / think more" setting (low)
    4. stream     : answer arrives word by word; time to first word
    5. tool_call  : the model asks to call one of our tools, then uses its result
    6. json       : JSON replies: which settings give clean JSON (WARN if only
                    after removing ``` fences)

Settings come from environment variables or platform/backend/.env:

    PLATFORM_LLM_BASE_URL  default https://bedrock-mantle.ap-south-1.api.aws/v1
    PLATFORM_LLM_MODEL     default openai.gpt-oss-120b
    PLATFORM_LLM_API_KEY   the Bedrock API key (AWS_BEARER_TOKEN_BEDROCK also read)

Usage:
    python check_llm.py                   # all checks, Mantle endpoint, Mumbai
    python check_llm.py --classic         # the older bedrock-runtime endpoint
    python check_llm.py --only chat,tool_call
    python check_llm.py --region us-east-1

Each check also prints its tokens and cost, and a total at the end. Prices are
AWS's Mumbai Standard-tier prices (USD per 1M tokens, checked 2026-11-23) for
the models in PRICES below; for any other model pass --price-in/--price-out.

    python check_llm.py --model nvidia.nemotron-super-3-120b
    python check_llm.py --usd-inr 87.5

The key is never printed.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from pathlib import Path

import requests

BACKEND_DIR = Path(__file__).resolve().parent

MANTLE_URL = "https://bedrock-mantle.{region}.api.aws/v1"
MANTLE_MODEL = "openai.gpt-oss-120b"
CLASSIC_URL = "https://bedrock-runtime.{region}.amazonaws.com/openai/v1"
CLASSIC_MODEL = "openai.gpt-oss-120b-1:0"

ALL_CHECKS = ["models", "chat", "reasoning", "stream", "tool_call", "json"]

# USD per 1M tokens (input, output), AWS Bedrock Mumbai (ap-south-1), Standard
# tier, from AWS's official price list on 2026-11-23. Same on both endpoints.
PRICES = {
    "openai.gpt-oss-120b": (0.18, 0.71),
    "openai.gpt-oss-20b": (0.08, 0.35),
    "nvidia.nemotron-super-3-120b": (0.18, 0.78),
    "nvidia.nemotron-nano-3-30b": (0.07, 0.28),
    "mistral.mistral-large-3-675b-instruct": (0.59, 1.76),
}
DEFAULT_USD_INR = 88.0


def price_for(model: str) -> tuple[float, float] | None:
    return PRICES.get(model) or PRICES.get(model.removesuffix("-1:0"))


# ---------------------------------------------------------------- settings

def read_dotenv(path: Path) -> dict[str, str]:
    """Plain KEY=VALUE lines; comments and blank lines skipped."""
    values: dict[str, str] = {}
    if not path.exists():
        return values
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        values[key.strip()] = value.strip().strip('"').strip("'")
    return values


def setting(name: str, dotenv: dict[str, str], default: str | None = None) -> str | None:
    return os.environ.get(name) or dotenv.get(name) or default


# ---------------------------------------------------------------- helpers

class Client:
    def __init__(self, base_url: str, model: str, key: str, timeout: float):
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.timeout = timeout
        self.tokens_in = 0     # running totals across all calls
        self.tokens_out = 0
        self.calls_without_usage = 0
        self.session = requests.Session()
        self.session.headers.update({
            "Authorization": f"Bearer {key}",
            "Content-Type": "application/json",
        })

    def chat(self, messages: list[dict], **extra) -> requests.Response:
        body = {"model": self.model, "messages": messages, "max_tokens": 1024, **extra}
        if extra.get("stream"):
            body["stream_options"] = {"include_usage": True}
        resp = self.session.post(f"{self.base_url}/chat/completions",
                                 json=body, timeout=self.timeout,
                                 stream=bool(extra.get("stream")))
        if not extra.get("stream") and resp.status_code == 200:
            try:
                self.add_usage(resp.json().get("usage"))
            except ValueError:
                self.calls_without_usage += 1
        return resp

    def add_usage(self, usage: dict | None) -> None:
        """Count tokens from a reply's `usage` block (thinking is part of output)."""
        if not usage:
            self.calls_without_usage += 1
            return
        self.tokens_in += int(usage.get("prompt_tokens") or 0)
        self.tokens_out += int(usage.get("completion_tokens") or 0)


def explain_http(resp: requests.Response) -> str:
    """Turn an HTTP error into a plain reason."""
    try:
        detail = resp.json()
        detail = detail.get("error", detail) if isinstance(detail, dict) else detail
        if isinstance(detail, dict):
            detail = detail.get("message") or json.dumps(detail)
    except ValueError:
        detail = resp.text[:300]
    hints = {
        400: "the request was refused as invalid (often: this setting isn't supported)",
        401: "the key was not accepted (wrong, expired, or copied with a missing part)",
        403: "the key works but isn't allowed to use this model or region",
        404: "wrong address or model name for this endpoint",
        429: "too many requests / quota reached; wait and retry",
    }
    hint = hints.get(resp.status_code, "server error" if resp.status_code >= 500 else "")
    return f"HTTP {resp.status_code}: {hint}. AWS said: {str(detail)[:300]}"


def message_of(data: dict) -> dict:
    return (data.get("choices") or [{}])[0].get("message") or {}


class Fail(Exception):
    pass


def ok_json(resp: requests.Response) -> dict:
    if resp.status_code != 200:
        raise Fail(explain_http(resp))
    try:
        return resp.json()
    except ValueError:
        raise Fail(f"reply was not JSON: {resp.text[:200]}")


# ---------------------------------------------------------------- checks

def check_models(c: Client) -> str:
    resp = c.session.get(f"{c.base_url}/models", timeout=c.timeout)
    if resp.status_code == 404:
        return "SKIP: this endpoint has no model list (not a problem)"
    data = ok_json(resp)
    ids = [m.get("id") for m in data.get("data", []) if isinstance(m, dict)]
    gpt = sorted(i for i in ids if i and "gpt-oss" in i)
    if c.model in ids:
        return f"key works; {len(ids)} models visible, including {c.model}"
    if gpt:
        raise Fail(f"key works, but {c.model!r} isn't listed. gpt-oss models seen: {gpt}")
    raise Fail(f"key works, but no gpt-oss model is visible ({len(ids)} models listed). "
               "The key may be limited to other models (e.g. Claude only).")


def check_chat(c: Client) -> str:
    data = ok_json(c.chat([
        {"role": "user", "content": "What is the capital of Bihar? Answer in one word."},
    ]))
    msg = message_of(data)
    text = (msg.get("content") or "").strip()
    if not text:
        raise Fail(f"empty answer (finish_reason={data['choices'][0].get('finish_reason')}); "
                   "the model may have spent all tokens thinking")
    note = " (Patna, correct)" if "patna" in text.lower() else " (expected Patna)"
    return f"answer: {text[:80]!r}{note}"


def check_reasoning(c: Client) -> str:
    data = ok_json(c.chat(
        [{"role": "user", "content": "Is 91 a prime number? Answer yes or no, then one reason."}],
        reasoning_effort="low",
    ))
    msg = message_of(data)
    text = (msg.get("content") or "").strip()
    thinking = msg.get("reasoning_content") or msg.get("reasoning") or ""
    shown = f"; its thinking is returned ({len(str(thinking))} chars)" if thinking else ""
    return f"reasoning_effort=low accepted; answer: {text[:80]!r}{shown}"


def check_stream(c: Client) -> str:
    start = time.monotonic()
    resp = c.chat([{"role": "user", "content": "Count from 1 to 10 in words, comma separated."}],
                  stream=True)
    if resp.status_code != 200:
        raise Fail(explain_http(resp))
    first_word_at = None
    first_any_at = None
    usage = None
    parts: list[str] = []
    for raw in resp.iter_lines(decode_unicode=True):
        if not raw or not raw.startswith("data:"):
            continue
        payload = raw[5:].strip()
        if payload == "[DONE]":
            break
        try:
            chunk = json.loads(payload)
        except ValueError:
            continue
        if chunk.get("usage"):
            usage = chunk["usage"]
        delta = (chunk.get("choices") or [{}])[0].get("delta") or {}
        if first_any_at is None and (delta.get("content") or delta.get("reasoning_content")
                                     or delta.get("reasoning")):
            first_any_at = time.monotonic() - start
        if delta.get("content"):
            if first_word_at is None:
                first_word_at = time.monotonic() - start
            parts.append(delta["content"])
    total = time.monotonic() - start
    c.add_usage(usage)
    text = "".join(parts).strip()
    if not text:
        raise Fail("stream ended with no answer text")
    thinking = (f"first sign of life {first_any_at:.1f}s, "
                if first_any_at is not None and first_any_at < (first_word_at or total) else "")
    return f"{thinking}first answer word {first_word_at:.1f}s, done {total:.1f}s; {text[:60]!r}"


KPI_TOOL = {
    "type": "function",
    "function": {
        "name": "get_kpi_value",
        "description": "Look up a KPI value for a state from the dashboard database.",
        "parameters": {
            "type": "object",
            "properties": {
                "kpi": {"type": "string", "description": "KPI name, e.g. institutional_delivery_pct"},
                "state": {"type": "string", "description": "Indian state name"},
                "year": {"type": "string", "description": "Financial year, e.g. 2024-25"},
            },
            "required": ["kpi", "state"],
        },
    },
}
FAKE_VALUE = 87.3  # made-up value the "database" returns; the answer must repeat it


def check_tool_call(c: Client) -> str:
    messages = [
        {"role": "system", "content": "You answer questions about a health dashboard. "
                                      "Never guess numbers; always use the tools."},
        {"role": "user", "content": "What was the institutional delivery percentage in Bihar in 2024-25?"},
    ]
    data = ok_json(c.chat(messages, tools=[KPI_TOOL], tool_choice="auto"))
    msg = message_of(data)
    calls = msg.get("tool_calls") or []
    if not calls:
        raise Fail(f"model answered without calling the tool: {(msg.get('content') or '')[:120]!r}")
    call = calls[0]
    fn = call.get("function") or {}
    try:
        args = json.loads(fn.get("arguments") or "{}")
    except ValueError:
        raise Fail(f"tool arguments were not valid JSON: {fn.get('arguments')!r}")
    if fn.get("name") != "get_kpi_value" or "state" not in args:
        raise Fail(f"unexpected tool call: {fn.get('name')} {args}")

    # Round 2: hand back the "database" result and check the answer uses it.
    messages.append({"role": "assistant", "content": msg.get("content") or "",
                     "tool_calls": calls})
    messages.append({"role": "tool", "tool_call_id": call.get("id"),
                     "content": json.dumps({"kpi": args.get("kpi"), "state": args.get("state"),
                                            "year": args.get("year"), "value": FAKE_VALUE,
                                            "unit": "%"})})
    data2 = ok_json(c.chat(messages, tools=[KPI_TOOL]))
    answer = (message_of(data2).get("content") or "").strip()
    if str(FAKE_VALUE) not in answer:
        raise Fail(f"called the tool with {args}, but the final answer didn't use "
                   f"the returned value {FAKE_VALUE}: {answer[:120]!r}")
    return f"called get_kpi_value({args}), then answered with the tool's value: {answer[:80]!r}"


SURVEY_SCHEMA = {
    "type": "object",
    "properties": {
        "state": {"type": "string"},
        "districts": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["state", "districts"],
    "additionalProperties": False,
}


FENCE = re.compile(r"^```[a-zA-Z]*\s*(.*?)\s*```$", re.S)

JSON_MODES = [
    ("strict schema", {"type": "json_schema",
                       "json_schema": {"name": "state_districts", "schema": SURVEY_SCHEMA,
                                       "strict": True}}),
    ("json_object", {"type": "json_object"}),
    ("no setting", None),
]


def parse_json_reply(text: str) -> tuple[dict | None, str]:
    """Return (parsed, how): 'clean', 'after removing ``` fences', or (None, reason)."""
    try:
        return json.loads(text), "clean"
    except ValueError:
        pass
    m = FENCE.match(text)
    if m:
        try:
            return json.loads(m.group(1)), "wrapped in ``` fences"
        except ValueError:
            pass
    return None, "not JSON"


def check_json(c: Client) -> str:
    """Try each JSON setting; report which ones come back as clean JSON.

    Passes if at least one way gives usable JSON (clean, or after removing
    markdown fences), because our client can always validate and clean up.
    """
    messages = [{"role": "system", "content": "Reply with JSON only, no markdown."},
                {"role": "user",
                 "content": "Give the state Goa and its districts as JSON with keys "
                            "'state' and 'districts'."}]
    results, usable = [], False
    for label, fmt in JSON_MODES:
        extra = {"response_format": fmt} if fmt else {}
        resp = c.chat(messages, **extra)
        if resp.status_code == 400:
            results.append(f"{label}: refused")
            continue
        data = ok_json(resp)
        text = (message_of(data).get("content") or "").strip()
        parsed, how = parse_json_reply(text)
        if parsed is None or not isinstance(parsed, dict) \
                or not {"state", "districts"} <= parsed.keys():
            results.append(f"{label}: unusable ({text[:40]!r})")
            continue
        usable = True
        results.append(f"{label}: {how}")
    summary = "; ".join(results)
    if not usable:
        raise Fail(summary)
    if not any(r.endswith(": clean") for r in results):
        return f"WARN: usable only after cleanup. {summary}"
    return summary


CHECKS = {
    "models": check_models,
    "chat": check_chat,
    "reasoning": check_reasoning,
    "stream": check_stream,
    "tool_call": check_tool_call,
    "json": check_json,
}


# ---------------------------------------------------------------- main

def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--classic", action="store_true",
                    help="use the older bedrock-runtime endpoint instead of Mantle")
    ap.add_argument("--region", help="AWS region (default: Mumbai, ap-south-1); "
                                     "overrides the address in .env")
    ap.add_argument("--base-url", help="override the endpoint address")
    ap.add_argument("--model", help="override the model id")
    ap.add_argument("--only", help=f"comma-separated subset of: {','.join(ALL_CHECKS)}")
    ap.add_argument("--timeout", type=float, default=120.0, help="seconds per call")
    ap.add_argument("--price-in", type=float, help="USD per 1M input tokens (overrides PRICES)")
    ap.add_argument("--price-out", type=float, help="USD per 1M output tokens (overrides PRICES)")
    ap.add_argument("--usd-inr", type=float, default=DEFAULT_USD_INR,
                    help=f"rupees per dollar for the ₹ figures (default {DEFAULT_USD_INR:g})")
    args = ap.parse_args()

    dotenv = read_dotenv(BACKEND_DIR / ".env")
    key = setting("PLATFORM_LLM_API_KEY", dotenv) or setting("AWS_BEARER_TOKEN_BEDROCK", dotenv)
    if not key:
        print("No API key found. Put PLATFORM_LLM_API_KEY=<key> in platform/backend/.env "
              "(or set it as an environment variable) and run again.")
        return 2

    region = args.region or "ap-south-1"
    if args.classic:
        base_url = args.base_url or CLASSIC_URL.format(region=region)
        model = args.model or CLASSIC_MODEL
    else:
        default_url = MANTLE_URL.format(region=region)
        if args.base_url:
            base_url = args.base_url
        elif args.region:  # an explicit region wins over the address in .env
            base_url = default_url
        else:
            base_url = setting("PLATFORM_LLM_BASE_URL", dotenv, default_url)
        model = args.model or setting("PLATFORM_LLM_MODEL", dotenv, MANTLE_MODEL)

    wanted = args.only.split(",") if args.only else ALL_CHECKS
    unknown = [w for w in wanted if w not in CHECKS]
    if unknown:
        print(f"Unknown check(s): {unknown}. Choose from {ALL_CHECKS}.")
        return 2

    known = price_for(model) or (None, None)
    price_in = args.price_in if args.price_in is not None else known[0]
    price_out = args.price_out if args.price_out is not None else known[1]
    priced = price_in is not None and price_out is not None

    def cost_usd(t_in: int, t_out: int) -> float:
        return (t_in * price_in + t_out * price_out) / 1_000_000

    print(f"Endpoint : {base_url}")
    print(f"Model    : {model}")
    print(f"Key      : {key[:4]}…{key[-4:]} ({len(key)} chars)")
    if priced:
        print(f"Price    : ${price_in:g} in / ${price_out:g} out per 1M tokens "
              f"(₹{price_in * args.usd_inr:.2f} / ₹{price_out * args.usd_inr:.2f}), "
              f"₹{args.usd_inr:g} per $")
    else:
        print("Price    : unknown for this model; pass --price-in and --price-out "
              "to see costs")
    print()

    client = Client(base_url, model, key, args.timeout)
    failed, warned = [], []
    for name in wanted:
        start = time.monotonic()
        before = (client.tokens_in, client.tokens_out)
        try:
            result = CHECKS[name](client)
            status = next((s for s in ("SKIP", "WARN") if result.startswith(s)), "PASS")
            result = result.removeprefix(f"{status}: ")
        except Fail as exc:
            status, result = "FAIL", str(exc)
        except requests.exceptions.SSLError as exc:
            status, result = "FAIL", f"certificate problem talking to AWS: {exc}"
        except requests.exceptions.ConnectionError:
            status, result = "FAIL", ("could not reach the endpoint. Check the address and region; "
                                      "this endpoint may not exist in this region")
        except requests.exceptions.Timeout:
            status, result = "FAIL", f"no reply within {args.timeout:.0f}s"
        took = time.monotonic() - start
        if status == "FAIL":
            failed.append(name)
        elif status == "WARN":
            warned.append(name)
        t_in = client.tokens_in - before[0]
        t_out = client.tokens_out - before[1]
        spend = ""
        if t_in or t_out:
            spend = f"  [{t_in} in / {t_out} out"
            if priced:
                usd = cost_usd(t_in, t_out)
                spend += f" = ${usd:.6f} ≈ ₹{usd * args.usd_inr:.4f}"
            spend += "]"
        print(f"[{status}] {name:<10} {took:5.1f}s  {result}{spend}")

    print()
    total_in, total_out = client.tokens_in, client.tokens_out
    if total_in or total_out:
        line = f"Tokens   : {total_in} in, {total_out} out (thinking counts as output)"
        if priced:
            usd = cost_usd(total_in, total_out)
            line += f"\nCost     : ${usd:.6f} ≈ ₹{usd * args.usd_inr:.4f} for this run (plus 18% GST)"
        print(line)
        if client.calls_without_usage:
            print(f"           ({client.calls_without_usage} call(s) didn't report tokens; "
                  "the real cost is a little higher)")
        print()
    if not failed and warned:
        print(f"Usable, with warnings on: {', '.join(warned)}.")
        return 0
    if not failed:
        print("All checks passed: the model is reachable and usable from this project.")
        return 0
    print(f"{len(failed)} check(s) failed: {', '.join(failed)}.")
    return 1


if __name__ == "__main__":
    sys.exit(main())
