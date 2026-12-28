"""The what-if (spec §5.9): someone changes one or more figures at a place, and the arrows carry the
change on, step by step, today and in the estimate years. No model runs.

`Web` holds the arrows, `solve` works out one year:
- a figure the person changed keeps their value; arrows into it are ignored;
- a changed total made of parts shares its change over them in proportion (parts the person also
  set keep theirs), so the parts and anything they feed stay consistent;
- sum / contains: total′ = total + Σ(part′ − part);
- ratio: r′ = r × (a′ ÷ a) ÷ (b′ ÷ b), which is a′ ÷ b′ × k where the file's numbers are exact, and
  moves an estimated rate by the same share;
- product: y′ = y × Π(x′ ÷ x); weighted: y′ = y + Σ w × (x′ − x);
- pattern: y′ = y × (x′ ÷ x)^b, or y′ = y + b × (x′ − x) on the raw scale.
Lows and highs follow the same arithmetic. A pattern's strength has a range of its own: its effect is
also worked out at both ends (`span`), carried on through every later arrow, and widens the result.
"""
from __future__ import annotations

import math
from collections import defaultdict
from dataclasses import dataclass, field
from typing import NamedTuple

from app.db.session import SessionLocal
from app.models.sectors import SecValue
from app.modules.dashboard.charts import option, point
from app.modules.dashboard.charts.palette import ACCENT, NEUTRAL, PALETTE
from app.modules.sectors import dashboard, formulas, patterns
from app.modules.sectors.dashboard import BadChoice, Build, mark, num, shown

MAX_CHANGES = 5
MAX_PANELS = 6
EPS = 1e-9


class Num(NamedTuple):
    """A value with its range; low/high are None where the file gives none."""
    value: float
    low: float | None = None
    high: float | None = None

    @property
    def lo(self) -> float:
        return self.value if self.low is None else self.low

    @property
    def hi(self) -> float:
        return self.value if self.high is None else self.high

    def times(self, k: float) -> "Num":
        return Num(self.value * k, None if self.low is None else self.low * k,
                   None if self.high is None else self.high * k)


class Web:
    """The sector's exact arrows, read from its model."""

    def __init__(self, model: dict):
        self.figures = model.get("figures") or {}
        self.totals = model.get("totals") or {}
        self.contains = model.get("contains") or {}
        self.ratios = model.get("ratios") or {}
        self.formulas = model.get("formulas") or {}
        exact = {*self.contains, *self.ratios, *self.totals, *self.formulas}
        self.patterns = {y: ps for y, ps in (model.get("patterns") or {}).items() if y not in exact}
        self.into: dict[str, list[str]] = {**{y: [p["figure"] for p in ps] for y, ps in self.patterns.items()},
                                           **{t: list(p) for t, p in self.contains.items()},
                                           **{y: list(f["inputs"]) for y, f in self.formulas.items()},
                                           **{r: [x["numerator"], x["denominator"]] for r, x in self.ratios.items()},
                                           **{t: list(p) for t, p in self.totals.items()}}
        self.onward: dict[str, list[str]] = defaultdict(list)
        for to, froms in self.into.items():
            for f in froms:
                self.onward[f].append(to)

    def kind(self, figure: str) -> str | None:
        """How a figure is worked out: sum | ratio | product | weighted | contains | pattern | None."""
        if figure in self.formulas and figure not in self.totals and figure not in self.ratios:
            return self.formulas[figure]["kind"]
        return ("sum" if figure in self.totals else "ratio" if figure in self.ratios
                else "contains" if figure in self.contains else "pattern" if figure in self.patterns else None)

    def _walk(self, start, step) -> set[str]:
        seen, todo = set(start), list(start)
        while todo:
            for n in step.get(todo.pop(), ()):
                if n not in seen:
                    seen.add(n)
                    todo.append(n)
        return seen

    def reached(self, figures) -> set[str]:
        """The figures a change can move: the parts of changed totals, then everything onward."""
        return self._walk(self._walk(figures, self.totals), self.onward)

    def leading_into(self, figure: str) -> set[str]:
        return self._walk([figure], self.into) - {figure}

    def exactly_into(self, figure: str) -> set[str]:
        """The figures this one is worked out from, patterns left aside."""
        exact = {k: v for k, v in self.into.items() if k not in self.patterns}
        return self._walk([figure], exact) - {figure}

    def pattern_between(self, start: str, end: str) -> bool:
        """Whether any way from start to end goes through a pattern."""
        after, before = self._walk([start], self.onward), self._walk([end], self.into)
        return any(y in before and any(p["figure"] in after for p in ps) for y, ps in self.patterns.items())

    def order(self, figures: set[str]) -> list[str]:
        """Each figure after everything that points into it."""
        out, seen = [], set()

        def visit(f: str) -> None:
            stack = [(f, iter(self.into.get(f, ())))]
            seen.add(f)
            while stack:
                at, inputs = stack[-1]
                nxt = next((i for i in inputs if i in figures and i not in seen), None)
                if nxt is None:
                    out.append(at)
                    stack.pop()
                else:
                    seen.add(nxt)
                    stack.append((nxt, iter(self.into.get(nxt, ()))))

        for f in sorted(figures):
            if f not in seen:
                visit(f)
        return out


@dataclass
class Solved:
    after: dict[str, Num]                                # every figure that was set or moved
    shared: dict[str, str] = field(default_factory=dict)  # part -> the total whose change it shares
    clash: list[str] = field(default_factory=list)        # totals their parts no longer add up to
    below: list[str] = field(default_factory=list)        # bigger totals now smaller than their known parts
    capped: list[str] = field(default_factory=list)       # held at 0 or 100%
    learned: dict[str, list[str]] = field(default_factory=dict)   # moved by a pattern -> the figures it came from
    silent: list[str] = field(default_factory=list)       # a pattern on the log scale met a zero
    span: dict[str, tuple[float, float]] = field(default_factory=dict)   # where the patterns' doubt puts it


def _power(ratio: float, strength: float) -> float:
    """ratio ^ strength, held at a size that can still be worked with."""
    return math.exp(max(-200.0, min(200.0, strength * math.log(ratio))))


def _clamped(web: Web, figure: str, before: Num, n: Num) -> Num:
    unit = (web.figures.get(figure) or {}).get("unit")
    top = 1.0 if unit == "fraction" else 100.0 if unit == "percent" else math.inf
    bottom = 0.0 if top < math.inf or unit in ("count", "money") or before.lo >= 0 else -math.inf
    # A file's own value can already be outside (coverage of 108%, a growth of −2%): it never moves
    # further out, but it isn't pulled back in either.
    top, bottom = max(top, before.hi), min(bottom, before.lo)
    clip = lambda x: min(max(x, bottom), top)  # noqa: E731
    v = clip(n.value)
    return Num(v, None if n.low is None else min(clip(n.low), v), None if n.high is None else max(clip(n.high), v))


def solve(web: Web, base: dict[str, Num], pins: dict[str, Num], reach: set[str] | None = None,
          order: list[str] | None = None) -> Solved:
    """One year. `base`: every figure's value before; `pins`: the figures set, with their values.
    `reach` / `order` can be passed in when the same figures are set again and again (levers)."""
    out = Solved(dict(pins))
    fixed = set(pins)

    ends = lambda f: out.span.get(f) or (  # noqa: E731
        (out.after[f].value,) * 2 if f in out.after else (base[f].value,) * 2)

    def put(f: str, n: Num, span: tuple[float, float] | None = None) -> None:
        out.after[f] = _clamped(web, f, base[f], n)
        if span is not None and span[1] - span[0] > EPS * max(abs(n.value), 1e-12):
            held = [_clamped(web, f, base[f], Num(v)).value for v in span]
            out.span[f] = (min(*held, out.after[f].value), max(*held, out.after[f].value))
        if abs(out.after[f].value - n.value) > 1e-6 * max(abs(n.value), 1e-9):
            out.capped.append(f)

    def share(total: str, target: float) -> None:
        parts = [p for p in web.totals[total] if p in base]
        held = [p for p in parts if p in pins]
        free = [p for p in parts if p not in pins]
        room_before = base[total].value - sum(base[p].value for p in held)
        room = target - sum(pins[p].value for p in held)
        if not free or room_before <= EPS * abs(base[total].value):
            return
        factor = max(0.0, room) / room_before
        for p in free:
            if p in fixed:
                continue
            put(p, base[p].times(factor))
            out.shared[p] = total
            fixed.add(p)
            if p in web.totals:
                share(p, out.after[p].value)

    for f in pins:
        if f in web.totals and f in base:
            share(f, pins[f].value)

    def by_pattern(f: str, b: Num) -> None:
        ps = [p for p in web.patterns[f] if p["figure"] in out.after and p["figure"] in base]
        out.learned[f] = [p["figure"] for p in ps]
        if ps[0]["scale"] == "log":
            main, low, high = 1.0, 1.0, 1.0
            for p in ps:
                x0, x1 = base[p["figure"]].value, out.after[p["figure"]].value
                spans = [v for v in ends(p["figure"]) if v > 0]
                if x0 <= 0 or x1 <= 0 or not spans:
                    out.silent.append(f)
                    return
                effects = [_power(v / x0, s) for v in (x1, *spans) for s in (p["strength"], p["low"], p["high"])]
                main, low, high = main * _power(x1 / x0, p["strength"]), low * min(effects), high * max(effects)
            put(f, b.times(main), tuple(sorted((b.value * low, b.value * high))))
        else:
            main = low = high = 0.0
            for p in ps:
                x0, x1 = base[p["figure"]].value, out.after[p["figure"]].value
                effects = [(v - x0) * s for v in (x1, *ends(p["figure"])) for s in (p["strength"], p["low"], p["high"])]
                main, low, high = main + (x1 - x0) * p["strength"], low + min(effects), high + max(effects)
            put(f, Num(b.value + main, None if b.low is None else b.low + main, None if b.high is None else b.high + main),
                (b.value + low, b.value + high))

    if order is None:
        order = web.order(web.reached(pins) if reach is None else reach)
    for f in order:
        if f in fixed or f not in base:
            continue
        moved = [i for i in web.into.get(f, ()) if i in out.after and i in base]
        if not moved:
            continue
        b = base[f]
        if web.kind(f) == "pattern":
            by_pattern(f, b)
            continue
        if web.kind(f) == "ratio":
            r, span = web.ratios[f], None
            now = {i: out.after.get(i, base.get(i)) for i in (r["numerator"], r["denominator"])}
            a, d = now[r["numerator"]], now[r["denominator"]]
            if a is None or d is None or d.value == 0:
                continue
            a0, d0 = base[r["numerator"]].value, base[r["denominator"]].value
            if a0 and d0:
                new = b.times((a.value / a0) / (d.value / d0))
                quotients = [x / y for x in ends(r["numerator"]) for y in ends(r["denominator"]) if y]
                if quotients:
                    scale = b.value * d0 / a0
                    span = (min(q * scale for q in quotients), max(q * scale for q in quotients))
            else:
                new = Num(a.value / d.value * r["k"])
        elif web.kind(f) == "product":
            if any(base[i].value == 0 for i in moved):
                inputs = web.formulas[f]["inputs"]
                if any(i not in base for i in inputs):
                    continue
                new, span = Num(math.prod(out.after.get(i, base[i]).value for i in inputs) / web.formulas[f]["k"]), None
            else:
                new = b.times(math.prod(out.after[i].value / base[i].value for i in moved))
                span = tuple(b.value * math.prod(ends(i)[e] / base[i].value for i in moved) for e in (0, 1))
        elif web.kind(f) == "weighted":
            weight = dict(zip(web.formulas[f]["inputs"], web.formulas[f]["weights"]))
            move = sum(weight[i] * (out.after[i].value - base[i].value) for i in moved)
            new = Num(b.value + move, None if b.low is None else b.low + move, None if b.high is None else b.high + move)
            span = tuple(b.value + sum(weight[i] * (ends(i)[e] - base[i].value) for i in moved) for e in (0, 1))
        else:
            diff = [(out.after[i], base[i]) for i in moved]
            new = Num(b.value + sum(x.value - y.value for x, y in diff),
                      None if b.low is None else b.low + sum(x.lo - y.lo for x, y in diff),
                      None if b.high is None else b.high + sum(x.hi - y.hi for x, y in diff))
            span = tuple(b.value + sum(ends(i)[e] - base[i].value for i in moved) for e in (0, 1))
        put(f, new, span)
    _flag(web, base, out)
    for f, (low, high) in out.span.items():
        n = out.after[f]
        out.after[f] = _clamped(web, f, base[f], Num(n.value, n.lo - (n.value - low), n.hi + (high - n.value)))
    return out


def _flag(web: Web, base: dict[str, Num], out: Solved) -> None:
    """Results that can't all be true together (where the numbers before did fit)."""
    touched = {t for f in out.after for t in (f, *web.onward.get(f, ())) if t in base}
    for t in sorted(touched):
        parts = web.totals.get(t) or web.contains.get(t)
        if not parts or any(p not in base for p in parts):
            continue
        now = lambda k: out.after.get(k, base[k]).value  # noqa: E731
        before, after = sum(base[p].value for p in parts), sum(now(p) for p in parts)
        slack = 0.005 * max(abs(base[t].value), abs(now(t)))
        if t in web.totals:
            if abs(before - base[t].value) <= slack < abs(after - now(t)):
                out.clash.append(t)
        elif before - base[t].value <= slack < after - now(t):
            out.below.append(t)


# --- the values at a place ---------------------------------------------------------------------------

@dataclass
class Line:
    """One figure at one place: its years in order, actuals then estimates."""
    periods: list[str | None]
    starts: dict[str | None, int | None]
    values: dict[str | None, Num]
    estimated: set[str | None]
    latest: str | None                       # the latest data year (None for a snapshot)

    @property
    def open(self) -> list[str | None]:
        """The years a change can start from: the latest data year and the estimate years."""
        return [self.latest, *(p for p in self.periods if p in self.estimated)]


def lines(build: Build, place: str, keys) -> dict[str, Line]:
    keys, rows = sorted(keys), []
    db = SessionLocal()
    try:
        for i in range(0, len(keys), 500):
            rows += (db.query(SecValue.figure_key, SecValue.period, SecValue.start_year, SecValue.value, SecValue.low,
                              SecValue.high, SecValue.kind)
                     .filter(SecValue.job_id == build.id, SecValue.place == place,
                             SecValue.figure_key.in_(keys[i:i + 500])).all())
    finally:
        db.close()
    by: dict[str, list] = defaultdict(list)
    for r in rows:
        by[r[0]].append(r)
    out = {}
    for k, mine in by.items():
        mine.sort(key=lambda r: (r[6] == "estimate", r[2] or 0))
        actual = [r[1] for r in mine if r[6] == "actual"]
        if not actual:
            continue
        # An actual always wins over an estimate of the same year.
        rows_of = {r[1]: r for r in reversed(mine)}
        periods = list(dict.fromkeys(r[1] for r in mine))
        out[k] = Line(periods, {p: rows_of[p][2] for p in periods},
                      {p: Num(r[3], r[4], r[5]) for p, r in rows_of.items()},
                      {p for p, r in rows_of.items() if r[6] == "estimate"}, actual[-1])
    return out


# --- words -------------------------------------------------------------------------------------------

def short_names(build: Build, keys) -> dict[str, str]:
    """A figure's name without its value column ("Maternal hemorrhage") while that stays unique."""
    figs = build.model["figures"]
    short = {k: " · ".join(str(v) for v in (figs[k].get("categories") or {}).values()) or figs[k]["name"] for k in keys}
    seen: dict[str, int] = defaultdict(int)
    for s in short.values():
        seen[s] += 1
    return {k: s if seen[s] == 1 else figs[k]["name"] for k, s in short.items()}


def pattern_words(figs: dict, arrow: dict, x: str, y: str) -> str:
    """The pattern's fixed sentence, amounts in each figure's own unit."""
    def amount(which: str, v: float) -> str:
        unit = figs[arrow["from"] if which == "x" else arrow["to"]]["unit"]
        return f"{dashboard._sig(abs(shown(v, unit)))} points" if mark(unit) else num(abs(v), unit)

    return patterns.sentence(arrow, x, y, amount)


def signed(percent: float) -> str:
    """−30%, −9.6%, +0.04%."""
    size = abs(percent)
    if size < 1e-6:
        return "0%"
    text = f"{size:.1f}" if size >= 0.095 else f"{size:.2g}"
    return ("−" if percent < 0 else "+") + (text[:-2] if text.endswith(".0") else text) + "%"


def _entry(n: Num, unit: str) -> dict:
    out = {"value": shown(n.value, unit), "text": num(n.value, unit), "low": shown(n.low, unit), "high": shown(n.high, unit),
           "range_text": None}
    if n.low is not None and n.high is not None and n.high > n.low:
        out["range_text"] = f"{num(n.low, unit)} – {num(n.high, unit)}"
    return out


def _percent(before: Num, after: Num) -> float | None:
    return (after.value - before.value) / abs(before.value) * 100 if before.value else None


def _change(before: Num, after: Num, unit: str) -> dict:
    p = _percent(before, after)
    return {"percent": None if p is None else round(p, 4), "difference": shown(after.value - before.value, unit),
            "text": signed(p) if p is not None else f"{num(before.value, unit)} → {num(after.value, unit)}"}


# --- the request -------------------------------------------------------------------------------------

def _check(build: Build, place: str, changes: list[dict]) -> dict[str, dict]:
    figs = build.model.get("figures", {})
    if place not in build.model.get("places", {}):
        raise BadChoice("Unknown place.")
    if not changes or len(changes) > MAX_CHANGES:
        raise BadChoice(f"Change between 1 and {MAX_CHANGES} figures.")
    out = {}
    for c in changes:
        key = c["figure"]
        if key not in figs:
            raise BadChoice("Unknown figure.")
        name = figs[key]["name"]
        if key in out:
            raise BadChoice(f"{name} is changed twice.")
        if (c.get("percent") is None) == (c.get("value") is None):
            raise BadChoice(f"{name}: give either a percent or a value.")
        given = c["percent"] if c.get("percent") is not None else c["value"]
        if not math.isfinite(given):
            raise BadChoice(f"{name}: that is not a number.")
        if c.get("percent") is not None and given < -100:
            raise BadChoice(f"{name} can't fall by more than 100%.")
        out[key] = c
    return out


def _set(fig: dict, change: dict, before: Num) -> Num:
    """The person's value in one year, refused when the figure can't have it."""
    unit = fig["unit"]
    if change.get("percent") is not None:
        n = before.times(1 + change["percent"] / 100)
    else:
        v = change["value"] / 100 if unit == "fraction" else change["value"]
        n = Num(v, v, v) if before.low is not None else Num(v)
    top = 1.0 if unit == "fraction" else 100.0 if unit == "percent" else math.inf
    if n.value > top * (1 + EPS):
        raise BadChoice(f"{fig['name']} can't pass 100%.")
    if n.value < 0 and before.value >= 0:
        raise BadChoice(f"{fig['name']} can't be below zero.")
    if n.high is not None and n.high > top:
        n = n._replace(high=max(top, n.value))
    return n


def _why(web: Web, f: str, solved: Solved, short: dict[str, str]) -> str:
    if f in solved.shared:
        return f"shares the change of {short[solved.shared[f]]} in proportion"
    moved = [i for i in web.into.get(f, ()) if i in solved.after]
    kind = web.kind(f)
    if kind == "pattern":
        return "likely, from a pattern in past data: " + " and ".join(short[i] for i in moved)
    if kind == "ratio":
        r = web.ratios[f]
        return f"exact: worked out from {short[r['numerator']]} and {short[r['denominator']]}"
    if kind in ("product", "weighted"):
        return f"exact: worked out as {formulas.words(web.formulas[f], short)}"
    if len(moved) > 1:
        return f"exact: {len(moved)} of its parts moved"
    return f"exact: {short[moved[0]]} is " + ("one of its parts" if kind == "sum" else "part of it")


def what_if(build: Build, place: str, changes: list[dict], year: str | None = None) -> dict:
    wanted = _check(build, place, changes)
    figs, web = build.model["figures"], Web(build.model)
    reach = web.reached(wanted)
    order = web.order(reach)
    needed = reach | {i for f in reach for i in web.into.get(f, ())}
    at = lines(build, place, needed)

    # Each year's set values.
    pins: dict[str | None, dict[str, Num]] = defaultdict(dict)
    starts: dict[str | None, int] = {}
    begins = []
    for key, c in wanted.items():
        line = at.get(key)
        if line is None:
            raise BadChoice(f"{figs[key]['name']} has no value at {place}.")
        begin = c.get("from_year") or line.latest
        if begin not in line.open:
            allowed = ", ".join(str(p) for p in line.open if p)
            raise BadChoice(f"{figs[key]['name']}: the change can start in {allowed or 'the only year there is'}.")
        begins.append((line.starts[begin] or 0, begin))
        for p in line.open[line.open.index(begin):]:
            pins[p][key] = _set(figs[key], c, line.values[p])
            starts[p] = line.starts[p] or 0
    periods = sorted(pins, key=lambda p: starts[p])
    year = year or max(begins)[1]
    if year not in pins:
        raise BadChoice("No change applies in this year.")

    base = {p: {k: line.values[p] for k, line in at.items() if p in line.values} for p in periods}
    solved = {p: solve(web, base[p], pins[p], order=order) for p in periods}
    ran = [f for f in order if any(f in solved[p].after for p in periods)]
    moved = [f for f in ran if f not in wanted and any(
        f in s.after and abs(s.after[f].value - base[p][f].value) > EPS * max(abs(base[p][f].value), 1e-12)
        for p, s in solved.items())]
    listed = [*wanted, *moved]
    short = short_names(build, {*listed, *needed})

    figures = []
    for f in listed:
        unit = figs[f]["unit"]
        how = "changed" if f in wanted else "shared" if any(f in s.shared for s in solved.values()) else "moved"
        rows = [{"period": p, "estimated": p in at[f].estimated, "before": _entry(base[p][f], unit),
                 "after": _entry(solved[p].after[f], unit), "change": _change(base[p][f], solved[p].after[f], unit)}
                for p in periods if f in solved[p].after]
        figures.append({"key": f, "name": figs[f]["name"], "short": short[f], "unit": unit, "shown_as": mark(unit) or None,
                        "how": how, "years": rows})

    now, before = solved[year], base[year]
    ripple = []
    for f in [*(w for w in wanted if w in now.after), *(m for m in moved if m in now.after)]:
        change = _change(before[f], now.after[f], figs[f]["unit"])
        kind = "your change" if f in wanted else "shared" if f in now.shared else web.kind(f)
        why = "your change" if f in wanted else _why(web, f, now, short)
        ripple.append({"figure": f, "kind": kind, "change": change, "text": f"{short[f]} {change['text']} ({why})"})

    notes = []
    for t in wanted:
        if t in now.shared.values():
            notes.append(f"{short[t]} is made of other figures here, so its change is shared over them in proportion.")
    notes += _pattern_notes(build, web, at, base, solved, short)
    every = lambda kind: dict.fromkeys(t for s in solved.values() for t in getattr(s, kind))  # noqa: E731
    for t in every("clash"):
        notes.append(f"The changes don't fit together: the parts of {short[t]} no longer add up to it.")
    for t in every("below"):
        notes.append(f"The changes don't fit together: {short[t]} would be smaller than the figures it includes "
                     f"({', '.join(short[p] for p in web.contains[t][:3])}).")
    for t in every("capped"):
        top = any(s.after[t].value > 0 for s in solved.values() if t in s.capped)
        if web.kind(t) == "pattern":
            notes.append(f"The pattern would take {short[t]} {'past 100%' if top else 'below zero'}, so it is held there; "
                         "the change is too big for the pattern to say much.")
            continue
        notes.append(f"{short[t]} would pass 100% with these changes, so it is held at 100%: they can't all be true "
                     "together." if top else f"{short[t]} would fall below zero with these changes, so it is held at "
                                             "zero: they can't all be true together.")
    if not moved:
        notes.append("Nothing else in this data's files is worked out from what you changed.")
    sizes = {f: abs(_percent(before[f], now.after[f]) or 0) for f in moved if f in now.after and f not in now.shared} or \
            {f: abs(_percent(before[f], now.after[f]) or 0) for f in moved if f in now.after}
    top = max(sizes, key=lambda f: sizes[f], default=None)
    panels = [p for f in [*wanted, *([top] if top else [])][:MAX_PANELS]
              if (p := _panel(build, place, f, short[f], at[f], {p: s.after[f] for p, s in solved.items() if f in s.after}))]
    return {"place": place, "year": year, "years": periods, "figures": figures, "ripple": ripple, "panels": panels,
            "notes": notes, "meta": {"build_id": build.id, "built_at": build.finished_at, "build_status": build.status}}


def _pattern_notes(build: Build, web: Web, at: dict, base: dict, solved: dict, short: dict[str, str]) -> list[str]:
    """Every pattern used, in its fixed wording, and a warning past what the files have ever shown."""
    used, far, silent = {}, {}, {}
    for p, s in solved.items():
        silent.update(dict.fromkeys(s.silent))
        for y, ps in web.patterns.items():
            for a in ps:
                x = a["figure"]
                if y not in s.after or x not in s.learned.get(y, ()) or s.after[x].value == base[p][x].value:
                    continue
                used[x, y] = None
                x0, x1 = base[p][x].value, s.after[x].value
                size = abs(math.log(x1 / x0)) if a["scale"] == "log" and x0 > 0 and x1 > 0 else abs(x1 - x0)
                if size > a["widest"] * 1.001:
                    far[x] = None
    arrows = {(a["from"], a["to"]): a for a in build.model.get("arrows", []) if a["kind"] == "pattern"}
    out = [pattern_words(web.figures, arrows[k], short[k[0]], short[k[1]]) for k in used if k in arrows]
    out += [f"This is a bigger change in {short[x]} than any place in the files has seen, so the pattern may not hold."
            for x in far]
    return out + [f"What would happen to {short[y]} can't be said: its pattern doesn't reach down to zero." for y in silent]


def _panel(build: Build, place: str, f: str, name: str, line: Line, after: dict) -> dict | None:
    if line.latest is None or len(line.periods) < 2:
        return None
    fig = build.model["figures"][f]
    unit = fig["unit"]
    years = dashboard.with_gaps(line.periods, [line.starts[p] for p in line.periods], fig.get("period_kind"))

    def series(label: str, values: dict) -> dict:
        data = []
        for p in years:
            n = values.get(p)
            data.append(point(p, None if n is None else round(shown(n.value, unit), 6),
                              tip=None if n is None else f"{label} ({p}): {num(n.value, unit)}"))
        return {"name": label, "data": data}

    actual = {p: v for p, v in line.values.items() if p not in line.estimated}
    before = {p: v for p, v in line.values.items() if p in line.estimated or p == line.latest}
    chart = option("line", [series("Actual", actual), series("Before", before), series("After", after)], tips=True,
                   value_axis="y", unit=mark(unit), colors=[ACCENT, NEUTRAL, PALETTE[1]],
                   stroke={"width": [2.5, 2, 2.5], "curve": "straight", "dashArray": [0, 6, 0]}, markers={"size": 3},
                   legend={"show": True, "position": "top"}, tooltip={"enabled": True, "shared": True, "intersect": False})
    return dashboard._panel(f"whatif.{f}", "trend", f"{name} in {place}: before and after",
                            "the years so far, the estimates before the change, and after it", figures=[f], option_=chart,
                            size="half", height=340)
