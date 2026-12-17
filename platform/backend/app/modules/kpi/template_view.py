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
from dataclasses import dataclass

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
NO_VALUE = "No value in any period of this survey's data."
NO_THEMES = "No template indicator can be filled from this survey's data yet."
LIVE = ("recipe", "matched", "proxy")
BY_STATE = ("No India-wide value: the source gives each state's own figure, and a rate is never "
            "added across states. Compute shows it state by state.")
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


PART = "__tpl_"


def part_figures(formula: dict) -> list[Figure]:
    """One figure per recipe column (`__tpl_<column>`), counted the Dashboard's way: a `%`
    column is averaged, anything else summed."""
    mean = formula["kind"] == "column" and formula.get("unit") == "%"
    return [Figure(id=f"{PART}{c}", label=c, group=figs.group_of(c), unit="", kind="count",
                   direction="neutral", spec={"id": f"{PART}{c}", "aggregation": "mean" if mean else "sum",
                                              "numerator": c}, columns=[c])
            for c in tm.recipe_columns(formula)]


def _rolled_up(ctx: Context, formula: dict) -> tuple[float | None, object | None]:
    """A recipe no Dashboard figure matches: each column's total (counted the Dashboard's way:
    Census once per place, HMIS within one period) at the first period where all exist."""
    columns = tm.recipe_columns(formula)
    parts = part_figures(formula)
    place, level = _scope(ctx)
    for current in suggestions._ordered_slices(ctx):
        overall = scope_values(ctx, current, place, parts, level=level).overall
        t = {c: overall.get(f"__tpl_{c}") for c in columns}
        if any(fmt.missing(v) or not math.isfinite(float(v)) for v in t.values()):
            continue
        return recipe_value(formula, {c: float(v) for c, v in t.items()}), current
    return None, None


def recipe_value(formula: dict, t: dict[str, float]) -> float | None:
    """A recipe's arithmetic over its columns' values (totals, or one place's values);
    a zero base gives None."""
    scale = float(formula.get("scale") or 1)
    kind = formula["kind"]
    if kind == "column":
        return t[formula["column"]]
    if kind == "sum":
        return sum(t[c] for c in formula["columns"])
    if kind == "ratio":
        den = t[formula["denominator"]]
        return t[formula["numerator"]] / den * scale if den else None
    if kind == "ratio_over_difference":
        den = t[formula["denominator_minuend"]] - t[formula["denominator_subtrahend"]]
        return t[formula["numerator"]] / den * scale if den else None
    if kind == "ratio_of_difference":
        den = t[formula["denominator"]]
        return (t[formula["minuend"]] - t[formula["subtrahend"]]) / den * scale if den else None
    return None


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


def _state_slice(ctx: Context, f: Figure, asked: list[str]):
    """The first period (the indicator's year first) where states have their own value of a
    figure that has no headline value (a state-only rate in a survey of several states)."""
    first = [c for c in ctx.slices if c.year and any(tm._same_year(a, c.year) for a in asked)]
    for current in first + suggestions._ordered_slices(ctx):
        states = scope_values(ctx, current, None, [f]).places.get(f.id) or {}
        if any(not fmt.missing(v) for v in states.values()):
            return current
    return None


def _row_value(ctx: Context, value, current, unit: str) -> dict:
    return {"value": value, "value_text": fmt.value(value, unit) if value is not None else None,
            "scope_text": suggestions.scope_text(ctx, current) if current is not None else None}


@dataclass
class Cover:
    """One template indicator in this survey: its `/kpi/template` row, plus what its value came
    from (Compute values the same thing per place). `figure` = the recipe's or match's Dashboard
    figure; `formula` (with no figure) = a recipe rolled up from its columns; `current` = the
    period of the value."""
    row: dict
    figure: Figure | None = None
    formula: dict | None = None
    current: object | None = None
    identity: bool = False
    by_state: bool = False      # no headline value, but states have their own (state-only rates)


@dataclass
class Covers:
    ctx: Context
    items: list[Cover]
    table_missing: bool


def counts(c: Cover) -> bool:
    """Does this indicator make its theme one this survey supports? (filled, with a value;
    place-name rows never count)"""
    return not c.identity and c.row["coverage"] in LIVE and (c.row["value"] is not None or c.by_state)


def supported_themes(items: list[Cover]) -> list[str]:
    """Themes with at least one filled indicator, in template order."""
    out: list[str] = []
    for c in items:
        if counts(c) and c.row["theme"] not in out:
            out.append(c.row["theme"])
    return out


_DETAIL = ("recipe", "matched", "proxy", "not_in_survey", "unavailable")
SURVEY_STATUS = {"computed": ("recipe", "matched"), "proxy": ("proxy",),
                 "unavailable": ("not_in_survey", "unavailable")}


def survey_status(coverage: str) -> str:
    """The theme table's old three labels, for this survey: computed / proxy / unavailable."""
    return next(k for k, v in SURVEY_STATUS.items() if coverage in v)


def theme_counts(items: list[Cover]) -> dict[str, dict]:
    """The theme table: supported themes only, template order, place-name rows left out."""
    out: dict[str, dict] = {}
    for theme in supported_themes(items):
        detail = dict.fromkeys(_DETAIL, 0)
        for c in items:
            if c.row["theme"] == theme and not c.identity:
                detail[c.row["coverage"]] += 1
        out[theme] = {k: sum(detail[x] for x in v) for k, v in SURVEY_STATUS.items()} | {"detail": detail}
    return out


def covers(db: Session, survey_id: int) -> Covers:
    """Every template indicator's coverage in this survey. Raises SummaryError when the survey
    has nothing merged."""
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

    items: list[Cover] = []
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
        item = Cover(row=row)
        if tm.is_identity(entry):
            item.identity = True
            row.update(coverage="recipe" if _has_places(ctx, entry) else "unavailable", value_text="Place names")
        elif cov == "matched":
            r = {"person": person, "named": named, "other": other}[which]
            f = ctx.by_id[to_id[r.figure_key]]
            asked = [norm for norm in tm.years(entry["name"].replace("\n", " "))]
            value, current = _figure_value(ctx, f, asked)
            item.figure, item.current = f, current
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
                item.figure = f
            else:
                value, current = _rolled_up(ctx, formula)
                unit = formula.get("unit") or ""
                item.formula = formula
            item.current = current
            row.update(unit=unit, **_row_value(ctx, value, current, unit))
        elif gone:
            row.update(coverage="not_in_survey", reason=GONE)
        elif columns:
            row.update(coverage="not_in_survey",
                       reason=missing_reason([c for c in columns if c not in ctx.filled], ctx.filled))
        else:
            row.update(coverage="unavailable", reason=entry.get("reason"))
        if item.figure is not None and row["value"] is None and suggestions.place_of(ctx) is None:
            asked = list(tm.years(entry["name"].replace("\n", " ")))
            current = _state_slice(ctx, item.figure, asked)
            if current is not None:
                item.current, item.by_state = current, True
                row.update(scope_text=suggestions.scope_text(ctx, current), reason=BY_STATE)
        if not item.identity and row["coverage"] in LIVE and row["value"] is None and not item.by_state:
            row.update(coverage="not_in_survey", reason=NO_VALUE)
        items.append(item)
    return Covers(ctx=ctx, items=items, table_missing=stored is None)


def template(db: Session, survey_id: int, theme: str | None = None, coverage: str | None = None) -> dict:
    """Raises SummaryError when the survey has nothing merged. `summary` counts only the themes
    this survey supports (`supported_themes`); `indicators` keeps every indicator, so an admin can
    still pick a column for one in a theme nothing fills yet."""
    cv = covers(db, survey_id)
    themes = set(supported_themes(cv.items))
    rows, summary = [], {}
    for c in cv.items:
        row = c.row
        rows.append(row)
        if row["theme"] not in themes or c.identity:
            continue
        bucket = summary.setdefault(row["theme"], {})
        bucket[row["coverage"]] = bucket.get(row["coverage"], 0) + 1

    if theme:
        rows = [r for r in rows if r["theme"].lower() == theme.lower()]
    if coverage:
        rows = [r for r in rows if r["coverage"] == coverage]
    out = {"survey_id": survey_id, "summary": summary, "indicators": rows}
    if cv.table_missing:
        out["warning"] = NO_TABLE
    return out
