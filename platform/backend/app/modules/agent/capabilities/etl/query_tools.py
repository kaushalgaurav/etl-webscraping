"""Query mode's data tools: describe_data (what the survey has) and run_query (answer it).

Used instead of list_columns / find_indicator / aggregate when
PLATFORM_AGENT_DATA_TOOLS=query. The model writes one read-only SELECT; the code checks
it for the known traps (`query/checks.py`) and runs it over the survey's view only
(`query/engine.py`, `query/view.py`). Every number the model may use comes from here.
"""
import difflib
import re

from sqlalchemy.orm import Session

from app.modules.agent.capabilities.etl import query_prompt
from app.modules.agent.capability import Tool, ToolError
from app.modules.agent.query import checks, engine
from app.modules.agent.query.view import SurveyView, get_view
from app.modules.agent.scope import AgentScope

FIGURE_LIMIT = 40
MAX_COLUMNS = 30
_WORD = re.compile(r"[a-z0-9]+")


def _view(db: Session, scope: AgentScope) -> SurveyView:
    from app.modules.dashboard_report.summary import SummaryError
    try:
        return get_view(db, scope.survey_id)
    except SummaryError as exc:
        raise ToolError(str(exc))


def _figure_out(f) -> dict:
    out = {"name": f.name, "table": f.table, "label": f.label, "unit": f.unit, "kind": f.kind,
           "combine": f.combine, "years": f.years}
    if f.flag_column:
        out["flag_column"] = f.flag_column
    if f.caution:
        out["caution"] = f.caution
    return out


def _matches(view: SurveyView, text: str) -> list:
    """Figures matching `text`: those holding every word first, then those holding some, most
    words first (2026-12-09: "Measles vaccine" hid "Number of Infants given Measles"). Words are
    compared on stems ('literacy' finds 'literate') against the label, the name, the definition and
    the data's original column id (`pct_csec_pvt_hmis`); an exact column id or name comes first."""
    wanted = text.strip().lower()
    stems = [w[:5] for w in _WORD.findall(wanted)]
    if not stems:
        return list(view.figures)

    def hay(f):
        return f"{f.label} {f.name} {f.definition} {f.column}".lower()
    scored = []
    for i, f in enumerate(view.figures):
        h = hay(f)
        hits = sum(s in h for s in stems)
        if hits:
            exact_id = wanted in (str(f.column).lower(), f.name.lower())
            scored.append((not exact_id, -hits, i, f))
    return [f for *_, f in sorted(scored, key=lambda t: t[:3])]


def describe_data(db: Session, scope: AgentScope, args: dict) -> dict:
    view = _view(db, scope)
    text = str(args.get("text") or "").strip()
    found = _matches(view, text)
    descriptions = {"uploads": "figures from uploaded files"}
    tables = [{"name": name, "rows": int(len(frame)), "columns": int(len(frame.columns)),
               **({"description": descriptions[name]} if name in descriptions else {})}
              for name, frame in view.tables.items()]
    out = {"summary": f"Survey data: {len(view.figures)} figures"
                      + (f"; {len(found)} match '{text}'" if text else ""),
           "tables": tables, "hmis_periods": view.hmis_periods,
           "states": int(view.tables["places"]["state"].nunique()) if "places" in view.tables else 0,
           "figures": [_figure_out(f) for f in found[:FIGURE_LIMIT]],
           "not_an_answer": True}   # what the data holds, never shown as an answer
    if len(found) > FIGURE_LIMIT:
        out["more"] = f"{len(found) - FIGURE_LIMIT} more; narrow with text"
    if missing := query_prompt.not_in_survey(view):
        out["not_in_survey"] = missing
    return out


def _place_names(view: SurveyView) -> list[str]:
    names = set()
    for frame in view.tables.values():
        for column in ("state", "district"):
            if column in frame.columns:
                names |= {str(v) for v in frame[column].dropna().unique()}
    return sorted(names)


def _compared_places(sql: str) -> list[str]:
    tree = engine.parse(sql)
    out = []
    for node in engine.nodes(tree):
        sides = [node.get("left") or {}, node.get("right") or {}] if "left" in node else \
            list(node.get("children") or []) if node.get("class") == "OPERATOR" else []
        names = [str(s["column_names"][-1]).lower() for s in sides
                 if isinstance(s, dict) and s.get("class") == "COLUMN_REF" and s.get("column_names")]
        if names and names[0] in ("state", "district"):
            out += [str(s["value"]["value"]) for s in sides if isinstance(s, dict) and s.get("class") == "CONSTANT"
                    and isinstance(s.get("value"), dict) and s["value"].get("value") is not None]
    return out


_CONDITION = re.compile(r"[<>]|\bHAVING\b|\bBETWEEN\b", re.IGNORECASE)


def _empty_note(view: SurveyView, sql: str) -> str:
    if _CONDITION.search(sql):
        # 2026-12-09: "no district far from the typical one" was told as "no district data"
        return ("No rows met the query's conditions. That is not missing data: it is the answer to the "
                "condition (e.g. no place above that level). Say it that way; if unsure the figure has "
                "values, query it without the condition.")
    note = "No data for this: the query returned nothing (the figure has no value for that place or period)."
    hints = []
    known = _place_names(view)
    for wanted in _compared_places(sql):
        if wanted not in known:
            close = difflib.get_close_matches(wanted, known, n=3, cutoff=0.6) or \
                [k for k in known if k.lower() == wanted.lower()]
            if close:
                hints.append(f"'{wanted}' is not a name in the data; close: {', '.join(close)}")
    return note + (" " + "; ".join(hints) + "." if hints else "")


def run_query(db: Session, scope: AgentScope, args: dict) -> dict:
    sql = str(args.get("sql") or "").strip()
    explain = str(args.get("explain") or "").strip().rstrip(".")
    if not sql or not explain:
        raise ToolError("Give both `sql` (one SELECT) and `explain` (one plain sentence of the method).")
    view = _view(db, scope)
    try:
        checks.check(view, sql)
        cautions = checks.notes(view, sql)
        used = [f.label for f in checks.figures_read(view, sql)]
        result = engine.run(view.tables, sql)
    except engine.QueryRefused as exc:
        raise ToolError(str(exc))
    if len(result.columns) > MAX_COLUMNS:
        raise ToolError(f"The result has {len(result.columns)} columns: pick the columns you need "
                        f"(no SELECT *). {engine.FIND_NAMES}")
    rows = [r for r in result.rows if any(v is not None for v in r.values())]
    out = {"summary": explain, "method": {"explain": explain, "sql": sql}, "columns": result.columns,
           "rows": rows[:engine.MAX_MODEL_ROWS], "total_rows": result.total_rows,
           "truncated": result.truncated or len(rows) > engine.MAX_MODEL_ROWS}
    cautions += (checks.small_bases(view, sql, out["rows"]) + checks.flagged_inside(view, sql, out["rows"])
                 + checks.listed_districts(view, sql, out["rows"]))
    if words := checks.wording(view, sql):
        out["wording"] = words  # for the model only, never a caution the answer must say
    if used:
        out["figures_used"] = used  # the answer check compares them with the question
    if cautions:
        out["cautions"] = cautions  # the answer must say these (checked before it is sent)
    if not rows:
        out["rows"] = []
        out["note"] = _empty_note(view, sql)
    elif out["truncated"]:
        out["note"] = (f"Showing {len(out['rows'])} of {result.total_rows} rows; aggregate or add "
                       "ORDER BY … LIMIT for a ranking.")
    return out


DESCRIBE_DATA = Tool(
    "describe_data",
    "What this survey's data holds: the tables (places, hmis, web, uploads, state_figures), HMIS periods, and "
    "the figures matching `text` with their column name, table, unit and how they combine across "
    "places. Call it before writing a query.",
    {"type": "object", "properties": {"text": {"type": "string", "description": "Words the figure's "
                                               "name contains, e.g. 'home deliveries'."}}},
    describe_data)
RUN_QUERY = Tool(
    "run_query",
    "Answer a data question with one read-only SQL SELECT (DuckDB) over this survey's tables. Returns "
    "up to 50 rows and the total. Refused with a fix when it would give a wrong answer (averaging a "
    "rate, adding HMIS periods, ranking flagged values, summing a live feed's districts).",
    {"type": "object", "required": ["sql", "explain"], "properties": {
        "sql": {"type": "string"},
        "explain": {"type": "string", "description": "One plain sentence: which figure, places, "
                                                     "period, and how it is combined."}}},
    run_query)
QUERY_TOOLS = (DESCRIBE_DATA, RUN_QUERY)
