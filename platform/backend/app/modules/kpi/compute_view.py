"""`POST /kpi/compute`: Sambodhi's template indicators valued place by place, from this survey.

The columns are the indicators the Template view covers (`template_view.covers`: recipe, matched
figure, or HMIS stand-in, with a value), only in the themes this survey's data supports. Each is
valued per district (or per state, when the survey has only state rows) by the Dashboard
(`summary.scope_values`) at the period the Template view shows for it, so a Compute value is the
Dashboard's number for that place. No model; nothing is guessed.
"""
from __future__ import annotations

import math
from collections import Counter

from sqlalchemy.orm import Session

from app.constants.kpi_catalog import load_catalog
from app.modules.dashboard import trust
from app.modules.dashboard_report import fmt
from app.modules.dashboard_report import frame as fr
from app.modules.dashboard_report.summary import Context, scope_values
from app.modules.kpi import template_match as tm
from app.modules.kpi import template_view as tv
from app.modules.kpi.survey_figures import source_text

STATE_VALUE_NOTE = ("Some columns hold a state's own value on each of its districts "
                    "(the source gives no district figures): {names}.")
SKIPPED_NOTE = "This survey's data has nothing for theme(s): {names}."
OVER_100_FLAG = "Over 100% — kept as on the Dashboard's cards; not a coverage level."
NEGATIVE_FLAG = "Negative count — kept as on the Dashboard's cards; check the source."
_SOURCE_OF = {"_census": "Census", "_hmis": "HMIS"}


def column_names(items: list) -> dict[str, str]:
    """indicator id -> wide column name; a name two chosen indicators share gets its theme."""
    seen = Counter(c.row["name"] for c in items)
    return {c.row["id"]: (f"{c.row['name']} ({c.row['theme']})" if seen[c.row["name"]] > 1 else c.row["name"])
            for c in items}


def _number(v) -> float | None:
    if fmt.missing(v):
        return None
    v = float(v)
    return v if math.isfinite(v) else None


def _plain(v):
    """numpy scalars -> plain Python (a unique_id stays an int); missing -> None."""
    if fmt.missing(v):
        return None
    if hasattr(v, "item"):
        v = v.item()
    if isinstance(v, float) and v.is_integer():
        return int(v)
    return v


def _places(ctx: Context, level: str) -> list[dict]:
    """The rows of the table, in state then district order; `_key` is scope_values' place name."""
    if level == "state":
        states = sorted({s for s in ctx.state_df[fr.STATE].dropna().unique() if s}) \
            if ctx.state_df is not None and fr.STATE in ctx.state_df.columns else []
        return [{"_key": s, "_state": s, "state_name": s} for s in states]
    df = ctx.df
    ids = [c for c in ("state_id_census", "district_id_census") if c in df.columns]
    frame = df[["unique_id", fr.DISTRICT, fr.STATE, *ids]].dropna(subset=[fr.DISTRICT, fr.STATE])
    frame = frame.drop_duplicates(subset=[fr.DISTRICT, fr.STATE]).sort_values([fr.STATE, fr.DISTRICT])
    out = []
    for r in frame.itertuples(index=False):
        row = dict(zip(frame.columns, r))
        if not row[fr.DISTRICT] or not row[fr.STATE]:
            continue
        place = {"_key": f"{row[fr.DISTRICT]}, {row[fr.STATE]}", "_state": row[fr.STATE],
                 "unique_id": _plain(row["unique_id"])}
        for c in ids:
            place[c.removesuffix("_census")] = _plain(row[c])
        place.update(state_name=row[fr.STATE], district_name=row[fr.DISTRICT])
        out.append(place)
    return out


def _values(ctx: Context, cols: list, level: str, places: list[dict]) -> tuple[dict, set]:
    """{indicator id: {place key: value}}, and the ids whose values are a state's own figure."""
    groups: dict[str, tuple] = {}
    for c in cols:
        groups.setdefault(c.current.key, (c.current, []))[1].append(c)
    by_state: dict[str, list[str]] = {}
    for p in places:
        by_state.setdefault(p["_state"], []).append(p["_key"])

    out: dict[str, dict] = {}
    spread: set[str] = set()
    for current, members in groups.values():
        figures = []
        for c in members:
            figures += [c.figure] if c.figure is not None else tv.part_figures(c.formula)
        unique = list({f.id: f for f in figures}.values())
        sv = scope_values(ctx, current, None, unique, level="district" if level == "district" else None)
        for c in members:
            iid = c.row["id"]
            if c.figure is None:
                parts = {f.id.removeprefix(tv.PART): sv.places.get(f.id, {}) for f in tv.part_figures(c.formula)}
                vals = {}
                for p in places:
                    t = {col: _number(v.get(p["_key"])) for col, v in parts.items()}
                    vals[p["_key"]] = None if any(v is None for v in t.values()) else tv.recipe_value(c.formula, t)
                out[iid] = vals
                continue
            f = c.figure
            vals = {k: _number(v) for k, v in sv.places.get(f.id, {}).items()}
            if level == "district" and not any(v is not None for v in vals.values()):
                states = scope_values(ctx, current, None, [f]).places.get(f.id, {})
                vals = {k: _number(v) for s, v in states.items() for k in by_state.get(s, [])}
                if any(v is not None for v in vals.values()):
                    spread.add(iid)
            out[iid] = vals
    return out, spread


def _flag(value: float | None, unit: str, count: bool) -> str | None:
    if value is None:
        return None
    if unit == "%" and value > trust.OVER:
        return OVER_100_FLAG
    if count and value < 0:
        return NEGATIVE_FLAG
    return None


def _source(c) -> str:
    if c.figure is not None:
        return c.row["match"]["source"] if c.row.get("match") else source_text(c.figure)
    names = {name for suffix, name in _SOURCE_OF.items()
             for col in tm.recipe_columns(c.formula) if col.endswith(suffix)}
    return " + ".join(sorted(names))


def compute(db: Session, survey_id: int, themes: list[str] | None, shape: str) -> dict:
    """Raises SummaryError when the survey has nothing merged."""
    cv = tv.covers(db, survey_id)
    ctx = cv.ctx
    supported = tv.supported_themes(cv.items)
    notes: list[str] = []
    if themes:
        asked = {t.lower() for t in themes}
        chosen = [t for t in supported if t.lower() in asked]
        known = {t.lower() for t in supported}
        skipped = [t for t in themes if t.lower() not in known]
        if skipped:
            notes.append(SKIPPED_NOTE.format(names=", ".join(skipped)))
    else:
        chosen = supported
    in_themes = [c for c in cv.items if c.row["theme"] in chosen and not c.identity]
    cols = [c for c in in_themes if tv.counts(c)]
    rest = [c for c in in_themes if not tv.counts(c)]

    level = "district" if ctx.df is not None and not ctx.df.empty else "state"
    places = _places(ctx, level) if cols else []
    values, spread = _values(ctx, cols, level, places) if cols else ({}, set())
    entries = {e["id"]: e for e in load_catalog()}
    names = column_names(cols)

    records, wide_rows = [], []
    for p in places:
        where = {k: v for k, v in p.items() if not k.startswith("_")}
        wide_row = dict(where)
        for c in cols:
            iid = c.row["id"]
            value = values.get(iid, {}).get(p["_key"])
            value = round(value, 4) if value is not None else None
            wide_row[names[iid]] = value
            count = (c.figure.kind == "count") if c.figure is not None else c.row["unit"] != "%"
            rec = {**where, "indicator_id": iid, "indicator": c.row["name"], "theme": c.row["theme"],
                   "value": value, "unit": c.row["unit"], "status": c.row["status"],
                   "coverage": c.row["coverage"], "basis": entries[iid]["basis"],
                   "scope_text": c.row["scope_text"]}
            if iid in spread and value is not None:
                rec["state_value"] = True
            if flag := _flag(value, c.row["unit"], count):
                rec["data_quality_flag"] = flag
            records.append(rec)
        wide_rows.append(wide_row)
    if spread:
        notes.append(STATE_VALUE_NOTE.format(names=", ".join(c.row["name"] for c in cols if c.row["id"] in spread)))

    detail = dict.fromkeys(("recipe", "matched", "proxy", "not_in_survey", "unavailable"), 0)
    for c in in_themes:
        detail[c.row["coverage"]] += 1
    summary = {"total_indicators": len(in_themes),
               **{k: sum(detail[x] for x in v) for k, v in tv.SURVEY_STATUS.items()},
               "failed": 0, "detail": detail}
    out = {
        "survey_id": survey_id, "level": level, "places": len(places), "summary": summary,
        "columns": [{"indicator_id": c.row["id"], "indicator": c.row["name"], "column": names[c.row["id"]],
                     "theme": c.row["theme"], "unit": c.row["unit"], "coverage": c.row["coverage"],
                     "source": _source(c), "scope_text": c.row["scope_text"], "year_note": c.row["year_note"]}
                    for c in cols],
        "unavailable": [{"id": c.row["id"], "name": c.row["name"], "theme": c.row["theme"],
                         "coverage": c.row["coverage"], "reason": c.row["reason"]} for c in rest],
        "failed": [], "notes": notes,
    }
    if shape == "wide":
        out["rows"] = wide_rows
    else:
        out["values"] = records
    return out
