"""What the number guard may check against, and the fallback answer built from data.

When the model's answer can't be trusted (numbers not in the data, no real
answer), the user gets the tool results as Markdown tables instead: every
number in them is a fact.
"""
import json

from app.modules.agent.scope import AgentScope

CUT_OFF = "I could not finish that in one go. Please ask a narrower question."
TABLE_INTRO = "Here are the numbers I found:"
NOT_VERIFIED = ("I couldn't check every number in my answer against the data, so I won't show it. "
                "Please ask about a specific figure, place or period.")
NO_ANSWER = ("I couldn't work this out from the data, so I won't guess. Please ask about a specific "
             "figure, place or period.")


def facts(results: list, earlier: list[str], user_text: str,
          scope: AgentScope | None = None) -> list:
    """What numbers may come from: tool results (this turn's, and the lookups of the
    earlier questions still in the window), the user's own words and the request's
    scope (the survey number). Never assistant text or the running summary — those
    were written by the model and would let an unchecked number vouch for itself."""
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


def _readable(value) -> str:
    """53362799.0 -> 53,362,799; 88.28467 -> 88.3; 0.01416 -> 0.0142."""
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value != value:
        return _cell(value)
    if float(value).is_integer():
        return f"{int(value):,}"
    size = abs(value)
    return f"{value:,.0f}" if size >= 1000 else f"{value:.1f}" if size >= 10 else \
        f"{value:.2f}" if size >= 1 else f"{value:.3g}"


def _header(name: str) -> str:
    """districts_sum -> Districts sum."""
    text = str(name).replace("_", " ").strip()
    return text[:1].upper() + text[1:]


def _query_table(result: dict) -> str:
    """A query result as the user would want it: its rows only, readable headers and numbers
    (no bookkeeping like total_rows, no SQL)."""
    rows = result.get("rows") or []
    if not rows:
        return "(no data)"
    headers = list(dict.fromkeys(k for r in rows[:20] for k in r))
    lines = ["| " + " | ".join(_header(h) for h in headers) + " |", "|" + "---|" * len(headers)]
    lines += ["| " + " | ".join(_readable(r.get(h)) for h in headers) + " |" for r in rows[:20]]
    if len(rows) > 20 or result.get("truncated"):
        lines.append(f"\n(first {min(len(rows), 20)} of {result.get('total_rows') or len(rows):,})")
    return "\n".join(lines)


def table(result: dict | None) -> str:
    """One read-tool result as Markdown tables: every number in it is a fact."""
    if not result:
        return f"{TABLE_INTRO}\n\n(no data)"
    if "rows" in result and "columns" in result:  # a query's result (query mode)
        return f"{TABLE_INTRO}\n\n{_query_table(result)}"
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
    kept = [r for r in results if r and not r.get("not_an_answer")]  # e.g. a description of the data
    if not kept and any(r and r.get("not_an_answer") for r in results):
        return NO_ANSWER
    if any(not listing(r) for r in kept):
        kept = [r for r in kept if not listing(r)]  # column lists only when nothing else came back
    ordered = sorted(reversed(kept), key=listing)
    shown = [table(r).removeprefix(TABLE_INTRO).strip() for r in ordered]
    if not shown:
        return NOT_VERIFIED
    return f"{TABLE_INTRO}\n\n" + "\n\n".join(shown)
