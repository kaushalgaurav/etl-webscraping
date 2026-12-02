"""What the number guard may check against, and the fallback answer built from data.

When the model's answer can't be trusted (numbers not in the data, no real
answer), the user gets the tool results as Markdown tables instead: every
number in them is a fact.
"""
import json

from app.modules.agent.scope import AgentScope

CUT_OFF = "I could not finish that in one go. Please ask a narrower question."
TABLE_INTRO = "Here is what the data shows:"
NOT_VERIFIED = ("I couldn't check every number in my answer against the data, so I won't show it. "
                "Please ask about a specific figure, place or period.")


def facts(results: list, past: list[dict], user_text: str,
          scope: AgentScope | None = None) -> list:
    """What numbers may come from: tool results (this turn's and earlier ones), the
    user's own words and the request's scope (the survey number). Never assistant
    text or the running summary — those were written by the model and would let an
    unchecked number vouch for itself."""
    earlier = [m.get("content") for m in past if m.get("role") == "tool"]
    return [results, earlier, user_text, {"survey_id": scope.survey_id if scope else None}]


def _cell(value) -> str:
    if isinstance(value, dict) and "value" in value:
        value = value["value"]
    if isinstance(value, (dict, list)):
        value = json.dumps(value, default=str, ensure_ascii=False)[:80]
    return "" if value is None else str(value).replace("|", "/").replace("\n", " ")


def _flat(row: dict) -> dict:
    """One level of nesting opened up: aggregate groups carry {"kpis": {id: {"value": v}}}."""
    out = {}
    for key, value in row.items():
        if isinstance(value, dict) and value and all(isinstance(v, dict) for v in value.values()):
            out.update({k: v for k, v in value.items()})
        else:
            out[key] = value
    return out


def _markdown(rows: list[dict], limit: int = 20) -> list[str]:
    rows = [_flat(r) for r in rows[:limit]]
    headers = list(dict.fromkeys(k for r in rows for k in r))
    return (["| " + " | ".join(headers) + " |", "|" + "---|" * len(headers)]
            + ["| " + " | ".join(_cell(r.get(h)) for h in headers) + " |" for r in rows])


def table(result: dict | None) -> str:
    """One read-tool result as Markdown tables: every number in it is a fact."""
    if not result:
        return f"{TABLE_INTRO}\n\n(no data)"
    parts = []
    scalars = {k: v for k, v in result.items() if not isinstance(v, (dict, list))}
    if scalars:
        parts.append("\n".join(["| field | value |", "|---|---|"]
                               + [f"| {k} | {_cell(v)} |" for k, v in scalars.items()]))
    for key, value in result.items():
        if isinstance(value, dict) and value and all(isinstance(v, dict) for v in value.values()):
            parts.append("\n".join(_markdown([{"name": k, **v} for k, v in value.items()])))
        elif isinstance(value, list) and value and all(isinstance(v, dict) for v in value):
            parts.append("\n".join(_markdown(value)))
    return f"{TABLE_INTRO}\n\n" + "\n\n".join(parts or ["(no data)"])


def tables(results: list[dict]) -> str:
    """Every read-tool result of the turn as Markdown tables, or a plain message
    when there is none."""
    # Newest first: the last lookup is usually the answer; column lists come last.
    listing = lambda r: "columns" in r and "by_source" in r  # noqa: E731
    kept = [r for r in results if r]
    if any(not listing(r) for r in kept):
        kept = [r for r in kept if not listing(r)]  # column lists only when nothing else came back
    ordered = sorted(reversed(kept), key=listing)
    shown = [table(r).removeprefix(TABLE_INTRO).strip() for r in ordered]
    if not shown:
        return NOT_VERIFIED
    return f"{TABLE_INTRO}\n\n" + "\n\n".join(shown)
