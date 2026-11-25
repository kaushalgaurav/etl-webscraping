"""Get a JSON answer that fits a Pydantic model, without `response_format`."""
import json
import re
from typing import TypeVar

from pydantic import BaseModel, ValidationError

from app.llm.client import LlmClient, Reasoning

T = TypeVar("T", bound=BaseModel)
_FENCE = re.compile(r"^\s*```(?:json)?\s*\n?(.*?)\n?\s*```\s*$", re.DOTALL)


def strip_fences(text: str) -> str:
    match = _FENCE.match(text or "")
    return match.group(1) if match else (text or "").strip()


def json_reply(client: LlmClient, messages: list[dict], model: type[T], *,
               reasoning: Reasoning = "medium", purpose: str, max_tokens: int = 4000) -> T:
    schema = json.dumps(model.model_json_schema())
    convo = list(messages) + [{"role": "user", "content":
                               f"Reply with JSON only, no markdown, matching this schema: {schema}"}]
    for attempt in range(2):
        reply = client.chat(convo, reasoning=reasoning, purpose=purpose, max_tokens=max_tokens)
        try:
            return model.model_validate_json(strip_fences(reply.content))
        except ValidationError as exc:
            if attempt == 1:
                raise ValueError(f"The model's JSON did not fit: {exc}") from exc
            convo = convo + [{"role": "assistant", "content": reply.content},
                             {"role": "user", "content":
                              f"That did not match the schema ({exc}). Reply with corrected "
                              "JSON only."}]
    raise AssertionError("unreachable")
