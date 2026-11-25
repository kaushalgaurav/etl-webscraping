"""The report's one model-written part: a short summary paragraph.

The model gets the computed facts as JSON and may only restate them. If any
number in its text is not in the facts, or the model can't be reached, the
paragraph is dropped and the report keeps the code-built summary alone.
"""
import json
import logging

from app.core.config import settings
from app.llm import client as llm_client
from app.llm.guard import unsupported_numbers

log = logging.getLogger(__name__)

SYSTEM = ("Write 1–2 short paragraphs for a public-health official summarising this refresh. "
          "Use only numbers present in the facts. No advice, no speculation about causes.")


def model_summary(facts: dict) -> str | None:
    if not settings.llm_report_summary:
        return None
    messages = [{"role": "system", "content": SYSTEM},
                {"role": "user", "content": "Facts:\n" + json.dumps(facts, default=str)}]
    try:
        reply = llm_client.get_client().chat(messages, reasoning="medium",
                                             purpose="report_summary")
    except llm_client.LlmUnavailable as exc:
        log.info("report summary skipped: %s", exc)
        return None
    text = (reply.content or "").strip()
    if not text:
        return None
    bad = unsupported_numbers(text, facts)
    if bad:
        log.warning("report summary dropped: numbers not in the facts: %s", ", ".join(bad))
        return None
    return text
