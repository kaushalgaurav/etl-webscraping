"""`GET /kpi/template`: Sambodhi's 227 template indicators, each saying how *this survey*
covers it, with the Dashboard's own numbers.

coverage, in order of preference (spec §5.3):
  matched (person)   an admin picked the figure: beats everything
  recipe             the fixed Census/HMIS recipe, and this survey's merge has its columns
  matched (named)    a matched figure from the survey round the indicator names (NFHS-5 file
                     for an NFHS-5 indicator): beats the HMIS stand-in
  proxy              the recipe's HMIS stand-in for a survey we don't hold
  matched (other)    any other rule / assistant match
  not_in_survey      a recipe or match exists, but this survey lacks its data (`reason`)
  unavailable        nothing can answer it (the catalog's reason)
"""
from __future__ import annotations

import math

from sqlalchemy.orm import Session

from app.constants.kpi_catalog import load_catalog
from app.modules.dashboard import context as dashboard_context
from app.modules.dashboard import meaning
from app.modules.dashboard_report import fmt, webinfo
from app.modules.dashboard_report import figures as figs
from app.modules.dashboard_report import frame as fr
from app.modules.dashboard_report.figures import Figure
from app.modules.dashboard_report.summary import Context, scope_values
from app.modules.kpi import suggestions, template_job
from app.modules.kpi import template_match as tm
from app.modules.kpi import template_store as store
from app.modules.kpi.survey_figures import source_text

NO_TABLE = "Template matches are off until the dash_template_matches migration is applied."
GONE = "The matched figure is no longer in this survey's merged data; it comes back when a merge has it again."
_SOURCES = (("_hmis", "HMIS"), ("_census", "Census"))


def coverage_of(*, recipe: bool, proxy: bool, person: bool, named: bool, other: bool) -> tuple[str | None, str | None]:
    """(coverage, which match) by the order of preference above; (None, None) when nothing covers it."""
    if person:
        return "matched", "person"
    if recipe:
        return "recipe", None
    if named:
        return "matched", "named"
    if proxy:
        return "proxy", None
    if other:
        return "matched", "other"
    return None, None


def _words(columns: list[str]) -> str:
    words = [c.removesuffix("_hmis").removesuffix("_census").replace("_", " ") for c in columns]
    return words[0] if len(words) == 1 else ", ".join(words[:-1]) + " or " + words[-1]


def missing_reason(missing: list[str], filled: set[str]) -> str:
    """Why a recipe can't run here: a whole source not merged, or columns it lacks."""
    parts = []
    for suffix, name in _SOURCES:
        cols = [c for c in missing if c.endswith(suffix)]
        if not cols:
            continue
        if not any(f.endswith(suffix) for f in filled):
            parts.append(f"{name} isn't merged in this survey.")
        else:
            parts.append(f"This survey's {name} data has no {_words(cols)}.")
    rest = [c for c in missing if not c.endswith(tuple(s for s, _ in _SOURCES))]
    if rest:
        parts.append(f"This survey has no {_words(rest)}.")
    return " ".join(parts)


def _recipe_figure(ctx: Context, formula: dict) -> Figure | None:
    """The Dashboard figure that works a recipe out the same way, if there is one."""
    kind = formula["kind"]
    for f in sorted(ctx.figures, key=lambda f: not f.named):
        spec = f.spec or {}
        agg = spec.get("aggregation")
        if kind == "column" and agg in ("sum", "mean") and spec.get("numerator") == formula["column"]:
            return f
        if kind == "ratio" and agg == "ratio_of_sums" and spec.get("numerator") == formula["numerator"] \
                and spec.get("denominator") == formula["denominator"] \
                and float(spec.get("scale") or 1) == float(formula.get("scale") or 1):
            return f
        if kind == "ratio_over_difference" and agg == "ratio_of_sums" \
                and spec.get("numerator") == formula["numerator"] \
                and spec.get("denominator") == figs.LITERACY_BASE.get(formula["denominator_minuend"]):
            return f
    return None


def _has_places(ctx: Context, entry: dict) -> bool:
    """An identity row (State / District…) is covered when the survey has places at that level:
    states from either frame, districts and below only from the district frame."""
    def rows(df) -> bool:
        return df is not None and not df.empty
    if entry["name"].strip().lower().startswith("state"):
        return rows(ctx.df) or rows(ctx.state_df)
    return rows(ctx.df)


def _scope(ctx: Context) -> tuple[str | None, str | None]:
    place = suggestions.place_of(ctx)
    return place, (None if place else "district")


def _rolled_up(ctx: Context, formula: dict) -> tuple[float | None, object | None]:
    """A recipe no Dashboard figure matches: each column's total (counted the Dashboard's way:
    Census once per place, HMIS within one period) at the first period where all exist."""
    columns = tm.recipe_columns(formula)
    mean = formula["kind"] == "column" and formula.get("unit") == "%"
    parts = [Figure(id=f"__tpl_{c}", label=c, group=figs.group_of(c), unit="", kind="count",
                    direction="neutral", spec={"id": f"__tpl_{c}", "aggregation": "mean" if mean else "sum",
                                               "numerator": c}, columns=[c]) for c in columns]
    place, level = _scope(ctx)
    for current in suggestions._ordered_slices(ctx):
        overall = scope_values(ctx, current, place, parts, level=level).overall
        t = {c: overall.get(f"__tpl_{c}") for c in columns}
        if any(fmt.missing(v) or not math.isfinite(float(v)) for v in t.values()):
            continue
        t = {c: float(v) for c, v in t.items()}
        scale = float(formula.get("scale") or 1)
        kind = formula["kind"]
        if kind == "column":
            value = t[formula["column"]]
        elif kind == "sum":
            value = sum(t.values())
        elif kind == "ratio":
            den = t[formula["denominator"]]
            value = t[formula["numerator"]] / den * scale if den else None
        elif kind == "ratio_over_difference":
            den = t[formula["denominator_minuend"]] - t[formula["denominator_subtrahend"]]
            value = t[formula["numerator"]] / den * scale if den else None
        elif kind == "ratio_of_difference":
            den = t[formula["denominator"]]
            value = (t[formula["minuend"]] - t[formula["subtrahend"]]) / den * scale if den else None
        else:
            value = None
        return value, current
    return None, None


def _figure_value(ctx: Context, f: Figure, asked: list[str]) -> tuple[float | None, object | None]:
    """The figure's value at the indicator's own year when it has it, else the Dashboard's view."""
    place, level = _scope(ctx)
    in_year = [c for c in ctx.slices if c.year and any(tm._same_year(a, c.year) for a in asked)]
    # The full year first (as the Dashboard's default period), then the latest period of that year.
    ordered = [c for c in in_year if c.period in (fr.FULL_YEAR, None)] + list(reversed(in_year))
    seen: set[str] = set()
    for current in ordered:
        if current.key in seen:
            continue
        seen.add(current.key)
        v = scope_values(ctx, current, place, [f], level=level).overall.get(f.id)
        if not fmt.missing(v) and math.isfinite(float(v)):
            return float(v), current
    view = suggestions.views(ctx, [f]).get(f.id)
    return (view[1], view[0]) if view else (None, None)


def _row_value(ctx: Context, value, current, unit: str) -> dict:
    return {"value": value, "value_text": fmt.value(value, unit) if value is not None else None,
            "scope_text": suggestions.scope_text(ctx, current) if current is not None else None}


def template(db: Session, survey_id: int, theme: str | None = None, coverage: str | None = None) -> dict:
    """Raises SummaryError when the survey has nothing merged."""
    ctx = dashboard_context.get_context(db, survey_id)
    meanings = meaning.load(db, survey_id, ctx.figures)
    to_id = {m.key: fid for fid, m in meanings.items()}
    stored = store.load(db, survey_id)
    info = webinfo.table_info(db, survey_id, [c for f in ctx.figures for c in f.columns])
    cands = {c.key: c for c in template_job.candidates(ctx, meanings, info)}
    by_entry: dict[str, list] = {}
    for r in stored or []:
        if r.status == "active":
            by_entry.setdefault(r.indicator_id, []).append(r)

    rows, summary = [], {}
    for entry in load_catalog():
        formula = entry.get("formula")
        columns = tm.recipe_columns(formula)
        filled_all = bool(columns) and all(c in ctx.filled for c in columns)
        here = [r for r in by_entry.get(entry["id"], []) if r.figure_key in to_id]
        gone = [r for r in by_entry.get(entry["id"], []) if r.figure_key not in to_id]
        person = next((r for r in here if r.how == "person"), None)
        named_rounds = {x for x in tm.rounds(entry["name"]) if x.startswith("NFHS")}
        named = next((r for r in here if r.how != "person" and r.figure_key in cands and named_rounds
                      & tm.rounds(f"{cands[r.figure_key].label} {cands[r.figure_key].context}")), None)
        other = next((r for r in here if r.how != "person"), None)
        cov, which = coverage_of(recipe=filled_all and entry["status"] == "computed",
                                 proxy=filled_all and entry["status"] == "proxy",
                                 person=person is not None, named=named is not None, other=other is not None)
        row = {"id": entry["id"], "theme": entry["theme"], "name": entry["name"],
               "definition": entry["definition"], "template_source": entry["template_source"],
               "status": entry["status"], "coverage": cov, "unit": entry.get("unit") or "",
               "value": None, "value_text": None, "scope_text": None, "match": None,
               "year_note": None, "reason": None}
        if tm.is_identity(entry):
            row.update(coverage="recipe" if _has_places(ctx, entry) else "unavailable", value_text="Place names")
        elif cov == "matched":
            r = {"person": person, "named": named, "other": other}[which]
            f = ctx.by_id[to_id[r.figure_key]]
            asked = [norm for norm in tm.years(entry["name"].replace("\n", " "))]
            value, current = _figure_value(ctx, f, asked)
            row.update(unit=f.unit, **_row_value(ctx, value, current, f.unit),
                       match={"figure_id": f.id, "figure_label": meanings[f.id].label,
                              "source": source_text(f), "how": r.how, "evidence": r.evidence})
            if current is not None and current.year and asked and \
                    not any(tm._same_year(a, current.year) for a in asked):
                written = tm.written_year(entry["name"])
                row["year_note"] = f"Template asks for {written}; this value is for {current.year}"
        elif cov in ("recipe", "proxy"):
            f = _recipe_figure(ctx, formula)
            if f is not None:
                view = suggestions.views(ctx, [f]).get(f.id)
                value, current = (view[1], view[0]) if view else (None, None)
                unit = f.unit
            else:
                value, current = _rolled_up(ctx, formula)
                unit = formula.get("unit") or ""
            row.update(unit=unit, **_row_value(ctx, value, current, unit))
            if value is None:
                row["reason"] = "No value in any period of this survey's data."
        elif gone:
            row.update(coverage="not_in_survey", reason=GONE)
        elif columns:
            row.update(coverage="not_in_survey",
                       reason=missing_reason([c for c in columns if c not in ctx.filled], ctx.filled))
        else:
            row.update(coverage="unavailable", reason=entry.get("reason"))
        rows.append(row)
        bucket = summary.setdefault(row["theme"], {})
        bucket[row["coverage"]] = bucket.get(row["coverage"], 0) + 1

    if theme:
        rows = [r for r in rows if r["theme"].lower() == theme.lower()]
    if coverage:
        rows = [r for r in rows if r["coverage"] == coverage]
    out = {"survey_id": survey_id, "summary": summary, "indicators": rows}
    if stored is None:
        out["warning"] = NO_TABLE
    return out
