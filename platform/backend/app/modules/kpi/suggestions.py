"""Suggested KPIs an admin can add (KPIs page → "Suggest indicators").

A suggestion is one figure the survey merged divided by another, times a scale. The
model (gpt-oss, `app/llm`) only picks the two figures and writes the words; this code
checks every pick and works out every value with the Dashboard's own code, so a
suggestion's number is the Dashboard's number. Up to 10 are kept, never padded.
Picking one (`add`) makes it a Dashboard figure (dashboard_report/added_kpis.py).
Spec: docs/superpowers/specs/2026-12-09-kpi-suggestions-design.md
"""
from __future__ import annotations

import logging
import math
from collections import Counter
from datetime import datetime, timezone

from pydantic import BaseModel, Field
from sqlalchemy.exc import OperationalError, ProgrammingError
from sqlalchemy.orm import Session

from app.llm import client as llm
from app.llm.jsonreply import json_reply
from app.models import DashKpi
from app.models.web_base import parse_key
from app.modules.dashboard_report import added_kpis
from app.modules.dashboard_report import figures as figs
from app.modules.dashboard_report import fmt
from app.modules.dashboard_report import frame as fr
from app.modules.dashboard_report.figures import Figure
from app.modules.dashboard_report.summary import Context, scope_values
from app.modules.merging import figure_kinds

log = logging.getLogger(__name__)

PURPOSE = "kpi_suggest"
SCALES = (1, 100, 1000, 100_000)
DIRECTIONS = ("up", "down", "neutral")
MAX_ASK = 15          # proposals asked of the model
MAX_KEEP = 10         # suggestions shown
MAX_ADDED = 30        # added KPIs per survey
MIN_PLACES = 3        # districts with a value, so a map and a ranking mean something
MAX_CANDIDATES = 150  # figures listed for the model
INDIA = "All India"


class TableMissing(RuntimeError):
    """dash_kpis doesn't exist yet: the migration isn't applied."""


class NotFound(LookupError):
    pass


class Conflict(ValueError):
    pass


class Proposal(BaseModel):
    name: str = Field(description="Short KPI name, e.g. 'Deliveries per 1,000 people'.")
    definition: str = Field(description="One sentence: what it measures.")
    numerator: str = Field(description="Figure id from the list.")
    denominator: str = Field(description="Figure id from the list.")
    scale: int = Field(description="1, 100 (a share in %), 1000 or 100000.")
    unit: str = Field(description="e.g. '%', 'per 1,000 people'.")
    direction: str = Field(description="up = higher is better, down = lower is better, neutral.")
    theme: str | None = Field(default=None, description="Topic, e.g. 'Maternal Health'.")
    why: str | None = Field(default=None, description="One sentence: what a decision-maker learns.")


class Proposals(BaseModel):
    suggestions: list[Proposal]


SYSTEM = """You suggest KPIs for a public-sector data dashboard (health, demography, schemes).
Each KPI divides one figure by another: numerator ÷ denominator × scale.
Rules:
- Use only figure ids from the list, exactly as written. Never invent an id or a number.
- Never repeat a ratio listed under "Already on the dashboard", nor suggest it the other way round.
- A share in % (scale 100) only when the numerator is a part of the denominator
  (e.g. full ANC ÷ ANC registrations). Otherwise use a rate per 1,000 or per 100,000 of a
  population or a base count, or 1 for a plain ratio.
- Census figures are population bases; prefer them as denominators.
- Each KPI must tell a decision-maker something different; no near-duplicates.
- Name and definition in plain English, no column ids.
- direction: up when a higher value is better, down when lower is better, neutral when neither."""


def _now() -> datetime:
    return datetime.now(timezone.utc)


# --- which figures may be divided ---------------------------------------------

def candidates(ctx: Context) -> list[Figure]:
    """District-level counts with a single column: the parts a suggestion may use."""
    return [f for f in ctx.figures
            if f.kind == "count" and not (f.state_only or f.difference or f.named or f.derived or f.added)
            and f.spec and f.spec.get("numerator") and not f.spec.get("denominator")
            and len(f.columns) == 1]


def allowed(num: Figure, den: Figure) -> bool:
    """Census under anything; HMIS ÷ HMIS; Website ÷ Website of the same table or site."""
    if num.id == den.id:
        return False
    if den.group == "Census":
        return True
    if num.group == "HMIS" and den.group == "HMIS":
        return True
    if figure_kinds.is_table_group(num.group) and num.group == den.group:
        return figs._pairable(num, den)
    return False


def existing_pairs(ctx: Context) -> set[frozenset]:
    """Ratios the survey already shows (named, derived, HMIS %, added), either way round."""
    out = set()
    for f in ctx.figures:
        spec = f.spec or {}
        if spec.get("numerator") and spec.get("denominator"):
            out.add(frozenset((spec["numerator"], spec["denominator"])))
    return out


# --- where a value is shown ---------------------------------------------------

def place_of(ctx: Context) -> str | None:
    """None = All India; the survey's only state when all its rows are in one state."""
    from app.modules.dashboard.scope import one_state   # avoids an import cycle
    return one_state(ctx)


def _ordered_slices(ctx: Context) -> list[fr.Slice]:
    default = fr.default_slice(ctx.slices)
    rest = [s for s in reversed(ctx.slices) if s.key != default.key]
    return [default] + rest


def views(ctx: Context, figures: list[Figure]) -> dict[str, tuple[fr.Slice, float, int]]:
    """figure id -> (period, value, places with a value) at the default period, else the
    latest period where it has a value. Figures with no value anywhere are left out."""
    place = place_of(ctx)
    level = None if place else "district"
    out: dict[str, tuple[fr.Slice, float, int]] = {}
    todo = list(figures)
    for current in _ordered_slices(ctx):
        if not todo:
            break
        values = scope_values(ctx, current, place, todo, level=level)
        left = []
        for f in todo:
            value = values.overall.get(f.id)
            if fmt.missing(value) or not math.isfinite(float(value)):
                left.append(f)
                continue
            places = sum(1 for v in (values.places.get(f.id) or {}).values() if not fmt.missing(v))
            out[f.id] = (current, float(value), places)
        todo = left
    return out


def scope_text(ctx: Context, current: fr.Slice) -> str:
    return f"{place_of(ctx) or INDIA} · {current.label}"


# --- asking the model ----------------------------------------------------------

def _prompt(ctx: Context, parts: list[Figure], labels: dict[str, str], totals: dict[str, float]) -> str:
    lines = [f"{f.id} | {labels.get(f.id, f.label)} | {f.group} | "
             f"{fmt.value(totals[f.id]) if f.id in totals else '-'}" for f in parts]
    by_column = {f.columns[0]: labels.get(f.id, f.label) for f in parts}
    taken = []
    for f in ctx.figures:
        spec = f.spec or {}
        if spec.get("numerator") and spec.get("denominator"):
            num = by_column.get(spec["numerator"], spec["numerator"])
            den = by_column.get(spec["denominator"], spec["denominator"])
            taken.append(f"- {labels.get(f.id, f.label)}: {num} ÷ {den}")
    return ("Figures (id | name | source | total for the dashboard's opening view):\n" + "\n".join(lines)
            + "\n\nAlready on the dashboard:\n" + ("\n".join(taken) or "- none")
            + f"\n\nSuggest up to {MAX_ASK} KPIs, most useful first.")


def ask(ctx: Context, parts: list[Figure], labels: dict[str, str], totals: dict[str, float]) -> list[dict]:
    reply = json_reply(llm.get_client(),
                       [{"role": "system", "content": SYSTEM},
                        {"role": "user", "content": _prompt(ctx, parts, labels, totals)}],
                       Proposals, reasoning="medium", purpose=PURPOSE, max_tokens=6000)
    return [p.model_dump() for p in reply.suggestions]


# --- checking each proposal ----------------------------------------------------

def check(ctx: Context, proposals: list[dict], parts: list[Figure],
          labels: dict[str, str]) -> tuple[list[dict], Counter]:
    """(kept suggestions in the model's order, dropped count per reason)."""
    by_id = {f.id: f for f in parts}
    taken = existing_pairs(ctx)
    dropped: Counter = Counter()
    shaped: list[tuple[dict, Figure]] = []
    for n, p in enumerate(proposals):
        num, den = by_id.get(str(p.get("numerator"))), by_id.get(str(p.get("denominator")))
        if num is None or den is None:
            dropped["unknown figure"] += 1
            continue
        if not allowed(num, den):
            dropped["figures that can't be divided"] += 1
            continue
        pair = frozenset((num.columns[0], den.columns[0]))
        if pair in taken:
            dropped["already on the dashboard"] += 1
            continue
        if p.get("scale") not in SCALES:
            dropped["unusual scale"] += 1
            continue
        name, definition, unit = (str(p.get(k) or "").strip() for k in ("name", "definition", "unit"))
        if not name or not definition or not unit:
            dropped["missing words"] += 1
            continue
        taken.add(pair)
        num_label, den_label = labels.get(num.id, num.label), labels.get(den.id, den.label)
        direction = p.get("direction") if p.get("direction") in DIRECTIONS else "neutral"
        row = {"name": name[:120], "definition": definition, "why": (p.get("why") or "").strip() or None,
               "numerator": num.columns[0], "denominator": den.columns[0],
               "numerator_label": num_label, "denominator_label": den_label,
               "scale": int(p["scale"]), "unit": unit[:40], "direction": direction,
               "theme": ((p.get("theme") or "").strip() or None)}
        figure = added_kpis.build_figure(f"suggestion_{n}", name=row["name"], numerator=row["numerator"],
                                         denominator=row["denominator"], scale=row["scale"], unit=row["unit"],
                                         direction=direction, theme=row["theme"], numerator_label=num_label,
                                         denominator_label=den_label, parts={f.columns[0]: f for f in parts})
        # added=True (never shown): the Dashboard's code then treats it as a ratio, not as
        # its Website numerator's own state figures.
        shaped.append((row, figure))

    found = views(ctx, [f for _, f in shaped]) if shaped else {}
    kept = []
    for row, figure in shaped:
        view = found.get(figure.id)
        if view is None:
            dropped["no value"] += 1
            continue
        current, value, places = view
        if row["scale"] == 100 and value > 100:
            dropped["a share over 100%"] += 1
            continue
        if places < MIN_PLACES:
            dropped["too few places"] += 1
            continue
        if len(kept) >= MAX_KEEP:
            dropped["more than 10"] += 1
            continue
        kept.append({**row, "value": value, "value_text": fmt.value(value, row["unit"]),
                     "scope_text": scope_text(ctx, current)})
    return kept, dropped


# --- storage and the API's shapes ----------------------------------------------

def stable_key(figure: Figure, fields: dict[str, str]) -> str:
    column = figure.columns[0]
    if column not in fields:
        return column
    val = fields[column]
    return val if any(val.startswith(f"{k.key_kind}:") for k in figure_kinds.KINDS) else f"web:{val}"


def public(row: DashKpi) -> dict:
    return {"id": row.key, "status": row.status, "name": row.name, "definition": row.definition,
            "why": row.why, "formula": added_kpis.formula_words(row.numerator_label, row.denominator_label,
                                                                 row.scale),
            "unit": row.unit, "direction": row.direction, "theme": row.theme, "value": row.value,
            "value_text": row.value_text, "scope_text": row.scope_text,
            "figure_id": added_kpis.figure_id(row) if row.status == "added" else None}


def _rows(db: Session, survey_id: int, status: str) -> list[DashKpi]:
    try:
        return (db.query(DashKpi).filter(DashKpi.survey_id == survey_id, DashKpi.status == status)
                .order_by(DashKpi.id).all())
    except (ProgrammingError, OperationalError) as exc:
        db.rollback()
        raise TableMissing("Suggested KPIs need the dash_kpis table: apply the migration "
                           "(alembic upgrade head).") from exc


def ensure_table(db: Session) -> None:
    _rows(db, -1, "suggested")


def current(db: Session, survey_id: int) -> list[dict]:
    return [public(r) for r in _rows(db, survey_id, "suggested")]


def run(db: Session, survey_id: int, job_id: str | None = None,
        progress=lambda message: None) -> dict:
    """The job: ask, check, replace the survey's suggestions. Returns the job's result."""
    from app.modules.dashboard import context as dashboard_context   # avoids an import cycle
    from app.modules.dashboard import meaning

    ensure_table(db)
    ctx = dashboard_context.get_context(db, survey_id)
    if ctx.df is None:
        raise ValueError("This survey has no district data to build KPIs from.")
    meanings = meaning.load(db, survey_id, ctx.figures)
    labels = {fid: m.label for fid, m in meanings.items()}
    parts = candidates(ctx)
    progress(f"measuring {len(parts)} figures")
    sizes = views(ctx, parts)
    parts = [f for f in parts if f.id in sizes]
    parts = sorted(parts, key=lambda f: -abs(sizes[f.id][1]))[:MAX_CANDIDATES]
    if len(parts) < 2:
        raise ValueError("This survey has too few figures to divide one by another.")
    totals = {f.id: sizes[f.id][1] for f in parts}
    progress("asking the assistant")
    proposals = ask(ctx, parts, labels, totals)
    progress(f"checking {len(proposals)} proposals")
    kept, dropped = check(ctx, proposals, parts, labels)
    fields = meaning.table_fields(db, survey_id)
    keys = {f.columns[0]: stable_key(f, fields) for f in parts}

    db.query(DashKpi).filter(DashKpi.survey_id == survey_id, DashKpi.status == "suggested").delete()
    rows = [DashKpi(survey_id=survey_id, status="suggested", job_id=job_id,
                    numerator_key=keys[k["numerator"]], denominator_key=keys[k["denominator"]], **k)
            for k in kept]
    db.add_all(rows)
    db.commit()
    return {"survey_id": survey_id, "suggestions": [public(r) for r in rows],
            "proposed": len(proposals), "dropped": sum(dropped.values()), "dropped_because": dict(dropped)}


def add(db: Session, survey_id: int, suggestion_id: str, user_id: str | None = None) -> dict:
    key = parse_key(suggestion_id)
    rows = _rows(db, survey_id, "suggested") + _rows(db, survey_id, "added")
    row = next((r for r in rows if key is not None and r.external_id == key), None)
    if row is None:
        raise NotFound("No such suggestion for this survey (suggest again: suggestions are replaced "
                       "by each new run).")
    added = [r for r in rows if r.status == "added"]
    if row.status == "added":
        raise Conflict(f"'{row.name}' is already added.")
    if any({r.numerator, r.denominator} == {row.numerator, row.denominator} for r in added):
        raise Conflict(f"A KPI dividing the same two figures is already added.")
    if len(added) >= MAX_ADDED:
        raise Conflict(f"A survey can have at most {MAX_ADDED} added KPIs; remove one first.")
    row.status, row.added_at, row.added_by = "added", _now(), (user_id or None)
    db.commit()
    _reload(survey_id)
    return public(row)


def remove(db: Session, survey_id: int, kpi_id: str) -> None:
    key = parse_key(kpi_id)
    row = next((r for r in _rows(db, survey_id, "added") if key is not None and r.external_id == key), None)
    if row is None:
        raise NotFound("No such added KPI for this survey.")
    db.delete(row)
    db.commit()
    _reload(survey_id)


def _reload(survey_id: int) -> None:
    """The Dashboard's cache key changes with the added set; this frees the memory at once."""
    from app.modules.dashboard import context as dashboard_context
    dashboard_context.invalidate(survey_id)


def dashboard_rows(db: Session, survey_id: int) -> list[dict]:
    """`/kpi/dashboard`'s `added` rows: the Dashboard's value at each KPI's view."""
    from app.modules.dashboard import context as dashboard_context
    from app.modules.dashboard import meaning

    rows = added_kpis.added_rows(db, survey_id)
    if not rows:
        return []
    try:
        ctx = dashboard_context.get_context(db, survey_id)
    except Exception:  # noqa: BLE001 - nothing merged: listed without values
        ctx = None
    by_id = ctx.by_id if ctx else {}
    present = [by_id[added_kpis.figure_id(r)] for r in rows if added_kpis.figure_id(r) in by_id]
    found = views(ctx, present) if present else {}
    fields = meaning.table_fields(db, survey_id) if ctx else {}
    filled = ctx.filled if ctx else set()
    out = []
    for r in rows:
        fid = added_kpis.figure_id(r)
        view = found.get(fid)
        value = view[1] if view else None
        reason = None
        if fid not in by_id:
            reason = added_kpis.missing_reason(r, added_kpis.resolve(r, fields), filled) or \
                "This survey has no merged data yet."
        elif view is None:
            reason = "No value in any period of this survey's data."
        item = {"id": r.key, "figure_id": fid, "added": True, "name": r.name, "domain": r.theme,
                "aggregation": "ratio_of_sums",
                "source_formula": added_kpis.formula_words(r.numerator_label, r.denominator_label, r.scale),
                "meaning": r.definition, "unit": r.unit, "latest_snapshot": value,
                "value_text": fmt.value(value, r.unit) if value is not None else None,
                "scope_text": scope_text(ctx, view[0]) if view else None,
                "available": value is not None}
        if reason:
            item["reason"] = reason
        if value is not None and fmt.is_percent(r.unit) and value > 100:
            item["data_quality_flag"] = ("Exceeds 100% — the two figures come from sources that count "
                                         "differently; treat as an indication, not a share.")
        out.append(item)
    return out
