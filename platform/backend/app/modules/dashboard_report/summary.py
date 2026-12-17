"""One place, one period: cards, trend, per-place values, movers, insights.

All aggregation is the explorer's (`kpi/explorer.aggregate`): each column over
its own source, census once per district, HMIS within the one chosen period,
Website once per district per year. Ratios pair numerator and denominator per
district (`pair_on="uid"`), so a district that reported no OPD visits doesn't
add its population to the base.

"Previous" for an HMIS figure is HMIS's own previous-year figure carried on the
same rows (`<column>_prev_hmis`); otherwise the same period one year earlier,
when the survey has it. Census figures are a fixed reference: no change.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from zoneinfo import ZoneInfo

import pandas as pd

from app.modules.dashboard_report import figures as figs
from app.modules.dashboard_report import fmt
from app.modules.dashboard_report import frame as fr
from app.modules.dashboard_report import geo
from app.modules.dashboard_report import insights as ins
from app.modules.kpi import explorer
from app.modules.merging import figure_kinds

IST = ZoneInfo("Asia/Kolkata")
PREV = "|prev"


@dataclass
class Context:
    """Everything loaded once per survey; reused for every place of a report job."""
    survey_id: int
    df: pd.DataFrame | None          # prepared district frame, or None (state-level sources only)
    state_df: pd.DataFrame           # dashboard_state rows with a canonical state column
    figures: list[figs.Figure]
    slices: list[fr.Slice]
    sources: list[dict] = field(default_factory=list)
    dims: dict = field(default_factory=dict)
    merged_at: str | None = None
    filled: set = field(default_factory=set)
    unmatched: list = field(default_factory=list)  # {name, state} the district list doesn't know

    @property
    def by_id(self) -> dict[str, figs.Figure]:
        return {f.id: f for f in self.figures}

    def places(self) -> list[str]:
        names = set(fr.places(self.df)) if self.df is not None else set()
        if not self.state_df.empty:
            names |= set(self.state_df[fr.STATE].dropna())
        return sorted(names)


class SummaryError(ValueError):
    """A request the survey's data can't answer (unknown place, period or figure)."""


# --- small helpers ------------------------------------------------------------

def change_of(value, previous, kind: str):
    if fmt.missing(value) or fmt.missing(previous):
        return None
    if kind == "pp":
        return round(float(value) - float(previous), 4)
    if float(previous) == 0:
        return None
    return round((float(value) - float(previous)) / abs(float(previous)) * 100, 4)


def verdict_of(delta, direction: str) -> str | None:
    if delta is None:
        return None
    if round(delta, 1) == 0:  # shows as 0.0: neither better nor worse
        return "same"
    if direction == "neutral":
        return "up" if delta > 0 else "down"
    better = delta > 0 if direction == "up" else delta < 0
    return "better" if better else "worse"


def _prev_spec(ctx: Context, figure: figs.Figure) -> dict | None:
    """The figure's spec on HMIS's previous-year columns, if every HMIS column has one."""
    spec = figure.spec
    if not spec:
        return None
    hmis = [c for c in figure.columns if c.endswith("_hmis")]
    if not hmis:
        return None
    swap = {c: c[:-len("_hmis")] + "_prev_hmis" for c in hmis}
    if not all(p in ctx.filled for p in swap.values()):
        return None
    out = {**spec, "id": figure.id + PREV}
    for key in ("numerator", "denominator"):
        if spec.get(key) in swap:
            out[key] = swap[spec[key]]
    return out


def _columns_needed(ctx: Context, specs: list[dict]) -> list[str]:
    wanted = {"unique_id", fr.STATE, fr.DISTRICT, "year", *fr.HMIS_TIME}
    for dim in ctx.dims.values():
        wanted.update(dim["columns"])
    for spec in specs:
        wanted.update(c for c in (spec.get("numerator"), spec.get("denominator")) if c)
    return [c for c in ctx.df.columns if c in wanted]


def _state_year(ctx: Context, column: str, year: str | None) -> str | None:
    rows = ctx.state_df[ctx.state_df[column].notna()] if column in ctx.state_df.columns else ctx.state_df.iloc[0:0]
    years = sorted({str(y) for y in rows["year"].dropna()}) if len(rows) else []
    if not years:
        return None
    return year if year in years else years[-1]


def _state_figures(ctx: Context, column: str, year: str | None) -> dict[str, float]:
    """{state: the source's own state figure} for one year."""
    if ctx.state_df.empty or column not in ctx.state_df.columns or year is None:
        return {}
    rows = ctx.state_df[(ctx.state_df["year"].astype(str) == year) & ctx.state_df[column].notna()]
    return {r[fr.STATE]: float(r[column]) for _, r in rows.iterrows()}


@dataclass
class ScopeValues:
    """Per-place values of some figures for one scope (India or a state) and period."""
    level: str                                   # "state" | "district": level of the places
    overall: dict[str, float | None]
    previous: dict[str, float | None]
    places: dict[str, dict[str, float | None]]
    previous_places: dict[str, dict[str, float | None]]
    parent: dict[str, float | None]              # India value when the scope is a state
    reporting: dict[str, int]
    prev_mode: dict[str, str | None]             # "columns" | "slice" | "state_year" | None
    place_states: dict[str, str] = field(default_factory=dict)       # district level at India
    parent_places: dict[str, dict[str, float | None]] = field(default_factory=dict)  # states, when scope is a state
    sub_places: list[str] = field(default_factory=list)


def scope_values(ctx: Context, current: fr.Slice, place: str | None,
                 figures: list[figs.Figure], level: str | None = None) -> ScopeValues:
    """Values per place for one scope. `level=None`: states at India, districts in a
    state. `level="district"` at India: every district, named "<district>, <state>".
    All aggregation is the explorer's; live feeds' state figures are the sources' own."""
    previous = fr.previous_slice(ctx.slices, current)
    district_india = level == "district" and not place
    sub = "district" if (place or district_india) else "state"
    filters = {"state": [place]} if place else {}
    year = current.year
    place_states: dict[str, str] = {}
    parent_places: dict[str, dict] = {}

    # Which previous each figure uses.
    prev_mode: dict[str, str | None] = {}
    prev_specs: list[dict] = []
    for f in figures:
        if f.difference:
            continue
        if f.state_only:
            prev_mode[f.id] = "state_year"
        elif f.census_only:
            prev_mode[f.id] = None
        elif (spec := _prev_spec(ctx, f)) is not None:
            prev_mode[f.id] = "columns"
            prev_specs.append(spec)
        elif previous is not None:
            prev_mode[f.id] = "slice"
        else:
            prev_mode[f.id] = None
    specs = [f.spec for f in figures if f.spec]

    values: dict[str, dict] = {"overall": {}, "groups": {}}       # id -> value / {name: value}
    prev_values: dict[str, dict] = {"overall": {}, "groups": {}}
    reporting: dict[str, int] = {}
    india: dict[str, float | None] = {}
    sub_places: list[str] = []

    if ctx.df is not None and specs:
        df = ctx.df[_columns_needed(ctx, specs + prev_specs)]
        pair = "uid" if "uid" in ctx.dims else None

        def run(time, flt, group_by, spec_list):
            return explorer.aggregate(df, spec_list, ctx.sources, ctx.dims, flt, time=time,
                                      group_by=group_by, pair_on=pair)

        group_by = ["state", "district"] if district_india else [sub]

        def key_of(g):
            if district_india:
                name = f"{g['key']['district']}, {g['key']['state']}"
                place_states[name] = g["key"]["state"]
                return name
            return g["key"][sub]

        if district_india:
            pairs = df[[fr.DISTRICT, fr.STATE]].dropna().drop_duplicates()
            sub_places = sorted(f"{d}, {s}" for d, s in pairs.itertuples(index=False) if d and s)
        else:
            scoped = df[df[fr.STATE] == place] if place else df
            column = fr.DISTRICT if place else fr.STATE
            sub_places = sorted({n for n in scoped[column].dropna().unique() if n})

        cur = run(current.time, filters, group_by, specs + prev_specs)
        for spec in specs + prev_specs:
            target = prev_values if spec["id"].endswith(PREV) else values
            fid = spec["id"].removesuffix(PREV)
            target["overall"][fid] = cur["overall"][spec["id"]]["value"]
            if not spec["id"].endswith(PREV):
                reporting[fid] = cur["overall"][spec["id"]]["reporting"]
            target["groups"][fid] = {key_of(g): g["kpis"][spec["id"]]["value"] for g in cur["groups"]}
        slice_prev = [f.spec for f in figures if prev_mode.get(f.id) == "slice"]
        if slice_prev and previous is not None:
            old = run(previous.time, filters, group_by, slice_prev)
            for spec in slice_prev:
                prev_values["overall"][spec["id"]] = old["overall"][spec["id"]]["value"]
                prev_values["groups"][spec["id"]] = {key_of(g): g["kpis"][spec["id"]]["value"]
                                                     for g in old["groups"]}
        if place:
            nat = run(current.time, {}, ["state"], specs)
            # A national value only means something when other states report it too:
            # a Meghalaya-only source's "India" would just be Meghalaya again.
            states_with = {s["id"]: sum(1 for g in nat["groups"] if not fmt.missing(g["kpis"][s["id"]]["value"]))
                           for s in specs}
            india = {s["id"]: nat["overall"][s["id"]]["value"] if states_with[s["id"]] >= 2 else None
                     for s in specs}
            parent_places = {s["id"]: {g["key"]["state"]: g["kpis"][s["id"]]["value"] for g in nat["groups"]}
                             for s in specs}

    # Live feeds' own state figures: state-only figures, and the state level of
    # drill-down feeds (never summed from districts).
    for f in figures:
        if f.difference or f.derived or f.added or not f.columns or not figure_kinds.is_table_figure(f.columns[0]):
            continue  # a derived or added rate's first column is its numerator, not the rate
        column = f.columns[0]
        y = _state_year(ctx, column, year)
        if y is None:
            continue
        states = _state_figures(ctx, column, y)
        if not states:
            continue
        old_states = _state_figures(ctx, column, fr.previous_year(y))
        total = sum(states.values()) if f.kind == "count" else None
        old_total = sum(old_states.values()) if f.kind == "count" and old_states else None
        if district_india:
            continue  # the sources' own state figures have no district places
        if place:
            values["overall"][f.id] = states.get(place)
            prev_values["overall"][f.id] = old_states.get(place)
            india[f.id] = total if len(states) >= 2 else None
            if f.state_only:
                values["groups"][f.id], prev_values["groups"][f.id] = {}, {}
        else:
            if f.kind == "count" or f.state_only:  # a rate's India value is never a sum of states
                values["overall"][f.id], prev_values["overall"][f.id] = total, old_total
            values["groups"][f.id], prev_values["groups"][f.id] = states, old_states
            sub_places = sorted(set(sub_places) | set(states))
        reporting[f.id] = len(states)
        prev_mode[f.id] = "state_year" if old_states else None

    for f in figures:
        if f.difference:
            a, b = f.difference
            for store in (values, prev_values):
                store["overall"][f.id] = _minus(store["overall"].get(a), store["overall"].get(b))
                ga, gb = store["groups"].get(a, {}), store["groups"].get(b, {})
                store["groups"][f.id] = {k: _minus(ga.get(k), gb.get(k)) for k in set(ga) | set(gb)}
            india[f.id] = _minus(india.get(a), india.get(b)) if place else None
            prev_mode[f.id] = None

    # A running total with no period of its own (a live feed read "as published")
    # can't be compared year on year: its numbers have been adding up since the
    # source started, so a "change versus last year" would be false.
    for f in figures:
        if _no_change(f):
            prev_mode[f.id] = None

    return ScopeValues(level=sub, overall=values["overall"], previous=prev_values["overall"],
                       places=values["groups"], previous_places=prev_values["groups"],
                       parent={k: v for k, v in india.items()} if place else {},
                       reporting=reporting, prev_mode=prev_mode, place_states=place_states,
                       parent_places=parent_places, sub_places=sub_places)


# --- the summary --------------------------------------------------------------

def build(ctx: Context, slice_key: str | None, place: str | None,
          card_ids: list[str] | None, headline_id: str | None) -> dict:
    by_id = ctx.by_id
    current = fr.find_slice(ctx.slices, slice_key)
    if current is None:
        raise SummaryError(f"Unknown period '{slice_key}'.")
    if place and place not in ctx.places():
        raise SummaryError(f"No data for '{place}' in survey {ctx.survey_id}.")
    cards = [c for c in (card_ids or figs.default_cards(ctx.figures)) if c in by_id][:figs.MAX_CARDS]
    headline = headline_id if headline_id in by_id else figs.default_headline(ctx.figures, cards)
    if headline is None:
        raise SummaryError(f"Survey {ctx.survey_id} has no figures to report on.")
    wanted = list(dict.fromkeys(cards + [headline]))
    for fid in list(wanted):
        if by_id[fid].difference:
            wanted += [p for p in by_id[fid].difference if p not in wanted]
    figures = [by_id[i] for i in wanted]
    previous = fr.previous_slice(ctx.slices, current)
    sub = "district" if place else "state"
    filters = {"state": [place]} if place else {}

    sv = scope_values(ctx, current, place, figures)
    values = {"overall": sv.overall, "groups": sv.places}
    prev_values = {"overall": sv.previous, "groups": sv.previous_places}
    reporting, india, prev_mode, sub_places = sv.reporting, sv.parent, sv.prev_mode, sv.sub_places
    state_rank = None
    if place and by_id[headline].spec:
        ranked = [(n, v) for n, v in sv.parent_places.get(headline, {}).items() if not fmt.missing(v)]
        state_rank = _rank(ranked, place, by_id[headline].direction)

    trend = _trend(ctx, current, filters, figures, by_id[headline])

    cards_out = []
    for fid in cards:
        f = by_id[fid]
        value = values["overall"].get(fid)
        prev = prev_values["overall"].get(fid) if prev_mode.get(fid) else None
        delta = change_of(value, prev, f.change_kind)
        card = {**f.public(), "value": value, "value_text": fmt.value(value, f.unit, short=True),
                "previous": prev, "change": delta, "change_kind": f.change_kind,
                "change_text": fmt.change(delta, f.unit, f.change_kind) if delta is not None else None,
                "verdict": verdict_of(delta, f.direction), "reporting": reporting.get(fid),
                "fixed_reference": f.census_only, "previous_source": prev_mode.get(fid),
                "spark": trend["sparks"].get(fid, [])}
        if place:
            card["india"] = india.get(fid)
        if f.unit == "%" and not fmt.missing(value) and value > 100:
            card["flag"] = ("Above 100%: HMIS counts services against an estimated base, "
                            "so read this as reporting intensity, not coverage.")
        cards_out.append(card)

    groups = _groups(sub_places, figures, values, prev_values, prev_mode, by_id[headline], cards)
    h = by_id[headline]
    summary = {
        "survey_id": ctx.survey_id,
        "scope": {"type": "state" if place else "india", "name": place or "All India",
                  "sub_level": sub},
        "period": current.public(),
        "previous_period": previous.public() if previous else None,
        "previous_label": _previous_label(current, previous, prev_mode.get(headline)),
        "headline": {**h.public(), "value": values["overall"].get(headline),
                     "india": india.get(headline) if place else None, "rank": state_rank,
                     "definition": definition(h)},
        "cards": cards_out,
        "trend": trend["series"],
        "groups": groups,
        "movers": _movers(groups, h),
        "heatmap": _with_map(_heatmap(groups, [by_id[c] for c in cards]), place),
        "comparison": [{"id": c["id"], "label": c["label"], "unit": c["unit"], "kind": c["kind"],
                        "value": c["value"], "india": c.get("india")} for c in cards_out] if place else [],
        "meta": {"generated_at": datetime.now(IST).strftime("%d %b %Y, %I:%M %p IST"),
                 "merged_at": ctx.merged_at,
                 "sources": sorted({f.group for f in figures if f.group != "Other"} or {"Other"}),
                 "files": figs.uploaded_files(figures),
                 "sub_places": len(sub_places), "unmatched": _unmatched_in(ctx.unmatched, place)},
    }
    summary["insights"] = ins.build(summary, by_id)
    return summary


def _minus(a, b):
    return None if fmt.missing(a) or fmt.missing(b) else round(float(a) - float(b), 4)


def _rank(pairs: list[tuple[str, float]], place: str, direction: str) -> dict | None:
    if len(pairs) < 2 or direction == "neutral":
        return None
    ordered = sorted(pairs, key=lambda p: p[1], reverse=direction == "up")
    names = [p[0] for p in ordered]
    return {"rank": names.index(place) + 1, "of": len(names)} if place in names else None


def _previous_label(current: fr.Slice, previous: fr.Slice | None, mode: str | None) -> str | None:
    if mode == "columns":
        return f"{fr.previous_year(current.year)} · {fr.period_label(current.period)}" if current.period \
            else fr.previous_year(current.year)
    if mode in ("slice",) and previous:
        return previous.label
    if mode == "state_year":
        return fr.previous_year(current.year)
    return None


def _no_change(f: figs.Figure) -> bool:
    return f.undated and f.period_type == "running_total"


def definition(f: figs.Figure) -> str:
    text = _base_definition(f)
    if (f.derived or f.added) and f.note:
        text = f"{f.label}: {f.note}"
    elif f.period_text:
        text = text.rstrip(".") + f"; {f.period_text}."
    return text


def _base_definition(f: figs.Figure) -> str:
    if f.difference:
        return f"{f.label}: the difference between its two parts."
    spec = f.spec or {}
    if f.state_only:
        return f"{f.label}: the source's own state figures (no district values)."
    if spec.get("aggregation") == "ratio_of_sums":
        return (f"{f.label}: total of the numerator over total of the base across reporting "
                "districts (population-weighted).")
    if spec.get("aggregation") == "mean":
        text = f"{f.label}: average of the district values (not population-weighted)."
        if f.unit == "%" and f.group == "HMIS":
            text += " Values above 100% mean reporting against an estimated base, not coverage."
        return text
    if f.group == "Census":
        return f"{f.label}: sum over districts (Census counted once per district)."
    if figure_kinds.is_table_group(f.group):
        return f"{f.label}: sum over districts, each district counted once per year."
    return f"{f.label}: sum over districts."


def _trend(ctx: Context, current: fr.Slice, filters: dict, figures: list[figs.Figure],
           headline: figs.Figure) -> dict:
    """The headline per period (a line per year) and a sparkline per card."""
    out = {"series": [], "sparks": {}}
    if ctx.df is None or not current.time:
        return out
    specs = [f.spec for f in figures if f.spec and not f.census_only and not _no_change(f)]
    if not specs:
        return out
    df = ctx.df[_columns_needed(ctx, specs)]
    pair = "uid" if "uid" in ctx.dims else None
    points: list[tuple[fr.Slice, dict]] = []
    for s in fr.trend_slices(ctx.slices, current):
        res = explorer.aggregate(df, specs, ctx.sources, ctx.dims, filters, time=s.time, pair_on=pair)
        points.append((s, {k: v["value"] for k, v in res["overall"].items()}))
    if current.period:
        by_year: dict[str, list[dict]] = {}
        for s, vals in points:
            by_year.setdefault(s.year, []).append({"label": fr.period_label(s.period),
                                                   "value": vals.get(headline.id)})
        # The previous year wasn't fetched: HMIS's own previous-year columns give it.
        last_year = fr.previous_year(current.year)
        prev_spec = _prev_spec(ctx, headline)
        if last_year not in by_year and prev_spec is not None:
            prev_df = ctx.df[_columns_needed(ctx, [prev_spec])]
            current_year = [s for s, _ in points if s.year == current.year]
            by_year[last_year] = []
            for s in current_year:
                res = explorer.aggregate(prev_df, [prev_spec], ctx.sources, ctx.dims, filters,
                                         time=s.time, pair_on=pair)
                by_year[last_year].append({"label": fr.period_label(s.period),
                                           "value": res["overall"][prev_spec["id"]]["value"]})
        years = sorted(by_year, key=fr._year_start)
        periods = {p["label"] for pts in by_year.values() for p in pts}
        if len(periods) == 1:  # one period a year: a single year-on-year line
            label = next(iter(periods))
            out["series"].append({"label": f"{headline.label} · {label}",
                                  "points": [{"label": y, "value": by_year[y][0]["value"]} for y in years]})
        else:
            out["series"] = [{"label": y, "points": by_year[y]} for y in years]
        same_year = [(s, v) for s, v in points if s.year == current.year]
    else:
        out["series"].append({"label": headline.label,
                              "points": [{"label": s.label, "value": v.get(headline.id)} for s, v in points]})
        same_year = points
    for spec in specs:
        out["sparks"][spec["id"]] = [{"label": s.label, "value": v.get(spec["id"])} for s, v in same_year]
    return out


def _groups(names: list[str], figures: list[figs.Figure], values: dict, prev_values: dict,
            prev_mode: dict, headline: figs.Figure, cards: list[str]) -> list[dict]:
    rows = []
    for name in names:
        value = values["groups"].get(headline.id, {}).get(name)
        prev = prev_values["groups"].get(headline.id, {}).get(name) if prev_mode.get(headline.id) else None
        delta = change_of(value, prev, headline.change_kind)
        rows.append({"name": name, "value": value, "previous": prev, "change": delta,
                     "verdict": verdict_of(delta, headline.direction),
                     "values": {fid: values["groups"].get(fid, {}).get(name) for fid in cards}})
    reverse = headline.direction != "down"

    def key(row):
        missing = fmt.missing(row["value"])
        return (missing, 0 if missing else (-row["value"] if reverse else row["value"]), row["name"])
    return sorted(rows, key=key)


def _movers(groups: list[dict], headline: figs.Figure, n: int = 5) -> dict:
    moved = [g for g in groups if g["change"] is not None]
    if not moved:
        return {"up": [], "down": []}
    sign = -1 if headline.direction == "down" else 1
    ordered = sorted(moved, key=lambda g: sign * g["change"], reverse=True)
    good = [g for g in ordered if sign * g["change"] > 0][:n]
    bad = [g for g in reversed(ordered) if sign * g["change"] < 0][:n]
    pick = lambda g: {"name": g["name"], "change": g["change"], "value": g["value"], "previous": g["previous"]}
    return {"up": [pick(g) for g in good], "down": [pick(g) for g in bad]}


def _with_map(heat: dict, place: str | None) -> dict:
    """The heatmap plus the map of its places (a state's districts, or India's states)
    when at least two of them have a shape; `off_map` names places with none
    (districts made after 2011, or names the district master doesn't know)."""
    shape = geo.outline(place) if heat.get("rows") else None
    if shape is None:
        return heat
    drawn = {a["name"] for a in shape["areas"]}
    names = [r["name"] for r in heat["rows"]]
    if sum(n in drawn for n in names) < 2:
        return heat
    return {**heat, "map": shape, "off_map": [n for n in names if n not in drawn]}

def _heatmap(groups: list[dict], cards: list[figs.Figure]) -> dict:
    """Places × card figures, each cell scored by its rank among places (0 = worst,
    1 = best; for a neutral figure 1 = highest). A place's score is its average
    cell score, given only when it has values for at least half the figures —
    nimbli's District scoreboard rule."""
    columns = [f for f in cards if any(not fmt.missing(g["values"].get(f.id)) for g in groups)]
    if not columns or len(groups) < 2:
        return {"columns": [], "rows": []}
    scores: dict[str, dict[str, float]] = {}
    for f in columns:
        present = [(g["name"], float(g["values"][f.id])) for g in groups if not fmt.missing(g["values"].get(f.id))]
        if len(present) < 2:
            continue
        ordered = sorted(v for _, v in present)
        span = len(ordered) - 1
        for name, v in present:
            # average rank of ties, scaled to 0..1
            low, high = ordered.index(v), len(ordered) - 1 - ordered[::-1].index(v)
            score = (low + high) / 2 / span
            scores.setdefault(name, {})[f.id] = 1 - score if f.direction == "down" else score
    rows = []
    for g in groups:
        cells = [{"value": g["values"].get(f.id), "score": scores.get(g["name"], {}).get(f.id)} for f in columns]
        have = [c["score"] for c in cells if c["score"] is not None]
        score = round(sum(have) / len(have) * 100) if have and len(have) * 2 >= len(columns) else None
        rows.append({"name": g["name"], "score": score, "cells": cells})
    rows.sort(key=lambda r: (r["score"] is None, -(r["score"] or 0), r["name"]))
    ranked = sum(1 for r in rows if r["score"] is not None)
    return {"columns": [{"id": f.id, "label": f.label, "unit": f.unit, "direction": f.direction} for f in columns],
            "rows": rows, "ranked": ranked}


def _unmatched_in(entries: list, place: str | None) -> list[str]:
    """Unrecognised place names that belong to this report: a state's report lists
    only that state's (and those whose state is unknown); All India lists all."""
    names = set()
    for e in entries:
        name, state = (e, None) if isinstance(e, str) else (e["name"], e.get("state"))
        if place is None or state is None or state == place:
            names.add(name)
    return sorted(names)
