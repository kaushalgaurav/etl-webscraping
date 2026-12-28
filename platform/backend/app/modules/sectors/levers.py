"""Which factor to work on, and what a goal would take (spec §5.10).

A lever is any figure that leads into the chosen one through the exact arrows: only the deepest
parts are ranked, and "background" figures (population, rainfall) are left out. Its realistic push
is the yearly pace the best quarter of places managed over their last 5 known years. The push
replaces the lever's own path (it is not added on top, which would count the general decline
twice), and its gain is measured against the estimates. Nothing here is learned: it is the what-if's
arithmetic (`whatif.solve`) run once per lever, and fixed sentences.
"""
from __future__ import annotations

import math
from collections import defaultdict
from dataclasses import dataclass
from functools import lru_cache

import numpy as np

from app.db.session import SessionLocal
from app.models.sectors import SecValue
from app.modules.sectors import dashboard
from app.modules.sectors.arrows import _is_rate
from app.modules.sectors.dashboard import LEVEL_WORDS, BadChoice, Build, mark, num, shown
from app.modules.sectors.whatif import Line, Num, Web, _clamped, lines, short_names, signed, solve
from app.modules.web_warehouse.years import is_part_year

RECORD_YEARS = 5
MIN_YEARS = 3             # known years a place needs to have a pace
MIN_PLACES = 4            # places with a pace, for "the best quarter" to mean something
FLAT = 0.015              # under 1.5% a year reads "almost flat"
MAX_GROWTH = 1.0          # a needed pace is searched up to doubling every year


@lru_cache(maxsize=16)
def _paces(job_id: str, keys: tuple[str, ...]) -> dict[str, dict[str, float]]:
    """{figure: {place: yearly change}}: a straight line on the log scale through each place's last
    5 known years, unusual years left out."""
    points: dict[tuple[str, str], list] = defaultdict(list)
    db = SessionLocal()
    try:
        for i in range(0, len(keys), 500):
            q = (db.query(SecValue.figure_key, SecValue.place, SecValue.period, SecValue.start_year, SecValue.value)
                 .filter(SecValue.job_id == job_id, SecValue.figure_key.in_(keys[i:i + 500]), SecValue.kind == "actual",
                         SecValue.unusual.is_(False), SecValue.start_year.is_not(None)).yield_per(5000))
            for f, place, period, start, value in q:
                if not is_part_year(period):
                    points[f, place].append((start, value))
    finally:
        db.close()
    out: dict[str, dict[str, float]] = {k: {} for k in keys}
    for (f, place), pts in points.items():
        last = sorted(pts)[-RECORD_YEARS:]
        if len(last) < MIN_YEARS or min(v for _t, v in last) <= 0:
            continue
        t = np.array([p[0] for p in last], dtype=float)
        y = np.log([p[1] for p in last])
        d = t - t.mean()
        out[f][place] = math.exp(float((d * (y - y.mean())).sum() / (d * d).sum())) - 1
    return out


@dataclass
class _Record:
    """How fast places changed a figure, in the good direction for it."""
    best_quarter: float
    fastest_place: str
    fastest: float
    places: int


def _record(paces: dict[str, float], peers: set[str], good: int) -> _Record | None:
    mine = {p: v for p, v in paces.items() if p in peers}
    if len(mine) < MIN_PLACES:
        return None
    quarter = float(np.quantile(list(mine.values()), 0.75 if good > 0 else 0.25))
    place = (max if good > 0 else min)(mine, key=lambda p: mine[p])
    return _Record(quarter, place, mine[place], len(mine))


def deepest(web: Web, figure: str) -> list[str]:
    """The figures to rank: everything that leads in, less what isn't something to work on and less
    figures made of others that are ranked themselves."""
    def workable(k: str) -> bool:
        step = web.figures[k].get("step")
        # The base of a rate (population, births) is background unless we know it isn't.
        only_base = web.onward[k] and all(
            web.kind(t) == "ratio" and web.ratios[t]["denominator"] == k for t in web.onward[k])
        return step != "background" and not (step is None and only_base)

    leading = {k for k in web.leading_into(figure) if k in web.figures and workable(k)}
    # Only exact links make one figure "made of" another: staff and the coverage it may bring are both ranked.
    return sorted(k for k in leading if not web.exactly_into(k) & leading)


def _yearly(p: float) -> str:
    """7.7% (a pace without its sign)."""
    return signed(p * 100).lstrip("−+")


def _own_words(place: str, pace: float | None) -> str:
    if pace is None:
        return f"no steady record in {place}"
    if abs(pace) < FLAT:
        return f"almost flat in {place} ({signed(pace * 100)} a year)"
    return f"{'falling' if pace < 0 else 'rising'} {_yearly(pace)} a year in {place}"


def _record_words(r: _Record, good: int, places: str) -> str:
    if good < 0:
        what = f"cut it {_yearly(r.best_quarter)}" if r.best_quarter < 0 else f"held its rise to {_yearly(r.best_quarter)}"
    else:
        what = f"raised it {_yearly(r.best_quarter)}" if r.best_quarter > 0 else f"held its fall to {_yearly(r.best_quarter)}"
    return f"the best quarter of {places} {what} a year"


def _path(web: Web, lever: str, line: Line, pace: float, period: str) -> Num:
    """The lever's value in `period` when it moves at `pace` from its latest year."""
    latest = line.values[line.latest]
    years = line.starts[period] - line.starts[line.latest]
    return _clamped(web, lever, latest, Num(latest.value * (1 + pace) ** years))


def levers(build: Build, place: str, figure: str, goal: dict | None = None) -> dict:
    figs = build.model.get("figures", {})
    if figure not in figs:
        raise BadChoice("Unknown figure.")
    if place not in build.model.get("places", {}):
        raise BadChoice("Unknown place.")
    web, fig = Web(build.model), figs[figure]
    unit = fig["unit"]
    candidates = deepest(web, figure)
    leading = web.leading_into(figure) | {figure}
    at = lines(build, place, leading)
    line = at.get(figure)
    if line is None:
        raise BadChoice(f"{fig['name']} has no value at {place}.")
    latest = line.values[line.latest]
    years = [p for p in line.periods if p in line.estimated]
    short = short_names(build, leading)
    level, peers = dashboard._peers(build, place)
    places = LEVEL_WORDS[level]
    target = _goal(fig, line, goal, years) if goal else None

    good = {"higher": 1, "lower": -1}.get(fig.get("direction") or "", 0)
    if not good and target is not None and target != latest.value:
        good = 1 if target > latest.value else -1
    out = {"place": place, "year": years[-1] if years else None,
           "figure": {"key": figure, "name": fig["name"], "short": short[figure], "unit": unit,
                      "shown_as": mark(unit) or None, "better": {1: "higher", -1: "lower"}.get(good)},
           "latest": {"period": line.latest, "value": shown(latest.value, unit), "text": num(latest.value, unit)},
           "estimate": None, "levers": [], "goal": None, "reason": None,
           "goals": _ready_goals(build, figure, fig, place, line, peers, good),
           "meta": {"build_id": build.id, "built_at": build.finished_at, "build_status": build.status}}
    if not years:
        reason = (fig.get("estimate") or {}).get("reason") or "too little history at this place"
        return {**out, "reason": f"There are no estimates to measure against: {reason}."}
    end = years[-1]
    out["estimate"] = {"period": end, "value": shown(line.values[end].value, unit), "text": num(line.values[end].value, unit)}
    if not candidates:
        return {**out, "reason": f"No figure in this data's files leads into {short[figure]}."}
    if not good:
        return {**out, "reason": "Whether a higher or a lower value is better isn't known for this figure; "
                                 "set a goal to say which way it should go."}

    order = web.order(leading)
    bases = {p: {k: ln.values[p] for k, ln in at.items() if p in ln.values}
             for p in {end, goal["year"] if goal else end}}

    def reach(pins: dict[str, Num], period: str) -> float:
        solved = solve(web, bases[period], pins, order=order).after
        return solved[figure].value if figure in solved else bases[period][figure].value

    paces = _paces(build.id, tuple(candidates))
    peer_set = set(peers)
    paths: dict[str, float] = {}
    rows = []
    for k in candidates:
        row = {"figure": k, "name": figs[k]["name"], "short": short[k], "status": "no_record", "pace": None,
               "gain": None, "goal": None, "text": "", "basis": "pattern" if web.pattern_between(k, figure) else "exact"}
        rows.append(row)
        mine = at.get(k)
        if mine is None or end not in mine.values or mine.latest is None or mine.values[mine.latest].value <= 0:
            row["text"] = f"{short[k]}: no estimates at {place}, so its effect can't be measured."
            continue
        # Which way helps: a nudge along the arrows. The lever's own direction wins when it is known.
        nudge = reach({k: bases[end][k].times(0.99)}, end) - bases[end][figure].value
        if nudge == 0:
            row["text"] = f"{short[k]}: moving it doesn't change {short[figure]} here."
            continue
        helps = 1 if (nudge < 0) == (good > 0) else -1
        way = {"higher": 1, "lower": -1}.get(figs[k].get("direction") or "", helps)
        record = _record(paces[k], peer_set, way)
        own = paces[k].get(place)
        if record is None:
            row["text"] = f"{short[k]}: too few {places} have a steady record to say what is realistic."
            continue
        row["pace"] = {"place": None if own is None else round(own * 100, 2),
                       "best_quarter": round(record.best_quarter * 100, 2), "places": record.places,
                       "fastest": {"place": record.fastest_place, "percent": round(record.fastest * 100, 2)}}
        lead = f"{short[k]}: {_own_words(place, own)} while {_record_words(record, way, places)}"
        pushed = _path(web, k, mine, record.best_quarter, end)
        if (pushed.value - bases[end][k].value) * way <= 0:
            if own is not None and (own - record.best_quarter) * way >= 0:
                row.update(status="already_ahead", text=f"{short[k]}: already improving faster than most {places} in "
                                                        f"{place}, so their pace would add nothing.")
            else:
                row.update(status="estimate_ahead", text=f"{lead}. The estimate already assumes a better path than that, "
                                                         "so their pace would add nothing.")
            continue
        value = reach({k: pushed}, end)
        likely = row["basis"] == "pattern"
        before = bases[end][figure].value
        up = value > before
        row["gain"] = {"difference": shown(value - before, unit), "value": shown(value, unit), "text": num(value, unit)}
        row["text"] = (f"{lead}. At that pace, {'if the past pattern holds, ' if likely else ''}{short[figure]} in {place} would be "
                       f"{dashboard._points(before, value, unit)} {'higher' if up else 'lower'} in {end} than estimated."
                       + (" A pattern is not proof." if likely else ""))
        row["status"] = "helps" if up == (good > 0) else "works_against"
        if row["status"] == "helps":
            paths[k] = record.best_quarter

    rank = {"helps": 0, "already_ahead": 1, "estimate_ahead": 2, "works_against": 3, "no_record": 4}
    rows.sort(key=lambda r: (rank[r["status"]], -abs(r["gain"]["difference"]) if r["gain"] else 0, r["short"]))
    out["levers"] = rows
    if target is None:
        return out

    # --- the goal ---
    year = goal["year"]
    before = bases[year][figure].value
    needed = (target - latest.value) / abs(latest.value) * 100 if latest.value else None
    met_now = (latest.value - target) * good >= 0
    met = (before - target) * good >= 0
    verb = "rise" if good > 0 else "fall"
    entry = {"value": shown(target, unit), "text": num(target, unit), "year": year,
             "needed_percent": None if needed is None else round(needed, 2), "met_now": met_now, "met_by_estimates": met,
             "together": None}
    if met_now:
        entry["sentence"] = f"{place} is already at or past {num(target, unit)} ({num(latest.value, unit)} in {line.latest})."
    elif met:
        entry["sentence"] = f"The estimates already reach {num(target, unit)} by {year} ({num(before, unit)})."
    else:
        size = f" {_yearly(needed / 100)}" if needed is not None else ""
        entry["sentence"] = (f"{short[figure]} in {place} would have to {verb}{size} by {year} "
                             f"({num(latest.value, unit)} → {num(target, unit)}); the estimates get to {num(before, unit)}.")
        if paths:
            pins = {k: _path(web, k, at[k], pace, year) for k, pace in paths.items() if year in at[k].values}
            value = reach(pins, year)
            reaches = (value - target) * good >= -1e-12
            n = len(pins)
            likely = any(web.pattern_between(k, figure) for k in pins)
            who = "That factor" if n == 1 else f"All {n} factors that help, together,"
            if likely:
                who = "If the past patterns hold, " + who[0].lower() + who[1:]
            entry["together"] = {
                "levers": n, "value": shown(value, unit), "text": num(value, unit), "reaches": reaches,
                "sentence": f"{who} at the best quarter's pace would get {place} to {num(value, unit)} by {year}: "
                            f"{'enough' if reaches else 'not enough'} for the goal."}
        for row in rows:
            k = row["figure"]
            if k in at and year in at[k].values and at[k].latest is not None and at[k].values[at[k].latest].value > 0:
                row["goal"] = _needed_pace(web, k, at[k], year, target, good, lambda n, k=k: reach({k: n}, year),
                                           paces[k], peer_set, places, bases[year][k])
                if row["goal"] and row["basis"] == "pattern" and row["goal"]["pace"] is not None:
                    row["goal"]["text"] += ", if the past pattern holds"
    out["goal"] = entry
    return out


def _goal(fig: dict, line: Line, goal: dict, years: list[str]) -> float:
    unit, value = fig["unit"], goal["value"]
    if goal["year"] not in years:
        raise BadChoice(f"A goal's year must be one of the estimate years: {', '.join(years) or 'there are none'}.")
    if not math.isfinite(value) or (value < 0 and line.values[line.latest].value >= 0):
        raise BadChoice("The goal can't be below zero.")
    if unit in ("fraction", "percent") and value > 100:
        raise BadChoice("The goal can't pass 100%.")
    return value / 100 if unit == "fraction" else value


def _needed_pace(web: Web, lever: str, line: Line, year: str, target: float, good: int, reach, paces: dict,
                 peers: set[str], places: str, base: Num) -> dict | None:
    """The yearly pace this lever alone would need, and how it compares with what places have done."""
    latest = line.values[line.latest].value
    n = line.starts[year] - line.starts[line.latest]
    unit = web.figures[lever]["unit"]
    top = min(latest * (1 + MAX_GROWTH) ** n, {"fraction": 1.0, "percent": 100.0}.get(unit, math.inf))
    known = {"higher": 1, "lower": -1}.get(web.figures[lever].get("direction") or "")
    ends = {-1: latest * 1e-6, 1: max(top, latest)}
    got = lambda x: (reach(Num(x)) - target) * good  # noqa: E731 - ≥ 0 when the goal is reached
    way = 1 if got(ends[1]) > got(ends[-1]) else -1
    if known and known != way:                   # never a target that makes the lever itself worse
        return {"pace": None, "label": "works_against",
                "text": f"would need it to {'rise' if way > 0 else 'fall'}, which is worse"}
    if got(ends[way]) < 0:
        limit = ("fell to zero" if way < 0 else "reached 100%" if top in (1.0, 100.0) and unit in ("fraction", "percent")
                 else "doubled every year")
        return {"pace": None, "label": "not_enough", "text": f"not enough even if it {limit}"}
    off, on = base.value, ends[way]
    for _ in range(60):
        mid = (off + on) / 2
        off, on = (off, mid) if got(mid) >= 0 else (mid, on)
    pace = (on / latest) ** (1 / n) - 1
    record = _record(paces, peers, way)
    lead = f"needs {signed(pace * 100)} a year"
    out = {"pace": round(pace * 100, 4)}
    if record is None:
        return {**out, "label": "no_record", "text": f"{lead}; too few {places} have a steady record to compare with"}
    if (pace - record.best_quarter) * way <= 0:
        return {**out, "label": "best_quarter", "text": f"{lead}: within what the best quarter of {places} managed"}
    if (pace - record.fastest) * way <= 0:
        return {**out, "label": "fastest", "text": f"{lead}: only the fastest {places} managed this "
                                                   f"({record.fastest_place}: {signed(record.fastest * 100)} a year)"}
    return {**out, "label": "faster_than_any", "text": f"{lead}: faster than any of the {places} has managed"}


def _ready_goals(build: Build, figure: str, fig: dict, place: str, line: Line, peers: list[str], good: int) -> list[dict]:
    """Goals for the portal's buttons, each better than now: India's value, the best place's, 10% better."""
    now, unit = line.values[line.latest].value, fig["unit"]
    if not good:
        return []
    data = dashboard.values(build, [figure])
    at = dashboard._at(data[data["kind"] == "actual"], line.latest).set_index("place")["value"]
    found = []
    # Places' counts and amounts follow their size: only shares, rates and scores can be compared.
    comparable = unit != "money" and _is_rate(fig)
    if comparable and place != "India" and "India" in at.index:
        found.append(("india", "The states' average" if fig.get("india") else "India's value", float(at["India"])))
    others = at[at.index.isin(peers)]
    if comparable and len(others):
        best = others.idxmax() if good > 0 else others.idxmin()
        found.append(("best_place", f"{best}'s value, the best of {len(others)} {LEVEL_WORDS[dashboard._peers(build, place)[0]]}",
                      float(others[best])))
    top = {"fraction": 1.0, "percent": 100.0}.get(unit, math.inf)
    found.append(("ten_percent", "10% better than now", min(top, now + good * abs(now) * 0.1)))
    return [{"key": k, "label": label, "value": shown(v, unit), "text": num(v, unit)}
            for k, label, v in found if (v - now) * good > 0]
