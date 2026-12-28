"""The sector dashboard (spec §5.11): what shows for a figure × place × year.

Every number, sentence and chart choice is made here; the portal only draws. Panels have the ETL
Dashboard's shape (`renderer` apexcharts | leaflet | table with `option` / `map` / `rows`), built
with the ETL's chart builders, so the portal's existing generic chart box draws them. Map outlines
are the ETL's own (`GET /dashboards/maps/{name}.geojson`, same names). Insights are fixed sentences
filled by code; no model writes anything.
"""
from __future__ import annotations

import csv
import io
import math
from collections.abc import Iterator
from dataclasses import dataclass
from functools import lru_cache

import pandas as pd
from sqlalchemy.orm import Session

from app.modules.dashboard.charts import option, point
from app.modules.dashboard.charts import bars, heatmap, map as choropleth
from app.modules.dashboard.charts.palette import ACCENT, NEUTRAL, PALETTE
from app.db.session import SessionLocal
from app.models import Job
from app.models.sectors import SecData, SecValue
from app.modules.sectors import national
from app.modules.sectors.estimates import label

LEVEL_WORDS = {"state": "states", "district": "districts", "other": "places", "india": "places"}
# "last" is no longer a method (22 Dec): kept for builds made before that.
METHOD_WORDS = {"last": "the last year's value carried forward", "line": "the trend of all past years, recent years counting more",
                "fading": "the trend of all past years, recent years counting more, slowing down each year",
                "chronos": "chronos-3-mini, a pretrained forecasting model",
                "sum of parts": "the sum of its parts' estimates"}
MAX_HEAT_ROWS = 40
MAX_INSIGHTS = 5
UNUSUAL_FILL = "#e5e7eb"


class NoDashboard(LookupError):
    pass


class BadChoice(ValueError):
    pass


# --- numbers in words ------------------------------------------------------------------------

def shown(v: float | None, unit: str) -> float | None:
    """The value as people read it: a fraction of 1 is shown as a %."""
    if v is None or (isinstance(v, float) and math.isnan(v)):
        return None
    return v * 100 if unit == "fraction" else v


def _sig(x: float) -> str:
    if x == 0:
        return "0"
    digits = max(0, 2 - math.floor(math.log10(abs(x))))
    return f"{x:.{digits}f}"


def _indian(n: float) -> str:
    s = str(int(round(abs(n))))
    head, tail = s[:-3], s[-3:]
    while len(head) > 2:
        tail = head[-2:] + "," + tail
        head = head[:-2]
    out = (head + "," + tail) if head else tail
    return ("-" if n < 0 else "") + out


def num(v: float | None, unit: str) -> str:
    d = shown(v, unit)
    if d is None:
        return "–"
    if unit in ("fraction", "percent"):
        return f"{_sig(d)}%"
    if abs(d) >= 1000 or float(d).is_integer():
        return _indian(d)                    # whole numbers without decimals: 20, not 20.0
    return _sig(d)


def mark(unit: str) -> str:
    return "%" if unit in ("fraction", "percent") else ""


def _points(a: float, b: float, unit: str) -> str:
    """b − a in words: points for shares, % change otherwise."""
    if unit in ("fraction", "percent"):
        return f"{_sig(abs(shown(b, unit) - shown(a, unit)))} points"
    return f"{_sig(abs((b - a) / a * 100))}%" if a else "–"


def _direction(a: float, b: float, unit: str = "number") -> str:
    """up | down | unchanged (equal as shown: a flat estimate is never called "down")."""
    if num(a, unit) == num(b, unit):
        return "unchanged"
    return "up" if b > a else "down"


def _change(a: float, b: float, unit: str) -> str:
    """"down 0.0173 points from 0.407%", or "unchanged from 0.407%"."""
    word = _direction(a, b, unit)
    return f"unchanged from {num(a, unit)}" if word == "unchanged" else f"{word} {_points(a, b, unit)} from {num(a, unit)}"


def _ordinal(n: int) -> str:
    suffix = "th" if 10 <= n % 100 <= 20 else {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")
    return f"{n}{suffix}"


# --- the build's data ------------------------------------------------------------------------

@dataclass
class Build:
    id: str                 # the build's job id
    status: str             # succeeded | partial
    finished_at: str | None
    model: dict


def current(db: Session, data: SecData) -> Build:
    job = db.get(Job, data.current_job_id) if data.current_job_id else None
    if job is None or not data.model:
        raise NoDashboard("This data has no dashboard yet.")
    return Build(job.id, (job.result or {}).get("status") or job.status,
                 job.finished_at.isoformat() if job.finished_at else None, data.model)


@lru_cache(maxsize=64)
def _values(job_id: str, keys: tuple[str, ...]) -> pd.DataFrame:
    db = SessionLocal()
    try:
        rows = (db.query(SecValue.figure_key, SecValue.place, SecValue.period, SecValue.start_year, SecValue.value,
                         SecValue.low, SecValue.high, SecValue.kind, SecValue.unusual)
                .filter(SecValue.job_id == job_id, SecValue.figure_key.in_(keys)).all())
    finally:
        db.close()
    return pd.DataFrame(rows, columns=["figure_key", "place", "period", "start_year", "value", "low", "high",
                                       "kind", "unusual"])


def values(build: Build, keys: list[str]) -> pd.DataFrame:
    return _values(build.id, tuple(sorted(set(keys))))


# --- filters ---------------------------------------------------------------------------------

def _periods(build: Build) -> tuple[list[str], list[str]]:
    years = build.model.get("summary", {}).get("years") or {}
    figs = build.model.get("figures", {})
    actual = sorted({p for f in figs.values() for p in (f.get("periods") or [])})
    est = sorted({y for f in figs.values() for y in ((f.get("estimate") or {}).get("years") or [])
                  if (f.get("estimate") or {}).get("method")})
    return actual or ([years["first"], years["last"]] if years else []), est


def filters(build: Build) -> dict:
    figs = build.model.get("figures", {})
    totals = build.model.get("totals", {})
    groups: dict[str, list] = {}
    for key, f in figs.items():
        groups.setdefault(f["measure"], []).append(
            {"key": key, "name": f["name"], "unit": f["unit"], "categories": f.get("categories") or {},
             "is_total": key in totals, "parts": totals.get(key) or [], "snapshot": f.get("snapshot", False)})
    places: dict[str, list] = {}
    for name, p in build.model.get("places", {}).items():
        places.setdefault(p["level"], []).append({"name": name, "on_map": bool(p.get("on_map"))})
    order = ["india", "state", "district", "other"]
    actual, est = _periods(build)
    default_fig = next(iter(totals), None) or next(iter(figs), None)
    names = build.model.get("places", {})
    # A place the default figure has values for (India when it does), so the first screen answers.
    default_place = (figs.get(default_fig) or {}).get("top_place") or \
        ("India" if "India" in names else next(iter(sorted(names)), None))
    return {
        "figures": [{"name": m, "items": sorted(items, key=lambda i: (not i["is_total"], i["name"]))}
                    for m, items in groups.items()],
        "places": [{"level": lv, "items": sorted(places[lv], key=lambda i: i["name"])} for lv in order if lv in places],
        "years": actual, "estimate_years": est,
        "default": {"figure": default_fig, "place": default_place, "year": actual[-1] if actual else None},
    }


# --- the view --------------------------------------------------------------------------------

def _panel(key: str, type_: str, title: str, why: str, *, figures: list[str], option_: dict | None = None,
           map_: dict | None = None, rows: list | None = None, size: str = "half", height: int = 360,
           maps: list[str] | None = None) -> dict:
    renderer = "leaflet" if map_ is not None else ("apexcharts" if option_ is not None else "table")
    out = {"key": key, "type": type_, "section": "explore", "renderer": renderer, "title": title, "why": why,
           "figures": figures, "size": size, "height": height, "alternatives": [], "interactions": {},
           "flags": [], "maps": maps or []}
    if option_ is not None:
        out["option"] = {**option_, "chart": {**option_.get("chart", {}), "height": height}}
    if map_ is not None:
        out["map"] = map_
    if rows is not None:
        out["rows"] = rows
    return out


def _less_certain(fig: dict, place: str) -> str | None:
    side = ((fig.get("estimate") or {}).get("less_certain") or {}).get(place)
    return f"Less certain: this is {side} than {place}'s own recent years point to." if side else None


def _runs(years: list[str], unusual: set[str]) -> list[tuple[str, str]]:
    out, start, prev = [], None, None
    for y in years:
        if y in unusual:
            start = start or y
            prev = y
        elif start:
            out.append((start, prev))
            start = None
    if start:
        out.append((start, prev))
    return out


def with_gaps(periods: list[str], starts: list, kind: str | None) -> list[str]:
    """The years with every missing one between them put back, so a chart shows a gap there instead of
    joining the years on either side. `starts`: each period's first year."""
    if kind not in ("calendar", "financial") or any(s is None or pd.isna(s) for s in starts):
        return list(periods)
    named = {int(s): p for s, p in zip(starts, periods)}
    if len(named) < len(periods):                    # two periods start in one year (part years): as they are
        return list(periods)
    return [named.get(y) or label(y, kind) for y in range(min(named), max(named) + 1)]


def _trend(fig: dict, mine: pd.DataFrame, unusual: set[str]) -> dict | None:
    act = mine[mine["kind"] == "actual"].sort_values("start_year")
    est = mine[mine["kind"] == "estimate"].sort_values("start_year")
    if len(act) < 2:
        return None
    unit = fig["unit"]
    known = pd.concat([act, est])
    cats = with_gaps(list(known["period"]), list(known["start_year"]), fig.get("period_kind"))
    n_act = len(act)

    def line_of(name: str, vals: list, at_actual: bool) -> dict:
        data, at = [], dict(zip(known["period"], vals))
        for c in cats:
            v = at.get(c)
            y = None if v is None else round(shown(v, unit), 6)
            data.append(point(c, y, tip=None if y is None else f"{name} ({c}): {num(v, unit)}"))
        return {"name": name, "data": data}

    pad = [None] * len(est)
    series = [line_of("Actual", list(act["value"]) + pad, True)]
    colours, widths, dashes = [ACCENT], [2.5], [0]
    if act["low"].notna().any():
        series += [line_of("Low (in the file)", list(act["low"].where(act["low"].notna(), None)) + pad, True),
                   line_of("High (in the file)", list(act["high"].where(act["high"].notna(), None)) + pad, True)]
        colours += [NEUTRAL, NEUTRAL]
        widths += [1, 1]
        dashes += [3, 3]
    if len(est):
        joint = [None] * (n_act - 1) + [act["value"].iloc[-1]]
        series += [line_of("Estimate", joint + list(est["value"]), False),
                   line_of("Likely low", joint + list(est["low"]), False),
                   line_of("Likely high", joint + list(est["high"]), False)]
        colours += [PALETTE[1], NEUTRAL, NEUTRAL]
        widths += [2.5, 1.5, 1.5]
        dashes += [6, 2, 2]
    shade = [{"x": a, "x2": b, "fillColor": UNUSUAL_FILL, "opacity": 0.5,
              "label": {"text": "unusual", "borderWidth": 0, "style": {"background": "transparent"}}}
             for a, b in _runs(list(act["period"]), unusual)]
    return option("line", series, tips=True, value_axis="y", unit=mark(unit), colors=colours,
                  stroke={"width": widths, "curve": "straight", "dashArray": dashes}, markers={"size": 3},
                  legend={"show": True, "position": "top"},
                  tooltip={"enabled": True, "shared": True, "intersect": False},
                  annotations={"xaxis": shade})


def _level_of(build: Build, place: str) -> str:
    return build.model["places"][place]["level"]


def _peers(build: Build, place: str) -> tuple[str, list[str]]:
    """The places a place is compared with: its own level (India → the states)."""
    level = _level_of(build, place)
    level = "state" if level == "india" else level
    return level, [n for n, p in build.model["places"].items() if p["level"] == level]


def _unusual(build: Build, fig: dict) -> dict:
    """{years, note} for this figure; builds made before 23 Dec have one answer for every figure."""
    return fig.get("unusual") or build.model.get("unusual") or {}


def view(build: Build, figure: str | None, place: str | None, year: str | None) -> dict:
    model = build.model
    figs, totals = model.get("figures", {}), model.get("totals", {})
    defaults = filters(build)["default"]
    figure = figure or defaults["figure"]
    place = place or defaults["place"]
    if figure not in figs:
        raise BadChoice("Unknown figure.")
    if place not in model.get("places", {}):
        raise BadChoice("Unknown place.")
    fig = figs[figure]
    unit = fig["unit"]
    parts = totals.get(figure) or []
    data = values(build, [figure, *parts])
    mine_all = data[data["figure_key"] == figure]
    mine = mine_all[mine_all["place"] == place]
    act = mine[mine["kind"] == "actual"].sort_values("start_year")
    if act.empty:
        raise BadChoice("No values for this figure at this place.")
    periods = [p for p in act["period"] if p is not None and not (isinstance(p, float) and math.isnan(p))]
    if not periods:
        year = None                          # a snapshot: one value per place, no years
    else:
        year = year or periods[-1]
        if year not in periods:
            raise BadChoice("No value for this year.")
    odd = _unusual(build, fig)
    unusual = set(odd.get("years") or [])
    level, peers = _peers(build, place)
    at_year = _at(mine_all[mine_all["kind"] == "actual"], year).set_index("place")["value"]

    cards = _cards(fig, place, year, act, mine, at_year, peers, level)
    panels = []
    trend = _trend(fig, mine, unusual)
    if trend:
        panels.append(_panel("explore.trend", "trend", f"{fig['name']} in {place} over time",
                             "years → line; estimates dashed with their range; unusual years shaded",
                             figures=[figure], option_=trend, size="full", height=380))
    ranking = _ranking(fig, figure, place, year, at_year, peers, level)
    if ranking:
        panels.append(ranking)
    m = _map(build, fig, figure, place, year, at_year, level)
    if m:
        panels.append(m)
    insights = []
    if parts:
        panels += _parts(build, fig, figure, parts, data, place, year, level)
    insights = _insights(build, fig, figure, parts, data, place, year, act, mine, at_year, peers, level, unusual)
    made = national.note(fig, place)
    notes = [made] if made else []
    if odd.get("note"):
        notes.append(odd["note"])
    est = fig.get("estimate") or {}
    if est.get("method") == "sum of parts":
        notes.append(f"Estimates for {fig['name']}: the sum of its parts' estimates, each part's method chosen by "
                     "testing several methods on this data's own past years. The range adds up the parts' ranges, "
                     "so it is wider than needed.")
    elif est.get("method"):
        notes.append(f"Estimates for {fig['name']}: {METHOD_WORDS.get(est['method'], est['method'])}, chosen by "
                     "testing several methods on this data's own past years. The range holds the real value about "
                     "8 times in 10.")
    if (est.get("less_certain") or {}).get(place):
        notes.append(_less_certain(fig, place) + " Read it with extra care.")
    if est.get("reason"):
        notes.append(f"No estimates for {fig['name']}: {est['reason']}.")
    return {"figure": {"key": figure, "name": fig["name"], "unit": unit, "shown_as": mark(unit) or None,
                       "is_total": bool(parts)},
            "place": {"name": place, "level": _level_of(build, place), "label": national.label(fig, place), "note": made},
            "year": year, "warnings": (model.get("summary") or {}).get("warnings") or [],
            "cards": cards, "insights": insights, "panels": panels, "notes": notes,
            "meta": {"build_id": build.id, "built_at": build.finished_at, "build_status": build.status}}


def _at(rows: pd.DataFrame, year: str | None) -> pd.DataFrame:
    """Rows of one year; a snapshot's rows when year is None."""
    return rows[rows["period"].isna()] if year is None else rows[rows["period"] == year]


def _in(year: str | None) -> str:
    return f", {year}" if year else ""


def _rank_text(place: str, at_year: pd.Series, peers: list[str], level: str) -> tuple[int, int] | None:
    ranked = at_year[at_year.index.isin(peers)].sort_values(ascending=False)
    if place not in ranked.index or len(ranked) < 2:
        return None
    return list(ranked.index).index(place) + 1, len(ranked)


def _cards(fig, place, year, act, mine, at_year, peers, level) -> list[dict]:
    unit = fig["unit"]
    row = _at(act, year).iloc[0]
    v = float(row["value"])
    rng = None
    if pd.notna(row["low"]) and pd.notna(row["high"]):
        rng = {"low": shown(row["low"], unit), "high": shown(row["high"], unit),
               "text": f"{num(row['low'], unit)} – {num(row['high'], unit)}"}
    cards = [{"key": "value", "label": f"{fig['name']}, {national.label(fig, place)}{_in(year)}", "value": shown(v, unit),
              "text": num(v, unit), "range": rng}]
    before = act[act["start_year"] < row["start_year"]] if year else act.iloc[0:0]
    if len(before):
        p = before.iloc[-1]
        cards.append({"key": "previous", "label": f"Since {p['period']}", "value": shown(v - p["value"], unit),
                      "text": _change(p["value"], v, unit)})
        f0 = act.iloc[0]
        if f0["period"] != p["period"]:
            cards.append({"key": "first", "label": f"Since {f0['period']}", "value": shown(v - f0["value"], unit),
                          "text": _change(f0["value"], v, unit)})
    rank = _rank_text(place, at_year, peers, level)
    if rank:
        cards.append({"key": "rank", "label": f"Among {LEVEL_WORDS[level]}{_in(year)}", "value": rank[0],
                      "text": f"{_ordinal(rank[0])} highest of {rank[1]} {LEVEL_WORDS[level]}"})
    est = mine[mine["kind"] == "estimate"].sort_values("start_year")
    if len(est):
        last_act = act.iloc[-1]
        e = est.iloc[-1]
        cards.append({"key": "estimate", "label": f"Estimate for {e['period']}", "period": e["period"],
                      "value": shown(e["value"], unit),
                      "range": {"low": shown(e["low"], unit), "high": shown(e["high"], unit)},
                      "text": f"{num(e['value'], unit)} in {e['period']}, "
                              f"{_direction(last_act['value'], e['value'], unit)} from {num(last_act['value'], unit)} in "
                              f"{last_act['period']}; likely between {num(e['low'], unit)} and "
                              f"{num(e['high'], unit)} (about 8 in 10)"})
    return cards


def _ranking(fig, figure, place, year, at_year, peers, level) -> dict | None:
    unit, better = fig["unit"], fig.get("direction")
    ranked = at_year[at_year.index.isin(peers)].sort_values(ascending=better == "lower")
    if len(ranked) < 2:
        return None
    items = [{"name": n, "value": round(shown(v, unit), 6), "text": num(v, unit), "tip": f"{n}: {num(v, unit)}",
              "filter": {"place": n}} for n, v in ranked.items()]
    made = fig.get("india")
    ref = (("States' average " if made else "India ") + num(at_year["India"], unit), round(shown(at_year["India"], unit), 6)) \
        if "India" in at_year.index and not (made and made["how"] == "total") else None
    return _panel("explore.ranking", "ranking", f"{fig['name']}: {LEVEL_WORDS[level]}{_in(year)}",
                  "places of the same level, " + (f"best first ({better} is better)" if better else "highest first"),
                  figures=[figure],
                  option_=bars.ranked_bars(items, mark(unit), ref, highlight=place),
                  height=max(300, 26 * len(items) + 60))


def _map(build, fig, figure, place, year, at_year, level) -> dict | None:
    places = build.model["places"]
    if level not in ("state", "district"):
        return None
    if level == "state":
        name = "in-states"
        members = [n for n, p in places.items() if p["level"] == "state"]
        outline = lambda p: p.get("state")  # noqa: E731
    else:
        sid = places[place].get("state_id")
        name = f"in-{sid}-districts"
        members = [n for n, p in places.items() if p["level"] == "district" and p.get("state_id") == sid]
        outline = lambda p: p.get("district")  # noqa: E731
    on = [n for n in members if places[n].get("on_map") and n in at_year.index]
    if len(on) < 2:
        return None
    unit = fig["unit"]
    items = [{"name": outline(places[n]), "value": round(shown(at_year[n], unit), 6),
              "tip": f"{n}: {num(at_year[n], unit)}", "filter": {"place": n}} for n in on]
    payload = choropleth.choropleth(name, items, [i["value"] for i in items], lambda v: f"{_sig(v)}{mark(unit)}")
    payload["off_map"] = sorted(n for n in at_year.index if n not in on and places.get(n, {}).get("level") != "india")
    return _panel("explore.map", "map", f"{fig['name']} by {LEVEL_WORDS[level][:-1]}{_in(year)}",
                  "places that match Indian states or districts → shaded map", figures=[figure], map_=payload,
                  maps=[name], height=440)


def _part_names(build: Build, figure: str, parts: list[str]) -> dict[str, str]:
    figs = build.model["figures"]
    dim = next((a.get("dimension") for a in build.model.get("arrows", []) if a.get("to") == figure), None)
    return {p: str((figs[p].get("categories") or {}).get(dim) or figs[p]["name"]) for p in parts}


def _parts(build, fig, figure, parts, data, place, year, level) -> list[dict]:
    unit = fig["unit"]
    names = _part_names(build, figure, parts)
    at = _at(data[data["kind"] == "actual"], year)
    here = at[(at["place"] == place) & at["figure_key"].isin(parts)].set_index("figure_key")["value"]
    total = at[(at["place"] == place) & (at["figure_key"] == figure)]["value"]
    if here.empty or total.empty or not total.iloc[0]:
        return []
    t = float(total.iloc[0])
    items = [{"name": names[k], "value": round(shown(v, unit), 6), "text": f"{v / t * 100:.0f}% · {num(v, unit)}",
              "tip": f"{names[k]}: {num(v, unit)}, {v / t * 100:.1f}% of {fig['name']}"}
             for k, v in here.sort_values(ascending=False).items()]
    complete = len(here) == len(parts) and abs(float(here.sum()) - t) <= 0.005 * abs(t)
    why = ("a total and its parts (they add up exactly)" if complete else
           "a total and its parts (some parts have no value here, so the shares don't reach 100%)")
    out = [_panel("explore.parts", "parts", f"What {fig['name']} is made of in {place}{_in(year)}",
                  why, figures=[figure, *parts],
                  option_=bars.breakdown_bars(items, mark(unit), False), height=max(300, 26 * len(items) + 60))]
    peers = _peers(build, place)[1]
    grid = at[at["figure_key"].isin(parts) & at["place"].isin(peers)].pivot_table(
        index="place", columns="figure_key", values="value", aggfunc="first")
    tot = at[(at["figure_key"] == figure) & at["place"].isin(peers)].set_index("place")["value"]
    rows = list(tot.sort_values(ascending=False).index[:MAX_HEAT_ROWS])
    rows = [r for r in rows if r in grid.index]
    cols = [k for k in here.sort_values(ascending=False).index if k in grid.columns]
    if len(rows) >= 2 and len(cols) >= 2:
        cells = []
        for x, k in enumerate(cols):
            col = grid.loc[rows, k]
            lo, hi = col.min(), col.max()
            for y, r in enumerate(rows):
                v = col[r]
                if pd.isna(v):
                    continue
                score = 50.0 if hi == lo else (v - lo) / (hi - lo) * 100
                cells.append({"x": x, "y": y, "score": round(score, 1), "text": num(v, unit),
                              "tip": f"{r}, {names[k]}: {num(v, unit)}", "filter": {"place": r}})
        out.append(_panel("explore.parts_heatmap", "parts_heatmap", f"{fig['name']} by part and place{_in(year)}",
                          "places × parts; shading within each part (darker = higher)", figures=[figure, *parts],
                          option_=heatmap.place_indicator_heatmap(rows, [{"label": names[k]} for k in cols], cells),
                          size="full", height=max(320, 22 * len(rows) + 140)))
    return out


# --- insights ----------------------------------------------------------------------------------

def _insight(kind: str, figure: str, text: str, numbers: list, weight: float) -> dict:
    return {"key": kind, "figure": figure, "text": text, "numbers": numbers, "weight": round(weight, 4)}


def _base_year(act: pd.DataFrame, year_row, unusual: set[str]):
    """The last normal year at least 3 years before the chosen one (2019 for 2023 around COVID)."""
    earlier = act[(act["start_year"] <= year_row["start_year"] - 3) & ~act["period"].isin(unusual)]
    return earlier.iloc[-1] if len(earlier) else None


def _insights(build, fig, figure, parts, data, place, year, act, mine, at_year, peers, level, unusual) -> list[dict]:
    unit, name = fig["unit"], fig["name"]
    short = name.split(" · ")[0]
    row = _at(act, year).iloc[0]
    v = float(row["value"])
    out = []
    before = act[act["start_year"] < row["start_year"]] if year else act.iloc[0:0]
    if len(before):
        p = before.iloc[-1]
        change = (v - p["value"]) / p["value"] * 100 if p["value"] else 0.0
        out.append(_insight("change", figure, f"In {place}, {short} was {num(v, unit)} in {year}, "
                            f"{_change(p['value'], v, unit)} in {p['period']}.",
                            [shown(v, unit), shown(p["value"], unit)], min(1.0, abs(change) / 50)))
    ranked = at_year[at_year.index.isin(peers)].sort_values(ascending=False)
    if place in ranked.index and len(ranked) >= 3:
        pos = list(ranked.index).index(place) + 1
        low_name, low = ranked.index[-1], float(ranked.iloc[-1])
        if low_name != place and low > 0:
            ratio = v / low
            out.append(_insight("rank", figure, f"{place} has the {_ordinal(pos)} highest {short} of {len(ranked)} "
                                f"{LEVEL_WORDS[level]}{' in ' + year if year else ''}; the lowest is "
                                f"{low_name}'s {num(low, unit)}, "
                                f"and {place}'s is {_sig(ratio)}× that.",
                                [pos, len(ranked), shown(low, unit), ratio], min(1.0, (ratio - 1) / 5)))
    if parts:
        names = _part_names(build, figure, parts)
        at = data[(data["kind"] == "actual") & (data["place"] == place)]
        here = _at(at, year).set_index("figure_key")["value"]
        if v:
            big = max(parts, key=lambda k: here.get(k, -math.inf))
            if big in here.index:
                share = here[big] / v * 100
                out.append(_insight("biggest_part", big, f"{names[big]} is {share:.0f}% of {short} in {place}"
                                    + (f" ({year})." if year else "."), [share], min(1.0, share / 100)))
        base = _base_year(act, row, unusual) if year else None
        if base is not None:
            then = at[at["period"] == base["period"]].set_index("figure_key")["value"]
            changes = {k: (here[k] - then[k]) / then[k] * 100 for k in parts
                       if k in here.index and k in then.index and then[k]}
            if len(changes) >= 3:
                falling = [k for k, c in changes.items() if c < 0]
                rising = [k for k, c in changes.items() if c > 0]
                for odd, most, verb, other in ((rising, falling, "rose", "fell"), (falling, rising, "fell", "rose")):
                    if len(most) >= 2 * len(changes) / 3 and odd:
                        k = max(odd, key=lambda q: abs(changes[q]))
                        if abs(changes[k]) >= 5:
                            out.append(_insight("against_parts", k, f"In {place}, {names[k]} {verb} "
                                                f"{abs(changes[k]):.0f}% since {base['period']} "
                                                f"({num(then[k], unit)} → {num(here[k], unit)}) while most other "
                                                f"parts of {short} {other}.", [abs(changes[k])],
                                                min(1.0, abs(changes[k]) / 30)))
    prev_year = before.iloc[-1]["period"] if len(before) else None
    if prev_year:
        then = mine.iloc[0:0]
        allv = data[(data["figure_key"] == figure) & (data["kind"] == "actual")]
        now = allv[allv["period"] == year].set_index("place")["value"]
        then = allv[allv["period"] == prev_year].set_index("place")["value"]
        both = [n for n in peers if n in now.index and n in then.index]
        share = unit in ("fraction", "percent")
        if not share and both:
            # A % change on a tiny base is not news: places below the peers' lower quarter don't compete.
            floor = float(then[both].quantile(0.25))
            both = [n for n in both if then[n] and then[n] >= floor]
        if share:
            moves = {n: shown(now[n], unit) - shown(then[n], unit) for n in both}
        else:
            moves = {n: (now[n] - then[n]) / then[n] * 100 for n in both}
        if len(moves) >= 3:
            fastest = max(moves, key=lambda n: abs(moves[n]))
            c = moves[fastest]
            size = (f"{_sig(abs(c))} points ({num(then[fastest], unit)} → {num(now[fastest], unit)})" if share
                    else f"{abs(c):.0f}% ({num(then[fastest], unit)} → {num(now[fastest], unit)})")
            out.append(_insight("mover", figure, f"Biggest move among {LEVEL_WORDS[level]} since {prev_year}: "
                                f"{fastest}, {'up' if c > 0 else 'down'} {size}.", [abs(c)],
                                min(1.0, abs(c) / (20 if share else 60))))
    est = mine[mine["kind"] == "estimate"].sort_values("start_year")
    if len(est):
        last = act.iloc[-1]
        e = est.iloc[-1]
        change = (e["value"] - last["value"]) / last["value"] * 100 if last["value"] else 0.0
        word = _direction(last["value"], e["value"], unit)
        lead = (f"The estimates for {place} stay level at {num(e['value'], unit)} through {e['period']}"
                if word == "unchanged" else
                f"The estimates for {place} point {word}: {num(e['value'], unit)} by {e['period']}")
        out.append(_insight("estimate", figure, f"{lead} (likely between {num(e['low'], unit)} and "
                            f"{num(e['high'], unit)}), from {num(last['value'], unit)} in {last['period']}."
                            + (f" {_less_certain(fig, place)}" if _less_certain(fig, place) else ""),
                            [shown(e["value"], unit), shown(e["low"], unit), shown(e["high"], unit)],
                            min(1.0, abs(change) / 40)))
    note = _unusual(build, fig).get("note")
    if note and act["period"].isin(unusual).any():
        out.append(_insight("unusual", figure, note[0].upper() + note[1:] + ".",
                            sorted(unusual), 0.15))
    out.sort(key=lambda i: -i["weight"])
    kept, per = [], {}
    for i in out:
        if per.get(i["figure"], 0) >= 2 and i["figure"] != figure:
            continue
        if len(kept) >= MAX_INSIGHTS:
            break
        per[i["figure"]] = per.get(i["figure"], 0) + 1
        kept.append(i)
    return kept


# --- export ------------------------------------------------------------------------------------

_FORMULA = ("=", "+", "-", "@", "\t", "\r")


def _safe(text) -> str:
    """A text cell Excel would run as a formula is written with a leading apostrophe."""
    s = "" if text is None else str(text)
    return "'" + s if s.startswith(_FORMULA) else s


def export_rows(build: Build) -> Iterator[bytes]:
    """Every value and estimate of the build, as CSV (UTF-8 with BOM, read correctly by Excel). It
    opens its own session: the request's is closed before a streamed body is sent."""
    figs, places = build.model.get("figures", {}), build.model.get("places", {})
    buf = io.StringIO()
    w = csv.writer(buf)
    buf.write("\ufeff")
    w.writerow(["figure", "place", "level", "period", "kind", "value", "low", "high", "unit", "unusual", "method",
                "source"])
    yield buf.getvalue().encode("utf-8")
    db = SessionLocal()
    try:
        q = (db.query(SecValue.figure_key, SecValue.place, SecValue.period, SecValue.kind, SecValue.value,
                      SecValue.low, SecValue.high, SecValue.unusual, SecValue.method, SecValue.source)
             .filter(SecValue.job_id == build.id)
             .order_by(SecValue.figure_key, SecValue.place, SecValue.kind, SecValue.start_year).yield_per(5000))
        batch = []
        for k, place, period, kind, v, lo, hi, unusual, method, source in q:
            f = figs.get(k, {})
            batch.append([_safe(f.get("name", k)), _safe(place), places.get(place, {}).get("level", ""),
                          _safe(period), kind, v, "" if lo is None else lo, "" if hi is None else hi,
                          f.get("unit", ""), "yes" if unusual else "", method or "", _safe(source)])
            if len(batch) >= 5000:
                yield _csv(batch)
                batch = []
        if batch:
            yield _csv(batch)
    finally:
        db.close()


def _csv(rows: list[list]) -> bytes:
    buf = io.StringIO()
    csv.writer(buf).writerows(rows)
    return buf.getvalue().encode("utf-8")
