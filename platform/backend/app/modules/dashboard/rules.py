"""Panel rules: which chart, when (spec §7). The rules decide; no model adds or
orders panels. Thresholds are starting values (spec §7.1).

`inputs_for` gathers what the rules need for one indicator in one scope;
`explore_panels` turns it into the Explore section's panels, in rulebook order.
"""
from __future__ import annotations

import dataclasses

from dataclasses import dataclass, field
from functools import lru_cache

from app.constants import district_crosswalk
from app.modules.dashboard import stats, trust
from app.modules.dashboard.charts import bars, boxplot, funnel, heatmap, histogram, line, scatter, treemap
from app.modules.dashboard.charts import map as cmap
from app.modules.dashboard.meaning import Meaning
from app.modules.dashboard.scope import Scope, has_district_level
from app.modules.dashboard_report import fmt, geo
from app.modules.dashboard_report import frame as fr
from app.modules.dashboard_report.figures import Figure
from app.modules.dashboard_report.summary import Context, ScopeValues, scope_values

MIN_PLACES = 5
MIN_DIST = 15
MIN_SHARED = 10
RHO_CROSS = 0.4
DUP_RHO = 0.95
RANK_TRIM = 25
TRIM_EACH = 10
HEAT_PLACES = 40
HEAT_INDICATORS = 12
REL_INDICATORS = 10
MAP_MIN_SHARE = 0.5
BUMP_MAX = 20
MIN_TREND = 3
MIN_PLACE_PERIODS = 4
PAIRED_MAX = 30
SPREAD_STATES, SPREAD_DISTRICTS = 3, 5
MOVERS_EACH = 5
STEPS_MIN, STEPS_MAX = 3, 6
SUM_TOLERANCE = 0.01

ORDER = ("trend", "ytd_trend", "current_vs_previous", "map", "ranking", "share", "movers",
         "distribution", "spread", "place_period", "rank_over_time", "place_indicator",
         "relationship", "cross_section", "breakdown", "funnel", "table")
ALTERNATIVES = {"trend": ["bars"], "ytd_trend": ["bars"], "map": ["ranking"],
                "share": ["bars"], "distribution": ["boxplot"], "funnel": ["bars"]}


@dataclass
class Panel:
    key: str
    type: str
    section: str
    title: str
    why: str
    figures: list[str]
    size: str
    height: int
    option: dict | None = None
    rows: list[dict] | None = None
    alternatives: list[str] = field(default_factory=list)
    interactions: dict = field(default_factory=dict)
    flags: list[dict] = field(default_factory=list)
    maps: list[str] = field(default_factory=list)
    map: dict | None = None            # Leaflet payload (charts/map.py) instead of an option

    @property
    def renderer(self) -> str:
        """What draws it: "apexcharts" (`option`), "leaflet" (`map`) or "table" (`rows`)."""
        if self.map is not None:
            return "leaflet"
        return "apexcharts" if self.option is not None else "table"

    def public(self) -> dict:
        out = {"key": self.key, "type": self.type, "section": self.section, "renderer": self.renderer,
               "title": self.title, "why": self.why, "figures": self.figures, "size": self.size,
               "height": self.height, "alternatives": self.alternatives, "interactions": self.interactions,
               "flags": self.flags, "maps": self.maps}
        if self.option is not None:
            out["option"] = {**self.option, "chart": {**self.option.get("chart", {}), "height": self.height}}
        if self.map is not None:
            out["map"] = self.map
        if self.rows is not None:
            out["rows"] = self.rows
        return out


@dataclass
class Other:
    """Another figure's values in the same scope (for multi-indicator panels)."""
    figure: Figure
    meaning: Meaning
    places: dict[str, float | None]
    overall: float | None = None
    flags: dict[str, list[str]] = field(default_factory=dict)


@dataclass
class Inputs:
    ctx: Context
    scope: Scope
    figure: Figure
    meaning: Meaning
    values: ScopeValues
    trend: list[tuple[fr.Slice, float | None]]
    ytd_windows: list[tuple[str, list[tuple[str, float | None]]]]
    district_values: ScopeValues | None
    place_flags: dict[str, list[str]]
    figure_flags: list[trust.Flag]
    period_places: list[tuple[fr.Slice, dict[str, float | None]]] = field(default_factory=list)
    others: list[Other] = field(default_factory=list)

    @property
    def fid(self) -> str:
        return self.figure.id

    @property
    def places(self) -> dict[str, float | None]:
        return self.values.places.get(self.fid, {}) or {}

    @property
    def flag_types(self) -> set[str]:
        return {f.type for f in self.figure_flags}


# --- gathering ----------------------------------------------------------------

def distinct_slices(ctx: Context, current: fr.Slice) -> list[fr.Slice]:
    """Non-overlapping periods up to the current one: full years (or year-only slices)."""
    full = [s for s in ctx.slices if s.period in (fr.FULL_YEAR, None) and s.main]
    return [s for s in full if fr._year_start(s.year) <= fr._year_start(current.year)][-8:]


def _no_change(figure: Figure, values: ScopeValues) -> bool:
    return figure.undated or (figure.period_type == "running_total"
                              and values.prev_mode.get(figure.id) is None)


def scope_value(sv: ScopeValues, scope: Scope, fid: str) -> float | None:
    if scope.district:
        return (sv.places.get(fid) or {}).get(scope.district)
    return sv.overall.get(fid)


def inputs_for(ctx: Context, scope: Scope, figure: Figure, meaning: Meaning,
               unmatched: list[dict] | None = None, others: list[Other] | None = None) -> Inputs:
    by_id = ctx.by_id
    figs = [figure] + ([by_id[meaning.base]] if meaning.base in by_id and meaning.base != figure.id else [])
    level = "district" if scope.is_india and scope.level == "district" else None
    sv = scope_values(ctx, scope.period, scope.state, figs, level)
    trend, period_places = [], []
    if not _no_change(figure, sv) and not figure.census_only:
        for s in distinct_slices(ctx, scope.period):
            v = sv if s.key == scope.period.key else scope_values(ctx, s, scope.state, [figure], level)
            trend.append((s, scope_value(v, scope, figure.id)))
            period_places.append((s, dict(v.places.get(figure.id) or {})))
    ytd: list[tuple[str, list[tuple[str, float | None]]]] = []
    if scope.period.period and not figure.census_only and not figure.state_only:
        for year in (fr.previous_year(scope.period.year), scope.period.year):
            windows = sorted((s for s in ctx.slices if s.year == year and s.period and s.main),
                             key=lambda s: fr._period_rank(s.period))
            if len(windows) >= 2:
                ytd.append((year, [(fr.period_label(s.period),
                                    scope_value(scope_values(ctx, s, scope.state, [figure], level),
                                                scope, figure.id)) for s in windows]))
    district_values = None
    if scope.is_india and level is None and has_district_level(ctx) and not figure.state_only:
        district_values = scope_values(ctx, scope.period, None, [figure], "district")
    places = sv.places.get(figure.id, {}) or {}
    return Inputs(ctx=ctx, scope=scope, figure=figure, meaning=meaning, values=sv, trend=trend,
                  ytd_windows=[y for y in ytd if any(v is not None for _, v in y[1])],
                  district_values=district_values,
                  place_flags=trust.place_flags(meaning, figure.unit, places),
                  figure_flags=trust.figure_flags(meaning, figure, sv, scope, unmatched or []),
                  period_places=period_places, others=list(others or []))


# --- helpers --------------------------------------------------------------------

def level_word(sv: ScopeValues) -> str:
    return "states" if sv.level == "state" else "districts"


def place_filter(inp: Inputs, name: str) -> dict:
    return filter_for_place(inp.values, inp.scope.state, name)


def filter_for_place(values: ScopeValues, state: str | None, name: str) -> dict:
    """The click filter for a place in a chart: always names the district's state
    (at All India, district names are "<district>, <state>")."""
    if values.level == "state":
        return {"state": name}
    if name in values.place_states:
        return {"state": values.place_states[name], "district": name.rsplit(", ", 1)[0]}
    return {"state": state, "district": name}


def best_first(values: dict[str, float], direction: str) -> list[tuple[str, float]]:
    """Places best to worst (highest first unless lower is better); ties by name."""
    sign = 1 if direction == "down" else -1
    return sorted(values.items(), key=lambda kv: (sign * kv[1], kv[0]))


def _fmt(inp: Inputs, v) -> str:
    return fmt.value(v, inp.figure.unit)


def _change_value(figure: Figure, cur: float, prev: float) -> float | None:
    if figure.change_kind == "pp":
        return cur - prev
    return (cur - prev) / abs(prev) * 100 if prev else None


def _verdict(direction: str, delta: float) -> str:
    if direction == "neutral" or delta == 0:
        return "neutral"
    return "better" if (delta > 0) == (direction == "up") else "worse"


@lru_cache(maxsize=64)
def _outline_names(place: str | None) -> frozenset[str] | None:
    o = geo.outline(place)
    return frozenset(a["name"] for a in o["areas"]) if o else None


def map_name(scope: Scope) -> str | None:
    if scope.state is None:
        return "in-states"
    state = district_crosswalk.lookup_state(scope.state)
    return f"in-{state['state_id']}-districts" if state else None


def _panel(inp: Inputs, type_: str, title: str, why: str, option: dict | None, *, size="half",
           height=360, figures=None, rows=None, interactions=None, flags=True, maps=None) -> Panel:
    return Panel(key=f"explore.{type_}", type=type_, section="explore", title=title, why=why,
                 figures=figures or [inp.fid], size=size, height=height, option=option, rows=rows,
                 alternatives=list(ALTERNATIVES.get(type_, [])), interactions=interactions or {},
                 flags=[f.public() for f in inp.figure_flags] if flags else [], maps=maps or [])


CLICK = {"click": "filter"}


# --- single-figure panels -------------------------------------------------------

def _trend(inp: Inputs, choice: str | None) -> Panel | None:
    if "no_period" in inp.flag_types:
        return None
    points = [(s, v) for s, v in inp.trend if v is not None]
    label = inp.meaning.label
    if len(points) >= MIN_TREND:
        cats = [s.label for s, _ in points]
        vals = [round(v, 4) for _, v in points]
        filters = [{"period": s.key} for s, _ in points]
        if choice == "bars":
            option = bars.grouped_bars(cats, [{"name": inp.scope.name, "values": vals, "filters": filters}])
        else:
            option = line.trend(cats, [{"name": inp.scope.name, "values": vals, "filter_by_index": filters}],
                                inp.figure.unit, None)
        return _panel(inp, "trend", f"{label} over time", f"{len(points)} distinct periods → line", option,
                      interactions=CLICK)
    years = [(y, w) for y, w in inp.ytd_windows if sum(v is not None for _, v in w) >= MIN_TREND]
    if not years:
        return None
    cats = [label for label, _ in max((w for _, w in years), key=len)]
    series = [{"name": y, "values": [dict(w).get(c) for c in cats]} for y, w in years]
    note = "Year to date: each point includes the ones before it"
    option = (bars.grouped_bars(cats, series) if choice == "bars"
              else line.trend(cats, series, inp.figure.unit, note))
    return _panel(inp, "ytd_trend", f"{label}, year to date",
                  f"{len(cats)} year-to-date windows → one line per year", option)


def _current_vs_previous(inp: Inputs) -> Panel | None:
    if "no_period" in inp.flag_types:
        return None
    cur_all = stats.clean(inp.places)
    prev_all = stats.clean(inp.values.previous_places.get(inp.fid, {}) or {})
    overall, previous = scope_value(inp.values, inp.scope, inp.fid), None
    if inp.scope.district:
        previous = prev_all.get(inp.scope.district)
    else:
        previous = inp.values.previous.get(inp.fid)
    distinct = [v for _, v in inp.trend if v is not None]
    if previous is None and len(distinct) != 2:
        return None
    rankable = trust.rankable(cur_all, inp.place_flags)
    shared = [p for p, _ in best_first(rankable, inp.meaning.direction) if p in prev_all]
    if not inp.scope.district and MIN_PLACES <= len(shared) <= PAIRED_MAX:
        cats = shared
        series = [{"name": "Current", "values": [round(cur_all[p], 4) for p in cats],
                   "filters": [place_filter(inp, p) for p in cats]},
                  {"name": "Previous", "values": [round(prev_all[p], 4) for p in cats]}]
        why = f"Previous values for {len(cats)} {level_word(inp.values)} → paired bars"
    else:
        if overall is None or previous is None:
            return None
        cats = [inp.scope.name]
        series = [{"name": "Current", "values": [round(overall, 4)]},
                  {"name": "Previous", "values": [round(previous, 4)]}]
        why = "A previous value exists → paired bars"
    return _panel(inp, "current_vs_previous", f"{inp.meaning.label}: now and before", why,
                  bars.grouped_bars(cats, series), interactions=CLICK)


def _ranking_option(inp: Inputs, items: list[tuple[str, float]], choice: str | None, n_total: int) -> dict:
    ordered = list(items)                     # best first: ApexCharts draws the first bar at the top
    rows = []
    for name, v in ordered:
        rank = 1 + [p for p, _ in items].index(name)
        rows.append({"name": name, "value": round(v, 4), "text": _fmt(inp, v),
                     "tip": f"{name}: {_fmt(inp, v)} · rank {rank} of {n_total}",
                     "filter": place_filter(inp, name)})
    overall = inp.values.overall.get(inp.fid)
    reference = (inp.scope.state or "India", round(overall, 4)) if overall is not None and not inp.scope.district else None
    if inp.scope.district:
        parent = inp.values.overall.get(inp.fid)
        reference = (inp.scope.state, round(parent, 4)) if parent is not None else None
    highlight = inp.scope.district
    return bars.ranked_bars(rows, inp.figure.unit, reference, highlight=highlight)


def _ranking(inp: Inputs, choice: str | None) -> Panel | None:
    rankable = trust.rankable(inp.places, inp.place_flags)
    if len(rankable) < MIN_PLACES:
        return None
    ordered = best_first(rankable, inp.meaning.direction)
    n = len(ordered)
    shown = ordered if n <= RANK_TRIM else ordered[:TRIM_EACH] + ordered[-TRIM_EACH:]
    why = f"{n} {level_word(inp.values)} with values → sorted bars"
    if n > RANK_TRIM:
        why += f"; top and bottom {TRIM_EACH} shown"
    left_out = len(stats.clean(inp.places)) - n
    if left_out:
        why += f"; {left_out} flagged value{'s' if left_out > 1 else ''} not ranked"
    title = f"{inp.meaning.label}: {level_word(inp.values)} ranked"
    return _panel(inp, "ranking", title, why, _ranking_option(inp, shown, choice, n), size="tall",
                  height=max(320, 26 * len(shown) + 60), interactions=CLICK)


def _map(inp: Inputs, choice: str | None) -> Panel | None:
    if inp.meaning.kind != "rate":
        return None           # counts never get a map (no per-1,000 view yet)
    if inp.values.level == "district" and inp.scope.is_india:
        return None           # India's outlines are states
    name = map_name(inp.scope)
    areas = _outline_names(inp.scope.state)
    if name is None or areas is None:
        return None
    values = stats.clean(inp.places)
    on_map = {p: v for p, v in values.items() if p in areas}
    scope_places = inp.values.sub_places or list(values)
    if len(on_map) < MIN_PLACES or len(on_map) < MAP_MIN_SHARE * len(scope_places):
        return None
    if choice == "ranking":     # same box, drawn as the ranking (it replaces explore.ranking)
        shown = _ranking(inp, None)
        return dataclasses.replace(shown, key="explore.map") if shown else None
    rankable = trust.rankable(on_map, inp.place_flags)
    ranked = best_first(rankable, inp.meaning.direction)
    position = {p: i + 1 for i, (p, _) in enumerate(ranked)}
    items = []
    for p, v in sorted(on_map.items()):
        tip = f"{p}: {_fmt(inp, v)}"
        if p in position:
            tip += f" · rank {position[p]} of {len(ranked)}"
        if inp.place_flags.get(p):
            tip += " · " + ", ".join(f.replace("_", " ") for f in inp.place_flags[p])
        items.append({"name": p, "value": round(v, 4), "tip": tip, "filter": place_filter(inp, p)})
    scale = list(rankable.values()) or list(on_map.values())
    shaded = cmap.choropleth(name, items, [round(v, 4) for v in scale], lambda v: _fmt(inp, v))
    why = (f"Rate, {len(on_map)} {level_word(inp.values)} with values, outlines available → shaded map")
    panel = _panel(inp, "map", f"{inp.meaning.label} by {level_word(inp.values)[:-1]}", why, None,
                   height=420, interactions=CLICK, maps=[name])
    return dataclasses.replace(panel, map=shaded)


def _share(inp: Inputs, choice: str | None) -> Panel | None:
    if inp.meaning.kind != "count":
        return None
    values = {p: v for p, v in stats.clean(inp.places).items() if v >= 0}
    if len(values) < MIN_PLACES:
        return None
    total = sum(values.values()) or 1
    unit = inp.figure.unit
    if choice == "bars":
        items = [{"name": p, "value": round(v, 4), "text": _fmt(inp, v),
                  "tip": f"{p}: {_fmt(inp, v)} ({v / total * 100:.1f}% of total)", "filter": place_filter(inp, p)}
                 for p, v in sorted(values.items(), key=lambda kv: (-kv[1], kv[0]))]
        option = bars.breakdown_bars(items, unit, stacked=False)
    else:
        children: dict[str, list[dict]] = {}
        dv = inp.district_values
        if dv is not None:
            for name, v in stats.clean(dv.places.get(inp.fid, {}) or {}).items():
                state = dv.place_states.get(name)
                if state and v >= 0:
                    district = name.rsplit(", ", 1)[0]
                    children.setdefault(state, []).append(
                        {"name": district, "value": round(v, 4),
                         "filter": {"state": state, "district": district}})
        nodes = [{"name": p, "value": round(v, 4), "filter": place_filter(inp, p),
                  **({"children": children[p]} if p in children else {})}
                 for p, v in sorted(values.items(), key=lambda kv: -kv[1])]
        option = treemap.treemap(nodes)
    why = f"Count across {len(values)} {level_word(inp.values)} → treemap; counts are never shaded on a map"
    return _panel(inp, "share", f"Where the {inp.meaning.label.lower()} are", why, option,
                  interactions={**CLICK, "drill": True})


def _movers(inp: Inputs) -> Panel | None:
    if "no_period" in inp.flag_types:
        return None
    cur = trust.rankable(inp.places, inp.place_flags)
    prev = {p: v for p, v in stats.clean(inp.values.previous_places.get(inp.fid, {}) or {}).items()
            if not (inp.figure.unit == "%" and v > trust.OVER) and v >= 0}
    deltas = {}
    for p in sorted(set(cur) & set(prev)):
        d = _change_value(inp.figure, cur[p], prev[p])
        if d is not None:
            deltas[p] = d
    if len(deltas) < MIN_PLACES:
        return None
    ups = sorted((kv for kv in deltas.items() if kv[1] > 0), key=lambda kv: (-kv[1], kv[0]))[:MOVERS_EACH]
    downs = sorted((kv for kv in deltas.items() if kv[1] < 0), key=lambda kv: (kv[1], kv[0]))[:MOVERS_EACH]
    chosen = sorted(ups + downs, key=lambda kv: -kv[1])      # biggest rise at the top
    if not chosen:
        return None
    unit_text = "pts" if inp.figure.change_kind == "pp" else "%"
    items = [{"name": p, "value": round(d, 4),
              "text": fmt.change(d, inp.figure.unit, inp.figure.change_kind),
              "tip": f"{p}: {fmt.change(d, inp.figure.unit, inp.figure.change_kind)} "
                     f"({_fmt(inp, prev[p])} → {_fmt(inp, cur[p])})",
              "filter": place_filter(inp, p), "verdict": _verdict(inp.meaning.direction, d)} for p, d in chosen]
    why = f"Previous values for {len(deltas)} {level_word(inp.values)} → diverging bars"
    if inp.meaning.direction == "neutral":
        why += " (grey: neither direction is better)"
    return _panel(inp, "movers", f"{inp.meaning.label}: biggest changes", why,
                  bars.diverging_bars(items, unit_text), height=max(260, 30 * len(items) + 60),
                  interactions=CLICK)


def _distribution(inp: Inputs, choice: str | None) -> Panel | None:
    if inp.meaning.kind != "rate":
        return None
    values = stats.clean(inp.places)
    if len(values) < MIN_DIST:
        return None
    word = level_word(inp.values)
    if choice == "boxplot":
        five = stats.five_number(list(values.values()))
        option = boxplot.boxplot([(inp.scope.name, five)]) if five else None
    else:
        option = histogram.histogram(stats.bins(list(values.values()), percent=inp.figure.unit == "%"),
                                     inp.figure.unit, word)
    if option is None:
        return None
    return _panel(inp, "distribution", f"How {word} spread on {inp.meaning.label}",
                  f"Rate over {len(values)} {word} → histogram", option)


def _spread(inp: Inputs) -> Panel | None:
    dv = inp.district_values
    if dv is None:
        return None
    by_state: dict[str, list[float]] = {}
    for name, v in stats.clean(dv.places.get(inp.fid, {}) or {}).items():
        state = dv.place_states.get(name)
        if state and not (inp.figure.unit == "%" and v > trust.OVER):
            by_state.setdefault(state, []).append(v)
    rows = [(s, stats.five_number(vs)) for s, vs in by_state.items() if len(vs) >= SPREAD_DISTRICTS]
    rows = [(s, f) for s, f in rows if f]
    if len(rows) < SPREAD_STATES:
        return None
    rows.sort(key=lambda r: (r[1][2], r[0]), reverse=inp.meaning.direction == "down")
    return _panel(inp, "spread", f"{inp.meaning.label}: spread of districts inside states",
                  f"District values in {len(rows)} states with {SPREAD_DISTRICTS}+ districts → box plot",
                  boxplot.boxplot([(s, [round(x, 4) for x in f]) for s, f in rows]),
                  height=max(300, 28 * len(rows) + 60), interactions=CLICK)


def _place_period(inp: Inputs) -> Panel | None:
    periods = [(s, pl) for s, pl in inp.period_places if stats.clean(pl)]
    if len(periods) < MIN_PLACE_PERIODS or "no_period" in inp.flag_types:
        return None
    latest = stats.clean(periods[-1][1])
    places = [p for p, _ in best_first(trust.rankable(latest, inp.place_flags), inp.meaning.direction)]
    if len(places) < MIN_PLACES:
        return None
    places = places[:HEAT_PLACES]
    every = [v for _, pl in periods for p, v in stats.clean(pl).items() if p in places]
    lo, hi = min(every), max(every)
    cells = []
    for x, (s, pl) in enumerate(periods):
        for y, p in enumerate(places):
            v = pl.get(p)
            if not stats.is_number(v):
                continue
            score = 50.0 if hi == lo else (v - lo) / (hi - lo) * 100
            cells.append({"x": x, "y": y, "score": round(score, 1), "text": _fmt(inp, v),
                          "tip": f"{p}, {s.label}: {_fmt(inp, v)}",
                          "filter": {**place_filter(inp, p), "period": s.key}})
    return _panel(inp, "place_period", f"{inp.meaning.label}: {level_word(inp.values)} over time",
                  f"{len(places)} {level_word(inp.values)} and {len(periods)} distinct periods → heatmap",
                  heatmap.place_period_heatmap(places, [s.label for s, _ in periods], cells),
                  size="full", height=max(300, 22 * len(places) + 80), interactions=CLICK)


def _rank_over_time(inp: Inputs) -> Panel | None:
    periods = [(s, trust.rankable(pl, trust.place_flags(inp.meaning, inp.figure.unit, pl)))
               for s, pl in inp.period_places]
    periods = [(s, pl) for s, pl in periods if pl]
    if len(periods) < MIN_TREND or "no_period" in inp.flag_types:
        return None
    common = set.intersection(*(set(pl) for _, pl in periods))
    if len(common) < MIN_PLACES:
        return None
    ranks = []
    for _, pl in periods:
        order = best_first({p: pl[p] for p in common}, inp.meaning.direction)
        ranks.append({p: i + 1 for i, (p, _) in enumerate(order)})
    latest = sorted(common, key=lambda p: ranks[-1][p])
    if len(latest) > BUMP_MAX:
        latest = latest[:BUMP_MAX // 2] + latest[-BUMP_MAX // 2:]
    series = [{"name": p, "ranks": [r[p] for r in ranks], "filter": place_filter(inp, p)} for p in latest]
    return _panel(inp, "rank_over_time", f"{inp.meaning.label}: rank over time",
                  f"{len(periods)} distinct periods, {len(common)} {level_word(inp.values)} → bump chart",
                  line.bump([s.label for s, _ in periods], series), size="full", height=420,
                  interactions=CLICK)


# --- multi-figure panels -----------------------------------------------------------

def percentile_scores(values: dict[str, float], direction: str) -> dict[str, float]:
    """0-100 per place, 100 = best (direction-aware); ties share a score."""
    if len(values) < 2:
        return {p: 50.0 for p in values}
    ordered = best_first(values, direction)
    n = len(ordered)
    out = {}
    for i, (p, v) in enumerate(ordered):
        same = [j for j, (_, w) in enumerate(ordered) if w == v]
        out[p] = round(100 * (1 - (sum(same) / len(same)) / (n - 1)), 1)
    return out


def place_indicator_panel(series: list[Other], level: str, section: str = "explore",
                          key: str | None = None, title: str | None = None,
                          filter_of=None) -> Panel | None:
    """Places x indicators heatmap; colour = direction-aware rank among places."""
    usable = [o for o in series if o.meaning.direction != "neutral"
              and len(trust.rankable(o.places, o.flags)) >= MIN_PLACES][:HEAT_INDICATORS]
    if len(usable) < 3:
        return None
    scores = {o.figure.id: percentile_scores(trust.rankable(o.places, o.flags), o.meaning.direction)
              for o in usable}
    names = sorted({p for s in scores.values() for p in s})
    mean = {p: sum(s[p] for s in scores.values() if p in s) / max(1, sum(p in s for s in scores.values()))
            for p in names}
    ordered = sorted(names, key=lambda p: (-mean[p], p))
    if len(ordered) > HEAT_PLACES:
        ordered = ordered[:HEAT_PLACES // 2] + ordered[-HEAT_PLACES // 2:]
    cells = []
    for x, o in enumerate(usable):
        for y, p in enumerate(ordered):
            v = o.places.get(p)
            if not stats.is_number(v):
                continue
            flagged = bool(o.flags.get(p))
            text = fmt.value(v, o.figure.unit)
            score = scores[o.figure.id].get(p)
            tip = f"{p} · {o.meaning.label}: {text}" + (" · not ranked (flagged)" if flagged else "")
            cell_filter = filter_of(p) if filter_of else {"state": p} if level == "state" else None
            cells.append({"x": x, "y": y, "score": score, "text": text, "tip": tip,
                          "filter": cell_filter, "flagged": flagged})
    word = "states" if level == "state" else "districts"
    return Panel(key=key or "explore.place_indicator", type="place_indicator", section=section,
                 title=title or f"{word.capitalize()} across indicators",
                 why=f"{len(usable)} indicators with {MIN_PLACES}+ {word} each → heatmap of rank among {word}",
                 figures=[o.figure.id for o in usable], size="full",
                 height=max(320, 22 * len(ordered) + 120),
                 option=heatmap.place_indicator_heatmap(ordered, [{"label": o.meaning.label} for o in usable], cells),
                 interactions=CLICK)


def concept_of(figure: Figure) -> str:
    if figure.id.startswith("KPI-"):
        return figure.columns[0] if figure.columns else figure.id
    return figure.concept or (figure.columns[0] if figure.columns else figure.id)


def near_duplicate(fa: Figure, ma: Meaning, fb: Figure, mb: Meaning, rho: float | None) -> bool:
    """Same numerator column, same concept, or |rho| >= 0.95 with the same theme (spec §8.2)."""
    if fa.columns and fb.columns and fa.columns[0] == fb.columns[0]:
        return True
    if concept_of(fa) == concept_of(fb):
        return True
    return rho is not None and abs(rho) >= DUP_RHO and ma.theme == mb.theme


def _self(inp: Inputs) -> Other:
    return Other(inp.figure, inp.meaning, inp.places, inp.values.overall.get(inp.fid), inp.place_flags)


def _rates(inp: Inputs) -> list[Other]:
    return [o for o in [_self(inp)] + inp.others if o.meaning.kind == "rate"]


def _relationship(inp: Inputs) -> Panel | None:
    if inp.meaning.kind != "rate":
        return None
    rates = _rates(inp)[:REL_INDICATORS]
    clean = [trust.rankable(o.places, o.flags) for o in rates]
    keep = [i for i in range(len(rates)) if i == 0 or stats.spearman(clean[0], clean[i])[1] >= MIN_SHARED]
    if len(keep) < 4:
        return None
    rates, clean = [rates[i] for i in keep], [clean[i] for i in keep]
    cells = []
    for x in range(len(rates)):
        for y in range(len(rates)):
            rho = 1.0 if x == y else stats.spearman(clean[x], clean[y])[0]
            if rho is not None:
                cells.append((x, y, round(rho, 2)))
    return _panel(inp, "relationship", "Which indicators move together",
                  f"{len(rates)} rates sharing {MIN_SHARED}+ places → grid of Spearman ρ",
                  heatmap.relationship_heatmap([o.meaning.label for o in rates], cells),
                  figures=[o.figure.id for o in rates], size="full", height=420, flags=False)


def _cross_section(inp: Inputs) -> Panel | None:
    if inp.meaning.kind != "rate":
        return None
    me = trust.rankable(inp.places, inp.place_flags)
    best, best_rho = None, 0.0
    for o in inp.others:
        if o.meaning.kind != "rate":
            continue
        rho, n = stats.spearman(me, trust.rankable(o.places, o.flags))
        if rho is None or n < MIN_SHARED or abs(rho) < RHO_CROSS:
            continue
        if near_duplicate(inp.figure, inp.meaning, o.figure, o.meaning, rho):
            continue
        if abs(rho) > abs(best_rho):
            best, best_rho = o, rho
    if best is None:
        return None
    other = trust.rankable(best.places, best.flags)
    shared = sorted(set(me) & set(other))
    base = inp.values.places.get(inp.meaning.base, {}) if inp.meaning.base else {}
    xs, ys = sorted(other[p] for p in shared), sorted(me[p] for p in shared)
    medians = (round(xs[len(xs) // 2], 4), round(ys[len(ys) // 2], 4))
    extremes = set(p for p, _ in best_first({p: me[p] for p in shared}, inp.meaning.direction)[-3:])
    points = [{"name": p, "x": round(other[p], 4), "y": round(me[p], 4),
               "size": base.get(p) if stats.is_number(base.get(p)) else None,
               "tip": f"{p}<br/>{best.meaning.label}: {fmt.value(other[p], best.figure.unit)}"
                      f"<br/>{inp.meaning.label}: {_fmt(inp, me[p])}",
               "filter": place_filter(inp, p), "label": p in extremes} for p in shared]
    kind = "bubble" if any(pt["size"] is not None for pt in points) else "scatter"
    return _panel(inp, "cross_section", f"{inp.meaning.label} against {best.meaning.label}",
                  f"Two rates for {len(shared)} places, ρ = {best_rho:.2f} → {kind}. Association, not cause.",
                  scatter.scatter(points, best.meaning.label, inp.meaning.label, medians),
                  figures=[inp.fid, best.figure.id], height=400, interactions=CLICK, flags=False)


def _breakdown(inp: Inputs) -> Panel | None:
    group = [o for o in [_self(inp)] + inp.others
             if o.meaning.theme == inp.meaning.theme and o.figure.unit == inp.figure.unit
             and stats.is_number(o.overall)]
    if len(group) < 3:
        return None
    items = sorted(({"name": o.meaning.label, "value": round(o.overall, 4),
                     "text": fmt.value(o.overall, o.figure.unit),
                     "tip": f"{o.meaning.label}: {fmt.value(o.overall, o.figure.unit)}"} for o in group),
                   key=lambda it: -it["value"])
    return _panel(inp, "breakdown", f"{inp.meaning.theme or 'Related figures'} in {inp.scope.name}",
                  f"{len(group)} figures sharing theme and unit → bars",
                  bars.breakdown_bars(items, inp.figure.unit, stacked=False),
                  figures=[o.figure.id for o in group], height=max(240, 34 * len(items) + 60), flags=False)


def _funnel(inp: Inputs, choice: str | None) -> Panel | None:
    steps = inp.meaning.steps
    if not (STEPS_MIN <= len(steps) <= STEPS_MAX):
        return None
    by_id = {o.figure.id: o for o in [_self(inp)] + inp.others}
    if not all(s in by_id and stats.is_number(by_id[s].overall) and by_id[s].meaning.kind == "count"
               for s in steps):
        return None
    vals = [by_id[s].overall for s in steps]
    growing = any(b > a for a, b in zip(vals, vals[1:]))
    top = vals[0] or 1
    if growing or choice == "bars":
        items = [{"name": by_id[s].meaning.label, "value": round(v, 4), "text": fmt.value(v, "", short=True),
                  "tip": f"{by_id[s].meaning.label}: {fmt.value(v, '', short=True)}"} for s, v in zip(steps, vals)]
        option = bars.breakdown_bars(items, "", stacked=False)
        why = ("A step is larger than the one before it here → bars instead of a funnel" if growing
               else f"{len(steps)} steps of one path → bars")
    else:
        option = funnel.funnel([{"name": f"{by_id[s].meaning.label} · {fmt.value(v, '', short=True)} · "
                                         f"{v / top * 100:.0f}%", "value": round(v, 4)}
                                for s, v in zip(steps, vals)])
        why = f"{len(steps)} steps of one path, each no larger than the one before → funnel"
    return _panel(inp, "funnel", f"From {by_id[steps[0]].meaning.label.lower()} to "
                                 f"{by_id[steps[-1]].meaning.label.lower()}", why, option,
                  figures=list(steps), flags=False)


def _table(inp: Inputs) -> Panel | None:
    cur = stats.clean(inp.places)
    if not cur:
        return None           # no "No data" boxes
    prev = stats.clean(inp.values.previous_places.get(inp.fid, {}) or {})
    ranked = best_first(trust.rankable(cur, inp.place_flags), inp.meaning.direction)
    rank = {p: i + 1 for i, (p, _) in enumerate(ranked)}
    rows = []
    for p in sorted(cur, key=lambda p: (rank.get(p, len(rank) + 1), p)):
        delta = _change_value(inp.figure, cur[p], prev[p]) if p in prev else None
        rows.append({"place": p, "value": round(cur[p], 4), "value_text": _fmt(inp, cur[p]),
                     "previous": round(prev[p], 4) if p in prev else None,
                     "change": round(delta, 4) if delta is not None else None,
                     "change_text": fmt.change(delta, inp.figure.unit, inp.figure.change_kind)
                     if delta is not None else None,
                     "rank": rank.get(p), "flags": list(inp.place_flags.get(p, [])),
                     "filter": place_filter(inp, p)})
    return _panel(inp, "table", f"{inp.meaning.label}: all {level_word(inp.values)}",
                  "Always shown: every value with its flags", None, size="full",
                  height=min(600, 32 * len(rows) + 60), rows=rows)


def explore_panels(inp: Inputs, chart_overrides: dict[str, str]) -> list[Panel]:
    def choice(type_: str) -> str | None:
        alt = (chart_overrides or {}).get(f"explore.{type_}")
        return alt if alt in ALTERNATIVES.get(type_, []) else None

    built = [
        _trend(inp, choice("trend") or choice("ytd_trend")),
        _current_vs_previous(inp),
        _map(inp, choice("map")),
        _ranking(inp, choice("ranking")),
        _share(inp, choice("share")),
        _movers(inp),
        _distribution(inp, choice("distribution")),
        _spread(inp),
        _place_period(inp),
        _rank_over_time(inp),
        place_indicator_panel([_self(inp)] + inp.others, inp.values.level,
                              filter_of=lambda p: place_filter(inp, p)) if inp.others else None,
        _relationship(inp),
        _cross_section(inp),
        _breakdown(inp),
        _funnel(inp, choice("funnel")),
        _table(inp),
    ]
    panels = [p for p in built if p is not None]
    # A map switched to a ranking must not show two rankings.
    if any(p.key == "explore.map" and p.type == "ranking" for p in panels):
        panels = [p for p in panels if p.key != "explore.ranking"]
    return sorted(panels, key=lambda p: ORDER.index(p.type))
