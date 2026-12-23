"""Exact arrows between figures (spec §5.7), found and checked in the data.

A sum is a total that equals the sum of its parts, within one value column across the values of
one category (the other categories held fixed). Up to 20 values: the subsets of the other values
that add up to a value on one row are found (meet in the middle) and each is checked on every
row. More than 20: only "one value is the sum of all the others" (a Total row). An arrow is kept
when it holds on ≥ 99% of at least 10 rows, within max(0.5% of the total, the data's rounding).
Among exact decompositions the one with the smallest miss wins, then the one with fewest parts
(A = B + C rather than A = C + D + E when B = D + E).

The parts of a total can also stand in columns of their own (Primary, Middle, High, All schools):
the figures of one table are searched the same way (`_columns`). Products and weighted mixes are found
by `formulas.py`.

"Contains" is a part of a bigger total whose remainder isn't in the file: the data must have part ≤
total on every row (`contains_candidates`) and the assistant must say, from the names, that the
bigger one includes the smaller. "Ratio" is a rate worked out from two counts (`find_ratios`).
`link` puts them together: a figure is worked out in one way only (sum, else ratio, else
contains), nothing is counted twice, and the arrows never run in a circle.
"""
from __future__ import annotations

import re
from bisect import bisect_left, bisect_right
from collections import defaultdict
from dataclasses import dataclass, field
from itertools import combinations

import numpy as np
import pandas as pd

from app.modules.sectors import formulas
from app.modules.sectors.reading import tokens

MAX_SEARCH = 20
COLUMN = "Column"                     # the "dimension" of a total whose parts are columns
MAX_COLUMN_GROUPS = 200
MIN_ROWS = 10
HOLD = 0.99
REL_TOL = 0.005
MAX_CANDIDATES = 400
MAX_PAIRS = 600                       # contains questions per sector
FACTORS = (1, 100, 1_000, 100_000)
MAX_MISS = 0.1                        # a rate's typical miss, against how much the rate itself varies
MAX_INPUTS = 60                       # counts tried on each side of a rate
RATE_WORDS = {"rate", "ratio", "average", "mean", "per", "yield", "density", "share", "percent", "percentage", "pct"}
EMPTY_WORDS = {"number", "total", "the", "and", "for", "all", "per", "rate", "ratio", "percent", "percentage", "with",
               "from", "average", "mean"}
# Groups of people or areas: each has its own base, so a group's rate is never a part of everyone's.
GROUP_WORDS = {"rural", "urban", "tribal", "male", "males", "female", "females", "men", "women", "boys", "girls",
               "children", "adults", "sc", "st", "obc", "general", "poorest", "richest", "age", "aged", "years",
               "hindu", "muslim", "public", "private", "government"}
_AGES = re.compile(r"\d+\s*(?:-|–|to|\+)\s*\d*", re.IGNORECASE)


@dataclass
class Sums:
    totals: dict[str, list[str]] = field(default_factory=dict)      # total key -> part keys
    arrows: list[dict] = field(default_factory=list)


@dataclass(frozen=True)
class Pair:
    """`smaller` ≤ `bigger` on every row; whether it is a part of it is the assistant's to say."""
    bigger: str
    smaller: str
    names: tuple[str, str]            # the two category values
    measure: str
    unit: str
    dimension: str
    rows: int

    @property
    def question(self) -> tuple[str, str, str, str]:
        return (*self.names, self.measure, self.unit)


@dataclass
class Links:
    totals: dict[str, list[str]] = field(default_factory=dict)
    contains: dict[str, list[str]] = field(default_factory=dict)
    ratios: dict[str, dict] = field(default_factory=dict)       # rate -> {numerator, denominator, k}
    formulas: dict[str, dict] = field(default_factory=dict)     # figure -> product or weighted mix (formulas.py)
    arrows: list[dict] = field(default_factory=list)


def _step(values: np.ndarray) -> float:
    """The data's rounding step: 0.1 for values written to one decimal; 0 for full precision."""
    sample = values[np.isfinite(values)][:2000]
    for d in range(0, 10):
        scaled = sample * 10 ** d
        if np.all(np.abs(scaled - np.round(scaled)) < 1e-6 * np.maximum(1, np.abs(scaled))):
            return 10.0 ** -d
    return 0.0


def _subsets(values: list[float], target: float, tol: float) -> list[tuple[int, ...]]:
    """Index sets (≥ 2 values) whose sum is within tol of target: meet in the middle."""
    n = len(values)
    half = n // 2
    left, right = values[:half], values[half:]

    def sums(part, offset):
        out = []
        for size in range(len(part) + 1):
            for combo in combinations(range(len(part)), size):
                out.append((sum(part[i] for i in combo), tuple(i + offset for i in combo)))
        return out

    ls = sums(left, 0)
    rs = sorted(sums(right, half))
    keys = [s for s, _ in rs]
    found = []
    for s, combo in ls:
        lo, hi = bisect_left(keys, target - s - tol), bisect_right(keys, target - s + tol)
        for k in range(lo, hi):
            idx = combo + rs[k][1]
            if len(idx) >= 2:
                found.append(tuple(sorted(idx)))
                if len(found) >= MAX_CANDIDATES:
                    return found
    return found


def _groups(figures: dict[str, dict], least: int = 3) -> dict[tuple, dict[str, str]]:
    """{(measure, unit, dimension, other categories): {category value: figure key}}."""
    out: dict[tuple, dict[str, str]] = defaultdict(dict)
    for key, f in figures.items():
        cats = f.get("categories") or {}
        for dim, value in cats.items():
            others = tuple(sorted((d, v) for d, v in cats.items() if d != dim))
            out[(f["measure"], f["unit"], dim, others)][value] = key
    return {k: v for k, v in out.items() if len(v) >= least}


def _table(values: pd.DataFrame) -> pd.DataFrame:
    """One row per place and period, one column per figure."""
    actual = values if "kind" not in values else values[values["kind"] == "actual"]
    return actual.assign(_period=actual["period"].fillna("")).pivot_table(
        index=["place", "_period"], columns="figure_key", values="value", aggfunc="first")


def _columns(figures: dict[str, dict]) -> dict[tuple, dict[str, str]]:
    """The value columns of one table, the categories held fixed and amounts apart from rates, in the
    shape of `_groups`: {(table, kind of unit, COLUMN, categories): {column: figure key}}."""
    out: dict[tuple, dict[str, str]] = defaultdict(dict)
    for key, f in figures.items():
        kind = "amount" if f["unit"] in ("count", "money", "number") else f["unit"]
        out[f.get("table"), kind, COLUMN, tuple(sorted((f.get("categories") or {}).items()))][f["measure"]] = key
    groups = {g: members for g, members in out.items() if len(members) >= 3}
    return dict(sorted(groups.items(), key=lambda g: len(g[0][3]))[:MAX_COLUMN_GROUPS])


def find_sums(figures: dict[str, dict], values: pd.DataFrame) -> Sums:
    found = Sums()
    table = _table(values)
    chosen: dict[str, tuple] = {}
    for (_measure, _unit, dim, _others), members in [*_groups(figures).items(), *_columns(figures).items()]:
        keys = [k for k in members.values() if k in table.columns]
        if len(keys) < 3:
            continue
        grid = table[keys].dropna(how="all")
        step = _step(grid.to_numpy(dtype=float).ravel())
        for total in keys:
            rest = [k for k in keys if k != total]
            for parts, rows, holding, miss in _candidates(grid, total, rest, step):
                current = chosen.get(total)
                rank = (round(miss, 9), len(parts))
                if current is None or rank < current[0]:
                    chosen[total] = (rank, parts, rows, holding, dim)
    for total, (_rank, parts, rows, holding, dim) in sorted(chosen.items()):
        found.totals[total] = list(parts)
        for p in parts:
            found.arrows.append({"from": p, "to": total, "kind": "sum", "dimension": dim,
                                 "rows_tested": rows, "rows_holding": holding})
    return found


def _candidates(grid: pd.DataFrame, total: str, rest: list[str], step: float):
    """(parts, rows tested, rows holding, median relative miss) for each decomposition that holds."""
    if len(rest) + 1 > MAX_SEARCH:
        options = [tuple(rest)]
    else:
        complete = grid[[total, *rest]].dropna()
        if complete.empty:
            return
        # The row whose values are most spread out gives the fewest coincidental subsets.
        row = complete.loc[complete[rest].min(axis=1).idxmax()]
        target = float(row[total])
        tol = max(REL_TOL * abs(target), step * (len(rest) + 1) / 2)
        options = [tuple(rest[i] for i in idx) for idx in _subsets([float(row[k]) for k in rest], target, tol)]
    for parts in dict.fromkeys(options):
        sub = grid[[total, *parts]].dropna()
        if len(sub) < MIN_ROWS:
            continue
        t = sub[total].to_numpy(dtype=float)
        s = sub[list(parts)].to_numpy(dtype=float).sum(axis=1)
        tol = np.maximum(REL_TOL * np.abs(t), step * (len(parts) + 1) / 2)
        ok = np.abs(t - s) <= tol
        if ok.mean() >= HOLD:
            with np.errstate(divide="ignore", invalid="ignore"):
                miss = float(np.nanmedian(np.abs(t - s) / np.maximum(np.abs(t), 1e-12)))
            yield parts, int(len(sub)), int(ok.sum()), miss


# --- contains --------------------------------------------------------------------------------------

def _own_base(name: str, unit: str) -> bool:
    """A group of people or areas in a rate, share or average: its base is its own."""
    return unit not in ("count", "money") and bool(tokens(name) & GROUP_WORDS or _AGES.search(name))


def contains_candidates(figures: dict[str, dict], values: pd.DataFrame, sums: Sums) -> list[Pair]:
    """Pairs of one category's values where the smaller is ≤ the bigger on every row (≥ 10 rows).
    A total made of parts is never the bigger one, and a part of such a total is left to it."""
    table = _table(values)
    in_sum = {p: total for total, parts in sums.totals.items() for p in parts}
    out = []
    for (measure, unit, dim, _others), members in _groups(figures, 2).items():
        if unit == "index":
            continue
        named = {k: v for v, k in members.items() if k in table.columns}
        keys = list(named)
        grid = table[keys].to_numpy(dtype=float)
        middle = np.array([np.nanmedian(c) if np.isfinite(c).any() else -np.inf for c in grid.T])
        # Many values: only the three biggest can be a total worth asking about.
        tops = np.argsort(-middle)[:len(keys) if len(keys) <= MAX_SEARCH else 3]
        for i in tops:
            if keys[i] in sums.totals:
                continue
            for j, small in enumerate(keys):
                if i == j or in_sum.get(small) in members.values() or _own_base(named[small], unit):
                    continue
                both = np.isfinite(grid[:, i]) & np.isfinite(grid[:, j])
                big, part = grid[both, i], grid[both, j]
                if len(big) >= MIN_ROWS and (part <= big).all() and (part < big).any():
                    out.append(Pair(keys[i], small, (named[keys[i]], named[small]), measure, unit, dim, int(len(big))))
    return out[:MAX_PAIRS]


def _reaches(edges: dict[str, set[str]], start: str, goal: str, skip: tuple | None = None) -> bool:
    """Whether arrows lead from start to goal (without using the arrow `skip`)."""
    seen, todo = set(), [start]
    while todo:
        at = todo.pop()
        for nxt in edges.get(at, ()):
            if (at, nxt) == skip or nxt in seen:
                continue
            if nxt == goal:
                return True
            seen.add(nxt)
            todo.append(nxt)
    return False


def _walk(edges: dict[str, set[str]], start: str) -> set[str]:
    seen, todo = {start}, [start]
    while todo:
        for nxt in edges.get(todo.pop(), ()):
            if nxt not in seen:
                seen.add(nxt)
                todo.append(nxt)
    return seen


def _one_category(pairs: list[Pair], size) -> list[Pair]:
    """A total's parts from one category only, the one covering most: parts from two categories
    overlap (Primary · All areas and All levels · Rural both hold the rural primary pupils)."""
    by: dict[str, list[Pair]] = defaultdict(list)
    for p in pairs:
        by[p.dimension].append(p)
    return max(by.values(), key=lambda ps: sum(size(p) for p in ps))


def _fitting_parts(table: pd.DataFrame, total: str, pairs: list[Pair]) -> list[Pair]:
    """The parts that fit inside the total together (biggest first): two that overlap (their sum
    passes the total) can't both be separate parts of it."""
    kept, used = [], pd.Series(0.0, index=table.index)
    for p in pairs:
        with_it = used + table[p.smaller].fillna(0)
        if (with_it <= table[total] * (1 + REL_TOL))[table[total].notna()].all():
            kept.append(p)
            used = with_it
    return kept


# --- ratio -----------------------------------------------------------------------------------------

def _stems(name: str) -> set[str]:
    return {t[:5] for t in tokens(name) - EMPTY_WORDS if len(t) >= 3}


def _is_rate(f: dict) -> bool:
    return f["unit"] in ("fraction", "percent", "rate", "index") or bool(tokens(f["name"]) & RATE_WORDS)


def find_ratios(figures: dict[str, dict], values: pd.DataFrame, sums: Sums) -> dict[str, dict]:
    """{rate: {numerator, denominator, k, rows_tested, rows_holding}} where rate = a ÷ b × k on ≥ 99%
    of rows. The numerator shares a word with the rate; the denominator does too, or sits in the
    same table. Only a figure named like a rate is one: rice output = area × yield never makes
    "area" a ratio."""
    table = _table(values)
    stems = {k: _stems(f["name"]) for k, f in figures.items()}
    counts = [k for k, f in figures.items() if k in table.columns and not _is_rate(f)]
    rates = [k for k, f in figures.items() if k in table.columns and _is_rate(f) and k not in sums.totals]
    out = {}
    for r in rates:
        shared = {k: len(stems[k] & stems[r]) for k in counts}
        # The same categories first: a block's rate is made of that block's counts.
        mine = set((figures[r].get("categories") or {}).items())
        alike = {k: len(mine & set((figures[k].get("categories") or {}).items())) for k in counts}
        near = sorted((k for k in counts if shared[k] or alike[k] or figures[k]["table"] == figures[r]["table"]),
                      key=lambda k: (-alike[k], -shared[k]))[:MAX_INPUTS]
        tops = [k for k in near if shared[k] or alike[k]]
        rate = table[r].to_numpy(dtype=float)
        known = np.isfinite(rate)
        if not tops or len(near) < 2 or known.sum() < MIN_ROWS or len(np.unique(rate[known])) < 3:
            continue
        rate = rate[known]
        # Rounding is off by half a step at most.
        tol = np.maximum(REL_TOL * np.abs(rate), _step(rate) * 0.5001)[:, None]
        spread = float(np.std(rate))
        below = table.loc[known, near].to_numpy(dtype=float)
        screen = np.linspace(0, len(rate) - 1, min(20, len(rate))).astype(int)
        best = None
        for a in tops:
            top = table.loc[known, a].to_numpy(dtype=float)
            with np.errstate(divide="ignore", invalid="ignore"):
                few = top[screen, None] / below[screen]
                close = np.zeros(few.shape[1], dtype=bool)
                for k in FACTORS:
                    off = np.abs(few * k - rate[screen, None]) > tol[screen]
                    close |= (off & np.isfinite(few)).sum(axis=0) <= 1
                if not close.any():
                    continue                       # not one of them fits even these rows
                quotient = np.where(close, top[:, None] / below, np.nan)
            ok = np.isfinite(quotient)
            tested = ok.sum(axis=0)
            for k in FACTORS:
                miss = np.abs(np.where(ok, quotient, 0) * k - rate[:, None])
                holds = ((miss <= tol) & ok).sum(axis=0)
                for j in np.flatnonzero((tested >= MIN_ROWS) & (holds >= HOLD * tested)):
                    if near[j] == a:
                        continue
                    rank = float(np.median(miss[ok[:, j], j]))
                    if rank > MAX_MISS * spread:
                        continue                   # a coarse rate fits many counts by its rounding alone
                    if best is None or rank < best[0]:
                        best = (rank, {"numerator": a, "denominator": near[j], "k": k, "rows_tested": int(tested[j]),
                                       "rows_holding": int(holds[j])})
        if best:
            out[r] = best[1]
    return out


# --- together --------------------------------------------------------------------------------------

def find_formulas(figures: dict[str, dict], values: pd.DataFrame, sums: Sums, ratios: dict[str, dict]) -> dict[str, dict]:
    return formulas.find(figures, _table(values), {*sums.totals, *ratios}, ratios)


def link(figures: dict[str, dict], values: pd.DataFrame, sums: Sums, contained: list[Pair],
         ratios: dict[str, dict], worked: dict[str, dict] | None = None) -> Links:
    """Every exact arrow. `contained`: the candidate pairs the assistant said yes to."""
    out = Links(totals=dict(sums.totals), arrows=list(sums.arrows))
    edges: dict[str, set[str]] = defaultdict(set)
    for a in sums.arrows:
        edges[a["from"]].add(a["to"])
    for rate, r in ratios.items():
        ends = {"numerator": r["numerator"], "denominator": r["denominator"]}
        if rate in out.totals or any(_reaches(edges, rate, k) for k in ends.values()):
            continue
        out.ratios[rate] = {**ends, "k": r["k"]}
        for role, k in ends.items():
            edges[k].add(rate)
            out.arrows.append({"from": k, "to": rate, "kind": "ratio", "role": role, "k": r["k"],
                               "rows_tested": r["rows_tested"], "rows_holding": r["rows_holding"]})
    for figure, f in (worked or {}).items():
        if figure in out.totals or figure in out.ratios or any(_reaches(edges, figure, k) for k in f["inputs"]):
            continue
        out.formulas[figure] = {k: f[k] for k in ("kind", "inputs", "weights", "constant", "k")}
        for k in f["inputs"]:
            edges[k].add(figure)
            out.arrows.append({"from": k, "to": figure, "kind": f["kind"], "rows_tested": f["rows_tested"],
                               "rows_holding": f["rows_holding"]})
    pairs = [p for p in contained if p.bigger not in out.totals and p.bigger not in out.ratios
             and p.bigger not in out.formulas]
    if not pairs:
        return out
    kept = []
    for p in pairs:
        if not _reaches(edges, p.bigger, p.smaller):
            edges[p.smaller].add(p.bigger)
            kept.append(p)
    # A in B in C: A reaches C through B, so A → C would count it twice.
    direct = [p for p in kept if not _reaches(edges, p.smaller, p.bigger, skip=(p.smaller, p.bigger))]
    table = _table(values)
    size = lambda p: float(table[p.smaller].median())  # noqa: E731
    by_total: dict[str, list[Pair]] = defaultdict(list)
    for p in direct:
        by_total[p.bigger].append(p)
    down: dict[str, set[str]] = defaultdict(set)        # the links whose amounts are added up
    up: dict[str, set[str]] = defaultdict(set)
    for a in sums.arrows:
        down[a["from"]].add(a["to"])
        up[a["to"]].add(a["from"])
    for total, mine in by_total.items():
        mine = sorted(_one_category(mine, size), key=lambda p: -size(p))
        fitting = []
        for p in _fitting_parts(table, total, mine):
            # No figure may reach another by two routes, or its change would be added twice.
            beyond = _walk(down, total)
            if any(_walk(down, k) & beyond for k in _walk(up, p.smaller)):
                continue
            fitting.append(p)
            down[p.smaller].add(total)
            up[total].add(p.smaller)
        if not fitting:
            continue
        out.contains[total] = [p.smaller for p in fitting]
        out.arrows += [{"from": p.smaller, "to": total, "kind": "contains", "dimension": p.dimension,
                        "rows_tested": p.rows, "rows_holding": p.rows} for p in fitting]
    return out
