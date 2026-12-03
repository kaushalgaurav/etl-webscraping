"""Findings: "What stands out" (spec §8). Each type is a fixed calculation on the
values computed for the current filters; sentences are fixed templates; every
number written in a sentence is listed in `numbers` with the value it came from.
No model is called here.

Flagged values (over 100%, below zero) never appear in a finding: detectors read
`Candidate.rankable`, except data warnings (which count the flags) and
concentration (counts; negatives still left out).
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

from app.modules.dashboard import rules, stats, trust
from app.modules.dashboard.charts import bars, line, scatter, treemap
from app.modules.dashboard.meaning import Meaning
from app.modules.dashboard.rules import Other, Panel, best_first, near_duplicate as _near_dup
from app.modules.dashboard.scope import Scope
from app.modules.dashboard_report import fmt
from app.modules.dashboard_report.figures import Figure
from app.modules.dashboard_report.summary import ScopeValues

IQR_K = 1.5
Z_STANDOUT = 2.0
MIN_STANDOUT_PLACES = 8
GAP_PTS = 5.0
GAP_REL = 0.10
CHANGE_PTS = 1.0
CHANGE_REL = 0.05
WORSENED_SHARE = 0.30
TOP3_SHARE = 0.40
TOP20_SHARE = 0.50
MIN_CONCENTRATION_PLACES = 10
RHO_TOGETHER = 0.5
DUP_RHO = 0.95
BOTTOM_FIFTH = 0.2
MANY = 3
WARN_SHARE = 0.10
MIN_SHARED = 10
FEW_PLACES = 10
MIN_TURN_PERIODS = 4
MIN_CHANGE_PLACES = 5
TYPE_ORDER = ("stands_out", "change", "behind_on_many", "people_affected", "gap", "concentration",
              "moves_together", "turning_point", "data_warning")
PER_FIGURE = 2
PER_TYPE = 2


@dataclass
class Candidate:
    figure: Figure
    meaning: Meaning
    values: ScopeValues
    rankable: dict[str, float]
    base_places: dict[str, float] | None
    flags: list[trust.Flag]
    place_flags: dict[str, list[str]] = field(default_factory=dict)
    trend: list[tuple[str, float | None]] = field(default_factory=list)   # (period label, value), distinct periods
    base_label: str = ""
    scope_state: str | None = None     # the chosen state (click filters name it)

    @property
    def fid(self) -> str:
        return self.figure.id

    @property
    def places(self) -> dict[str, float | None]:
        return self.values.places.get(self.fid, {}) or {}

    @property
    def label(self) -> str:
        return self.meaning.label

    @property
    def directed(self) -> bool:
        return self.meaning.direction in ("up", "down")


@dataclass
class Finding:
    key: str
    type: str
    sentence: str
    numbers: list[dict]
    score: float
    parts: dict
    figures: list[str]
    filters: dict
    panel: Panel

    def public(self) -> dict:
        return {"key": self.key, "dismiss_key": dismiss_key(self), "type": self.type,
                "sentence": self.sentence, "numbers": self.numbers,
                "score": round(self.score, 4), "parts": {k: round(v, 4) for k, v in self.parts.items()},
                "figures": self.figures, "filters": self.filters, "panel": self.panel.public()}


class _Text:
    """Builds a sentence and the list of numbers written in it."""

    def __init__(self):
        self.numbers: list[dict] = []

    def num(self, text: str, value: float, of: str) -> str:
        self.numbers.append({"text": text, "value": round(float(value), 6), "of": of})
        return text

    def value(self, v: float, unit: str, of: str) -> str:
        return self.num(fmt.value(v, unit), v, of)

    def count(self, n: int, of: str) -> str:
        return self.num(fmt.indian_grouping(n), n, of)


# --- small helpers ------------------------------------------------------------

def _level(values: ScopeValues, n: int | None = None) -> str:
    word = "states" if values.level == "state" else "districts"
    return word[:-1] if n == 1 else word


def _scope_places(c: Candidate) -> int:
    return len(c.values.sub_places) or len(stats.clean(c.places)) or 1


def _reliability(c: Candidate, involved: int) -> float:
    total = _scope_places(c)
    bad = total - len(c.rankable)
    r = max(0.0, 1 - bad / total)
    return r * 0.5 if involved < FEW_PLACES else r


def _reach(c: Candidate, places: list[str]) -> float:
    """Share of the scope's base in these places (share of places without a base),
    softened with a square root so one large place is not drowned by many small facts."""
    base = c.base_places or {}
    total = sum(v for v in base.values() if stats.is_number(v) and v > 0)
    if total:
        share = sum(base.get(p, 0) or 0 for p in places) / total
    else:
        share = len(places) / _scope_places(c)
    return min(1.0, math.sqrt(max(0.0, share)))


def _filter_for(c: Candidate, scope: Scope, place: str | None = None) -> dict:
    out = {"indicator": c.fid}
    if scope.state:
        out["state"] = scope.state
    if scope.district:
        out["district"] = scope.district
    if place:
        if c.values.level == "state":
            out["state"] = place
        elif place in c.values.place_states:
            out["state"] = c.values.place_states[place]
            out["district"] = place.rsplit(", ", 1)[0]
        else:
            out["district"] = place
    return out


def _key(type_: str, figures: list[str], scope: Scope, extra: str = "") -> str:
    return f"{type_}:{'+'.join(figures)}{(':' + extra) if extra else ''}:{scope.name}"


def dismiss_key(f: Finding) -> str:
    return f"{f.type}:{'+'.join(f.figures)}"


def _panel(key: str, type_: str, title: str, why: str, figures: list[str], option: dict,
           height: int = 260) -> Panel:
    return Panel(key=f"finding.{key}", type=type_, section="finding", title=title, why=why,
                 figures=figures, size="half", height=height, option=option,
                 interactions={"click": "filter"})


def _ranking_proof(c: Candidate, highlight: str, key: str) -> Panel:
    ordered = best_first(c.rankable, c.meaning.direction)
    if len(ordered) > 15:
        names = {p for p, _ in ordered[:5] + ordered[-5:]} | {highlight}
        ordered = [(p, v) for p, v in ordered if p in names]
    items = [{"name": p, "value": round(v, 4), "text": fmt.value(v, c.figure.unit),
              "tip": f"{p}: {fmt.value(v, c.figure.unit)}", "filter": rules.filter_for_place(c.values, c.scope_state, p)} for p, v in ordered]
    overall = c.values.overall.get(c.fid)
    ref = ("Overall", round(overall, 4)) if stats.is_number(overall) else None
    return _panel(key, "ranking", c.label, "The place against the others", [c.fid],
                  bars.ranked_bars(items, c.figure.unit, ref, highlight=highlight),
                  height=max(220, 24 * len(items) + 50))


def _gap(c: Candidate, v: float, ref: float, t: _Text) -> tuple[str, float]:
    """Gap text: points for a percentage, percent otherwise. Returns (text, size)."""
    d = abs(v - ref)
    if c.figure.change_kind == "pp":
        return t.num(f"{d:.1f} pts", round(d, 1), "gap"), d
    rel = d / abs(ref) * 100 if ref else 0.0
    return t.num(f"{rel:.1f}%", round(rel, 1), "gap"), rel


# --- detectors ------------------------------------------------------------------

def _confirmed_outlier(c: Candidate, place: str) -> bool:
    """An extreme value (robust z >= 3.5) counts only when the previous period was also extreme."""
    prev = stats.clean(c.values.previous_places.get(c.fid, {}) or {})
    z = stats.mad_z(prev)
    now = stats.mad_z(c.rankable).get(place, 0)
    return place in z and abs(z[place]) >= Z_STANDOUT and (z[place] > 0) == (now > 0)


def stands_out(c: Candidate, scope: Scope) -> list[Finding]:
    if c.meaning.kind != "rate" or not c.directed or len(c.rankable) < MIN_STANDOUT_PLACES:
        return []
    q = stats.quantiles(list(c.rankable.values()))
    if q is None:
        return []
    q1, median, q3 = q
    iqr = q3 - q1
    z = stats.mad_z(c.rankable)
    ordered = best_first(c.rankable, c.meaning.direction)
    parent = c.values.overall.get(c.fid)
    parent_name = scope.name if not scope.district else scope.state
    out = []
    for end, (place, v) in (("worst", ordered[-1]), ("best", ordered[0])):
        dist = abs(v - median)
        passes = (iqr > 0 and dist >= IQR_K * iqr) or abs(z.get(place, 0)) >= Z_STANDOUT
        if not passes:
            continue
        if "outlier" in c.place_flags.get(place, []) and not _confirmed_outlier(c, place):
            continue
        t = _Text()
        high = (end == "best") == (c.meaning.direction == "up")
        word = "highest" if high else "lowest"
        sentence = f"{place} has the {word} {c.label} at {t.value(v, c.figure.unit, place)}"
        if stats.is_number(parent):
            gap, _ = _gap(c, v, parent, t)
            sentence += f", {gap} {'above' if v >= parent else 'below'} {parent_name}"
            t.value(parent, c.figure.unit, parent_name)
        size = min(1.0, dist / iqr) if iqr > 0 else min(1.0, abs(z.get(place, 0)) / 4)
        reach, rel = _reach(c, [place]), _reliability(c, len(c.rankable))
        key = _key("stands_out", [c.fid], scope, end)
        out.append(Finding(key, "stands_out", sentence + ".", t.numbers, size * reach * rel,
                           {"size": size, "reach": reach, "reliability": rel}, [c.fid],
                           _filter_for(c, scope, place), _ranking_proof(c, place, key)))
    return out


def gap_to_parent(c: Candidate, scope: Scope) -> list[Finding]:
    if c.meaning.kind != "rate" or not c.directed or scope.is_india:
        return []
    if scope.district:
        v, ref, place, parent_name = c.places.get(scope.district), c.values.overall.get(c.fid), scope.district, scope.state
        if "over_100" in c.place_flags.get(place, []) or "negative" in c.place_flags.get(place, []):
            return []
    else:
        v, ref, place, parent_name = c.values.overall.get(c.fid), c.values.parent.get(c.fid), scope.state, "India"
    if not (stats.is_number(v) and stats.is_number(ref)):
        return []
    if c.figure.unit == "%" and (v > trust.OVER or ref > trust.OVER):
        return []
    d = v - ref
    need = max(GAP_PTS, GAP_REL * abs(ref)) if c.figure.unit == "%" else GAP_REL * abs(ref)
    if abs(d) < need or need == 0:
        return []
    t = _Text()
    better = (d > 0) == (c.meaning.direction == "up")
    gap, _ = _gap(c, v, ref, t)
    sentence = (f"{place} is {gap} {'ahead of' if better else 'behind'} {parent_name} on {c.label} "
                f"({t.value(v, c.figure.unit, place)} against {t.value(ref, c.figure.unit, parent_name)}).")
    size = min(1.0, abs(d) / (abs(ref) * 0.3)) if ref else 1.0
    rel = _reliability(c, max(1, len(c.rankable)))
    key = _key("gap", [c.fid], scope)
    items = [{"name": parent_name, "value": round(ref, 4), "text": fmt.value(ref, c.figure.unit),
              "tip": f"{parent_name}: {fmt.value(ref, c.figure.unit)}"},
             {"name": place, "value": round(v, 4), "text": fmt.value(v, c.figure.unit),
              "tip": f"{place}: {fmt.value(v, c.figure.unit)}"}]
    proof = _panel(key, "gap", c.label, "The place against its parent",
                   [c.fid], bars.ranked_bars(items, c.figure.unit, None, highlight=place), height=160)
    return [Finding(key, "gap", sentence, t.numbers, size * 1.0 * rel,
                    {"size": size, "reach": 1.0, "reliability": rel}, [c.fid], _filter_for(c, scope), proof)]


def _deltas(c: Candidate) -> tuple[dict[str, float], dict[str, float]]:
    prev = {p: v for p, v in stats.clean(c.values.previous_places.get(c.fid, {}) or {}).items()
            if not (c.figure.unit == "%" and v > trust.OVER) and v >= 0}
    out = {}
    for p in sorted(set(c.rankable) & set(prev)):
        if c.figure.change_kind == "pp":
            out[p] = c.rankable[p] - prev[p]
        elif prev[p]:
            out[p] = (c.rankable[p] - prev[p]) / abs(prev[p]) * 100
    return out, prev


def _big_enough(c: Candidate, d: float, prev: float) -> bool:
    if c.figure.change_kind == "pp":
        return abs(d) >= max(CHANGE_PTS, CHANGE_REL * abs(prev))
    return abs(d) >= CHANGE_REL * 100


def change(c: Candidate, scope: Scope) -> list[Finding]:
    if not c.directed or c.values.prev_mode.get(c.fid) is None and not c.values.previous_places.get(c.fid):
        return []
    if any(f.type == "no_period" for f in c.flags):
        return []
    deltas, prev = _deltas(c)
    if len(deltas) < MIN_CHANGE_PLACES:
        return []
    up = c.meaning.direction == "up"
    better = {p: d for p, d in deltas.items() if (d > 0) == up and d != 0 and _big_enough(c, d, prev[p])}
    worse = {p: d for p, d in deltas.items() if (d > 0) != up and d != 0 and _big_enough(c, d, prev[p])}
    out = []
    key = _key("change", [c.fid], scope)
    pick = lambda pool: max(pool.items(), key=lambda kv: (abs(kv[1]), kv[0])) if pool else None  # noqa: E731
    a, b = pick(better), pick(worse)
    if a or b:
        t = _Text()
        parts = []
        if a:
            parts.append(f"{a[0]} improved most on {c.label} "
                         f"({t.num(fmt.change(a[1], c.figure.unit, c.figure.change_kind), round(a[1], 1), a[0])})")
        if b:
            parts.append(f"{b[0]} slipped most "
                         f"({t.num(fmt.change(b[1], c.figure.unit, c.figure.change_kind), round(b[1], 1), b[0])})")
        q = stats.quantiles(list(c.rankable.values()))
        spread = (q[2] - q[0]) if q else 0
        biggest = max(abs(x[1]) for x in (a, b) if x)
        size = min(1.0, biggest / spread) if spread > 0 else 0.5
        places = [x[0] for x in (a, b) if x]
        reach, rel = _reach(c, places), _reliability(c, len(deltas))
        chosen = sorted(([a] if a else []) + ([b] if b else []), key=lambda kv: -kv[1])
        items = [{"name": p, "value": round(d, 4), "text": fmt.change(d, c.figure.unit, c.figure.change_kind),
                  "tip": f"{p}: {fmt.change(d, c.figure.unit, c.figure.change_kind)}",
                  "verdict": "better" if (d > 0) == up else "worse"} for p, d in chosen]
        proof = _panel(key, "movers", c.label, "Biggest changes since the previous period", [c.fid],
                       bars.diverging_bars(items, "pts" if c.figure.change_kind == "pp" else "%"), height=160)
        out.append(Finding(key, "change", "; ".join(parts) + ".", t.numbers, size * reach * rel,
                           {"size": size, "reach": reach, "reliability": rel}, [c.fid],
                           _filter_for(c, scope), proof))
    improved = sum(1 for d in deltas.values() if (d > 0) == up and d != 0)
    if improved / len(deltas) < WORSENED_SHARE:
        t = _Text()
        worse_n = sum(1 for d in deltas.values() if (d > 0) != up and d != 0)
        if worse_n:
            sentence = (f"{t.count(worse_n, 'places worse')} of {t.count(len(deltas), 'places compared')} "
                        f"{_level(c.values)} got worse on {c.label}.")
            size = 1 - improved / len(deltas)
            rel = _reliability(c, len(deltas))
            wkey = _key("change", [c.fid], scope, "worsened")
            proof_items = sorted(deltas.items(), key=lambda kv: kv[1])
            items = [{"name": p, "value": round(d, 4), "text": fmt.change(d, c.figure.unit, c.figure.change_kind),
                      "tip": f"{p}: {fmt.change(d, c.figure.unit, c.figure.change_kind)}",
                      "verdict": "better" if (d > 0) == up else "worse"} for p, d in proof_items[:15]]
            proof = _panel(wkey, "movers", c.label, "Change in every place", [c.fid],
                           bars.diverging_bars(items, "pts" if c.figure.change_kind == "pp" else "%"),
                           height=max(200, 22 * len(items) + 50))
            out.append(Finding(wkey, "change", sentence, t.numbers, size * 1.0 * rel,
                               {"size": size, "reach": 1.0, "reliability": rel}, [c.fid],
                               _filter_for(c, scope), proof))
    return out


def turning_point(c: Candidate, scope: Scope) -> list[Finding]:
    points = [(p, v) for p, v in c.trend if stats.is_number(v)]
    if not c.directed or len(points) < MIN_TURN_PERIODS:
        return []
    diffs = [b[1] - a[1] for a, b in zip(points, points[1:])]
    last = diffs[-1]
    if last == 0:
        return []
    run = 0
    for d in reversed(diffs[:-1]):
        if d != 0 and (d > 0) != (last > 0):
            run += 1
        else:
            break
    if run < 2:
        return []
    t = _Text()
    period = points[-1][0]
    verb, before = ("rose", "falling") if last > 0 else ("fell", "rising")
    sentence = (f"{c.label} {verb} in {period} after {before} for {t.count(run, 'periods')} periods "
                f"({t.value(points[-2][1], c.figure.unit, points[-2][0])} to "
                f"{t.value(points[-1][1], c.figure.unit, period)}).")
    prior = sum(abs(d) for d in diffs[-1 - run:-1]) / run
    size = min(1.0, abs(last) / prior) if prior else 0.5
    rel = _reliability(c, len(c.rankable) or FEW_PLACES)
    key = _key("turning_point", [c.fid], scope)
    proof = _panel(key, "trend", c.label, "The last change reverses the run before it", [c.fid],
                   line.trend([p for p, _ in points], [{"name": scope.name,
                                                        "values": [round(v, 4) for _, v in points]}],
                              c.figure.unit, None))
    return [Finding(key, "turning_point", sentence, t.numbers, size * rel,
                    {"size": size, "reach": 1.0, "reliability": rel}, [c.fid], _filter_for(c, scope), proof)]


def concentration(c: Candidate, scope: Scope) -> list[Finding]:
    if c.meaning.kind != "count":
        return []
    values = {p: v for p, v in stats.clean(c.places).items() if v >= 0}
    total = sum(values.values())
    if len(values) < MIN_CONCENTRATION_PLACES or total <= 0:
        return []
    ordered = sorted(values.items(), key=lambda kv: (-kv[1], kv[0]))
    top3 = sum(v for _, v in ordered[:3]) / total
    k = max(1, round(len(ordered) * 0.2))
    top20 = sum(v for _, v in ordered[:k]) / total
    if top3 < TOP3_SHARE and top20 < TOP20_SHARE:
        return []
    t = _Text()
    if top3 >= TOP3_SHARE:
        names = [p for p, _ in ordered[:3]]
        share = top3
        who = f"{names[0]}, {names[1]} and {names[2]}"
    else:
        names = [p for p, _ in ordered[:k]]
        share = top20
        who = f"The top {t.count(k, 'places')} {_level(c.values)}"
    area = scope.state if scope.district else scope.name   # at a district the places are its state's
    sentence = (f"{who} hold {t.num(f'{share * 100:.0f}%', share * 100, 'share')} of all "
                f"{t.value(total, '', 'total')} {c.label.lower()} in {area}.")
    key = _key("concentration", [c.fid], scope)
    nodes = [{"name": p, "value": round(v, 4), "filter": rules.filter_for_place(c.values, c.scope_state, p)}
             for p, v in ordered]
    proof = _panel(key, "share", c.label, "Share of the total by place", [c.fid], treemap.treemap(nodes))
    rel = _reliability(c, len(values))
    return [Finding(key, "concentration", sentence, t.numbers, share * rel,
                    {"size": share, "reach": 1.0, "reliability": rel}, [c.fid], _filter_for(c, scope), proof)]


def near_duplicate(a: Candidate, b: Candidate, rho: float | None) -> bool:
    return _near_dup(a.figure, a.meaning, b.figure, b.meaning, rho)


def moves_together(cands: list[Candidate], scope: Scope) -> list[Finding]:
    rates = sorted((c for c in cands if c.meaning.kind == "rate" and c.directed and len(c.rankable) >= MIN_SHARED),
                   key=lambda c: c.fid)
    out = []
    for i, a in enumerate(rates):
        for b in rates[i + 1:]:
            rho, n = stats.spearman(a.rankable, b.rankable)
            if rho is None or n < MIN_SHARED or abs(rho) < RHO_TOGETHER or near_duplicate(a, b, rho):
                continue
            t = _Text()
            r = t.num(f"{rho:.2f}", round(rho, 2), "rho")
            if rho > 0:
                sentence = f"Where {a.label} is low, {b.label} is also low (ρ = {r}). Association, not cause."
            else:
                sentence = f"Where {a.label} is high, {b.label} is low (ρ = {r}). Association, not cause."
            shared = sorted(set(a.rankable) & set(b.rankable))
            size = abs(rho)
            reach = min(1.0, n / _scope_places(a))
            rel = min(_reliability(a, n), _reliability(b, n))
            key = _key("moves_together", [a.fid, b.fid], scope)
            points = [{"name": p, "x": round(b.rankable[p], 4), "y": round(a.rankable[p], 4), "size": None,
                       "tip": f"{p}: {fmt.value(b.rankable[p], b.figure.unit)}, {fmt.value(a.rankable[p], a.figure.unit)}",
                       "filter": rules.filter_for_place(a.values, a.scope_state, p), "label": False}
                      for p in shared]
            proof = _panel(key, "cross_section", f"{a.label} and {b.label}", "Each dot is a place",
                           [a.fid, b.fid], scatter.scatter(points, b.label, a.label, None), height=300)
            out.append(Finding(key, "moves_together", sentence, t.numbers, size * reach * rel,
                               {"size": size, "reach": reach, "reliability": rel}, [a.fid, b.fid],
                               {"indicator": a.fid, **({"state": scope.state} if scope.state else {})}, proof))
    return out


def _bottom_fifth(cands: list[Candidate]) -> tuple[list[Candidate], dict[str, int], dict[str, int]]:
    usable = sorted((c for c in cands if c.directed and len(c.rankable) >= rules.MIN_PLACES), key=lambda c: c.fid)
    behind: dict[str, int] = {}
    have: dict[str, int] = {}
    for c in usable:
        scores = rules.percentile_scores(c.rankable, c.meaning.direction)
        for p, s in scores.items():
            have[p] = have.get(p, 0) + 1
            if s <= BOTTOM_FIFTH * 100:
                behind[p] = behind.get(p, 0) + 1
    return usable, behind, have


def behind_on_many(cands: list[Candidate], scope: Scope) -> list[Finding]:
    usable, behind, have = _bottom_fifth(cands)
    if len(usable) < MANY:
        return []
    places = sorted(p for p, n in behind.items() if n >= MANY and n >= have[p] / 2)
    if not places:
        return []
    t = _Text()
    level = _level(usable[0].values, len(places))
    if len(places) <= 3:
        who = ", ".join(places[:-1]) + (" and " if len(places) > 1 else "") + places[-1]
        verb = "is" if len(places) == 1 else "are"
        sentence = f"{who} {verb} in the bottom fifth on {MANY} or more indicators."
    else:
        sentence = (f"{t.count(len(places), level)} {level} are in the bottom fifth on "
                    f"{MANY} or more indicators.")
    total_places = len(have) or 1
    size = min(1.0, len(places) / max(1.0, BOTTOM_FIFTH * total_places))
    first = usable[0]
    reach = _reach(first, places)
    rel = min(_reliability(c, len(c.rankable)) for c in usable)
    key = _key("behind_on_many", [c.fid for c in usable], scope)
    proof = rules.place_indicator_panel([Other(c.figure, c.meaning, c.places, None, c.place_flags) for c in usable],
                                        first.values.level, section="finding", key=f"finding.{key}",
                                        title="Places across indicators",
                                        filter_of=lambda p: rules.filter_for_place(first.values, scope.state, p))
    return [Finding(key, "behind_on_many", sentence, t.numbers, size * reach * rel,
                    {"size": size, "reach": reach, "reliability": rel}, [c.fid for c in usable],
                    {**({"state": scope.state} if scope.state else {})}, proof)]


def _shortfall(c: Candidate) -> dict[str, float]:
    base = c.base_places or {}
    out = {}
    for p, rate in c.rankable.items():
        b = base.get(p)
        if stats.is_number(b) and b > 0 and 0 <= rate <= 100:
            out[p] = (100 - rate) / 100 * b
    return out


def people_affected(c: Candidate, scope: Scope) -> list[Finding]:
    if c.meaning.direction != "up" or c.figure.unit != "%" or not c.base_places:
        return []
    short = _shortfall(c)
    total = sum(short.values())
    if len(short) < rules.MIN_PLACES or total <= 0:
        return []
    place, k = max(short.items(), key=lambda kv: (kv[1], kv[0]))
    t = _Text()
    base_word = (c.base_label or "people").lower()
    sentence = (f"{place} accounts for {t.count(round(k), place)} of the {t.count(round(total), 'total')} "
                f"{base_word} without {c.label.lower()}.")
    size = k / total
    rel = _reliability(c, len(short))
    key = _key("people_affected", [c.fid], scope)
    proof = _panel(key, "people_affected", f"{base_word.capitalize()} without {c.label.lower()}",
                   "Shortfall = (100% − rate) × base, per place", [c.fid],
                   _shortfall_bars(c, short), height=max(200, 22 * min(15, len(short)) + 50))
    return [Finding(key, "people_affected", sentence, t.numbers, size * 1.0 * rel,
                    {"size": size, "reach": 1.0, "reliability": rel}, [c.fid], _filter_for(c, scope, place), proof)]


def _shortfall_bars(c: Candidate, short: dict[str, float]) -> dict:
    top = sorted(short.items(), key=lambda kv: (-kv[1], kv[0]))[:15]
    items = [{"name": p, "value": round(v), "text": fmt.value(round(v), ""),
              "tip": f"{p}: {fmt.value(round(v), '')}",
              "filter": rules.filter_for_place(c.values, c.scope_state, p)} for p, v in top]
    return bars.breakdown_bars(items, "", stacked=False)


def data_warning(c: Candidate, scope: Scope) -> list[Finding]:
    values = stats.clean(c.places)
    if not values:
        return []
    out = []
    for flag in c.flags:
        if flag.type in ("over_100", "negative"):
            share = len(flag.places) / len(values)
            if share < WARN_SHARE:
                continue
            t = _Text()
            what = f"above {t.num('100%', 100, 'limit')}" if flag.type == "over_100" else "below zero"
            sentence = (f"{t.count(len(flag.places), 'flagged')} of {t.count(len(values), 'values')} "
                        f"{_level(c.values)} values on {c.label} are {what}: not ranked.")
        elif flag.type == "low_coverage":
            missing = _scope_places(c) - len(values)
            share = missing / _scope_places(c)
            if share < WARN_SHARE:
                continue
            t = _Text()
            sentence = (f"Only {t.count(len(values), 'reported')} of {t.count(_scope_places(c), 'places')} "
                        f"{_level(c.values)} reported {c.label}.")
        else:
            continue
        key = _key("data_warning", [c.fid], scope, flag.type)
        proof = _ranking_proof(c, "", key) if len(c.rankable) >= 2 else None
        if proof is None:
            continue
        out.append(Finding(key, "data_warning", sentence, t.numbers, min(1.0, share),
                           {"size": min(1.0, share), "reach": 1.0, "reliability": 1.0}, [c.fid],
                           _filter_for(c, scope), proof))
    return out


def detect(cands: list[Candidate], scope: Scope, dismissed: set[str]) -> list[Finding]:
    found: list[Finding] = []
    for c in cands:
        for detector in (stands_out, change, people_affected, gap_to_parent, concentration,
                         turning_point, data_warning):
            found.extend(detector(c, scope))
    found.extend(behind_on_many(cands, scope))
    found.extend(moves_together(cands, scope))
    return [f for f in found if dismiss_key(f) not in dismissed]


def rank(findings: list[Finding], top: int = 5) -> list[Finding]:
    ordered = sorted(findings, key=lambda f: (-round(f.score, 9), TYPE_ORDER.index(f.type), f.key))
    per_figure: dict[str, int] = {}
    per_type: dict[str, int] = {}
    out = []
    for f in ordered:
        if per_type.get(f.type, 0) >= PER_TYPE or any(per_figure.get(x, 0) >= PER_FIGURE for x in f.figures):
            continue
        out.append(f)
        per_type[f.type] = per_type.get(f.type, 0) + 1
        for x in f.figures:
            per_figure[x] = per_figure.get(x, 0) + 1
        if len(out) == top:
            break
    return out


def act_panels(cands: list[Candidate], scope: Scope) -> list[Panel]:
    """'Where to act': places behind on several indicators, and people affected."""
    out = []
    usable, behind, have = _bottom_fifth(cands)
    if len(usable) >= MANY:
        heat = rules.place_indicator_panel(
            [Other(c.figure, c.meaning, c.places, None, c.place_flags) for c in usable],
            usable[0].values.level, section="act", key="act.behind_on_many",
            title="Places behind on several indicators",
            filter_of=lambda p: rules.filter_for_place(usable[0].values, scope.state, p))
        if heat is not None:
            out.append(heat)
    best = None
    for c in cands:
        if c.meaning.direction == "up" and c.figure.unit == "%" and c.base_places:
            short = _shortfall(c)
            if len(short) >= rules.MIN_PLACES and (best is None or sum(short.values()) > best[1]):
                best = (c, sum(short.values()), short)
    if best is not None:
        c, total, short = best
        base_word = (c.base_label or "people").lower()
        out.append(Panel(key="act.people_affected", type="people_affected", section="act",
                         title=f"{base_word.capitalize()} without {c.label.lower()}",
                         why="Coverage rate with a base count: shortfall = (100% − rate) × base, per place",
                         figures=[c.fid], size="half", height=max(240, 22 * min(15, len(short)) + 60),
                         option=_shortfall_bars(c, short), interactions={"click": "filter"}))
    return out
