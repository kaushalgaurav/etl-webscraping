"""Pattern arrows (spec §5.8): figures with no arithmetic between them that have moved together, in a
direction their meaning allows. A pattern is never proof, and is always worded so (`sentence`).

Which pairs are looked at (`pairs`): x on an earlier step of the results chain than y, so never two
figures on the same step and never backwards; y not worked out from other figures by an exact arrow
(it moves through its inputs); neither one derived from the other; the same kind of year.

Tests on the data (`Panel.passes`), with each place's own level and each year's all-place level taken out:
- knowing x cuts the miss on left-out years by ≥ 5%;
- the strength has the same sign, and at least half the size, in both halves of the years;
- it keeps its sign when places are drawn again 200 times, and when each place's own drift over the
  years is taken out too (two figures that each drift on their own look alike otherwise).
The assistant must then say, from the names alone, that there is a known way x can affect y. Last, the
passing x's of one y are fitted together (at most 3), so x1 → x2 → y is not counted twice.
"""
from __future__ import annotations

import math
import time
from collections import defaultdict
from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from app.modules.sectors.arrows import Links
from app.modules.sectors.assistant import STEPS
from app.modules.web_warehouse.years import is_part_year

MIN_PLACES = 8
MIN_YEARS = 6
MIN_GAIN = 0.05
MAX_TOGETHER = 3
DRAWS = 200
BAND = (0.05, 0.95)           # the strength's range, as stored and shown: with few places, drawing them again
                              # understates the doubt; these bounds hold the true strength about 8 times in 10
STEADY = (0.1, 0.9)           # the draws that must keep the sign once each place's own drift is out
SURE = (0.01, 0.99)           # the draws that must keep the sign (see `Panel.passes`)
SCREEN = 0.1                  # pairs whose movements barely agree are not tested further
OWN_SCALE = ("fraction", "percent", "rate", "index")    # units that don't follow a place's size
MAX_TESTED = 20_000
MAX_ASKED_PER_FIGURE = 8
BUDGET_SECONDS = 120
CAUTION = "This is a pattern in past data, not proof that"


# --- fitting ---------------------------------------------------------------------------------------

def _levels(v: np.ndarray, m: np.ndarray, rounds: int = 25) -> tuple[np.ndarray, np.ndarray]:
    """(what is left, each place's level) after taking out place and year levels. `v`, `m`:
    (…, places, years); gaps (m False) are ignored."""
    w = m.astype(float)
    left = np.where(m, v, 0.0)
    level = np.zeros((*v.shape[:-1], 1))
    by_place, by_year = np.maximum(w.sum(-1, keepdims=True), 1), np.maximum(w.sum(-2, keepdims=True), 1)
    full = bool(m.all())
    for _ in range(2 if full else rounds):
        p = left.sum(-1, keepdims=True) / by_place
        left = (left - p) * w
        level += p
        y = left.sum(-2, keepdims=True) / by_year
        left = (left - y) * w
        if np.abs(y).max(initial=0) < 1e-12:
            break
    return left, level


def _no_drift(left: np.ndarray, m: np.ndarray) -> np.ndarray:
    """Also without each place's own straight line over the years."""
    w = m.astype(float)
    t = np.broadcast_to(np.arange(m.shape[-1], dtype=float), m.shape)
    t = (t - (t * w).sum(-1, keepdims=True) / np.maximum(w.sum(-1, keepdims=True), 1)) * w
    out = left
    for _ in range(10):
        slope = (out * t).sum(-1, keepdims=True) / np.maximum((t * t).sum(-1, keepdims=True), 1e-12)
        out, _lv = _levels(out - slope * t, m, 5)
    return out


def _strengths(left: np.ndarray) -> np.ndarray | None:
    """Least squares of the first series on the others. `left`: (1 + k, places, years)."""
    y, x = left[0].ravel(), left[1:].reshape(len(left) - 1, -1)
    a = x @ x.T
    if np.linalg.cond(a) > 1e8:
        return None
    return np.linalg.solve(a, x @ y)


@dataclass
class Fit:
    strength: np.ndarray
    low: np.ndarray
    high: np.ndarray
    gain: np.ndarray                     # how much each x cuts the miss on left-out years
    halves: np.ndarray                   # (2, k)
    ok: np.ndarray                       # which x's pass every test


class Panel:
    """One y and its x's over the places and years they share."""

    def __init__(self, series: np.ndarray):
        m = np.isfinite(series).all(0)
        for _ in range(3):                                 # both rules at once
            m &= m.sum(-1, keepdims=True) >= MIN_YEARS
            m &= m.sum(-2, keepdims=True) >= 3
        places, years = m.any(-1), m.any(-2)
        self.m = m[np.ix_(places, years)]
        self.v = np.where(self.m, series[:, places][:, :, years], 0.0)
        self.places, self.years, self.rows = int(places.sum()), int(years.sum()), int(m.sum())
        self.enough = self.places >= MIN_PLACES and self.years >= MIN_YEARS

    def _draws(self, left: np.ndarray) -> np.ndarray:
        """Strengths with the places drawn again: (draws, k)."""
        x, y = left[1:], left[0]
        xx = np.einsum("apt,bpt->pab", x, x)
        xy = np.einsum("apt,pt->pa", x, y)
        n = self.places
        w = np.random.default_rng(7).multinomial(n, np.full(n, 1 / n), DRAWS).astype(float)
        a, b = np.tensordot(w, xx, 1), np.tensordot(w, xy, 1)
        a = a + np.eye(len(x)) * 1e-12 * np.maximum(np.trace(a, axis1=1, axis2=2)[:, None, None], 1e-300)
        return np.linalg.solve(a, b[..., None])[..., 0]

    def _gains(self) -> np.ndarray:
        """Each x's cut of the miss when a year is left out: its values are guessed from the other
        years' place levels and strengths, around that year's all-place level."""
        k, t = len(self.v) - 1, self.years
        masks = np.repeat(self.m[None], t, 0)
        masks[np.arange(t), :, np.arange(t)] = False
        left, level = _levels(np.repeat(self.v[:, None], t, 1), masks[None])
        seen = self.m.T & masks.any(-1)                                     # (years, places)
        now = np.swapaxes(self.v, 1, 2)                                     # (1 + k, years, places)
        n = np.maximum(seen.sum(-1, keepdims=True), 1)
        around = lambda a: a - (a * seen).sum(-1, keepdims=True) / n  # noqa: E731
        off = around(now) - around(level[..., 0])

        def miss(use: list[int]) -> float:
            guess = np.zeros_like(off[0])
            if use:
                x = left[[i + 1 for i in use]]
                a = np.einsum("atpy,btpy->tab", x, x)
                b = np.einsum("atpy,tpy->ta", x, left[0])
                a = a + np.eye(len(use)) * 1e-9 * np.trace(a, axis1=1, axis2=2)[:, None, None]
                s = np.linalg.solve(a, b[..., None])[..., 0]
                guess = np.einsum("ta,atp->tp", s, off[[i + 1 for i in use]])
            return float(np.abs(off[0] - guess)[seen].mean())

        whole = miss(list(range(k)))
        without = [miss([i for i in range(k) if i != j]) for j in range(k)]
        return np.array([1 - whole / w if w > 0 else 0.0 for w in without])

    def fit(self) -> Fit | None:
        if not self.enough:
            return None
        left, _ = _levels(self.v, self.m[None])
        size = np.abs(self.v).max(axis=(1, 2))
        if (np.sqrt((left ** 2).mean(axis=(1, 2))) <= 1e-7 * np.maximum(size, 1e-12)).any():
            return None                                    # nothing moves on its own
        s = _strengths(left)
        if s is None:
            return None
        k, half = len(s), self.years // 2
        halves = []
        for part in (slice(0, half), slice(half, None)):
            m = self.m[:, part]
            h, _ = _levels(self.v[:, :, part], m[None])
            b = _strengths(h)
            halves.append(np.zeros(k) if b is None else b)
        halves = np.array(halves)
        draws = self._draws(left)
        low, high = np.quantile(draws, BAND, axis=0)
        sure = np.quantile(draws, SURE, axis=0)
        steady_left = _no_drift(left, np.broadcast_to(self.m, self.v.shape))
        steady = np.quantile(self._draws(steady_left), STEADY, axis=0)
        sign = np.sign(s)
        ok = ((sign * halves >= 0.5 * np.abs(s)).all(0) & (sign * sure > 0).all(0) & (sign * steady > 0).all(0))
        gain = self._gains() if ok.any() else np.zeros(k)
        return Fit(s, low, high, gain, halves, ok & (gain >= MIN_GAIN))


# --- which pairs ----------------------------------------------------------------------------------

@dataclass
class Found:
    x: str
    y: str
    fit: Fit


@dataclass
class Data:
    """The sector's yearly numbers as one grid: figures × places × years."""
    keys: list[str]
    grid: np.ndarray
    logs: np.ndarray                      # the same on the log scale (NaN where it can't be used)
    sized: np.ndarray                     # figures that follow a place's size: never fitted on the raw scale

    @property
    def at(self) -> dict[str, int]:
        return {k: i for i, k in enumerate(self.keys)}


def grids(figures: dict[str, dict], places: dict[str, dict], values: pd.DataFrame) -> list[Data]:
    """Districts and states are looked at apart (a state holds its districts), India not at all.
    Unusual and part years are left out; calendar and financial years never meet."""
    v = values[values["period"].notna() & ~values["unusual"].astype(bool)]
    v = v[~v["period"].map({p: is_part_year(p) for p in v["period"].unique()}).astype(bool)]
    level = v["place"].map({n: p["level"] for n, p in places.items()})
    out = []
    for wanted in (["district"], ["state", "other"]):
        for kind in ("calendar", "financial"):
            keys = [k for k, f in figures.items() if f.get("period_kind") == kind and f.get("step")]
            mine = v[level.isin(wanted) & v["figure_key"].isin(keys)]
            if mine["place"].nunique() < MIN_PLACES or mine["figure_key"].nunique() < 2:
                continue
            fi, fk = pd.factorize(mine["figure_key"])
            pi, pk = pd.factorize(mine["place"])
            yi, yk = pd.factorize(mine["start_year"], sort=True)
            grid = np.full((len(fk), len(pk), len(yk)), np.nan)
            grid[fi, pi, yi] = mine["value"].to_numpy(dtype=float)
            units = [figures[k].get("unit") for k in fk]
            some = np.nan_to_num(grid, nan=1.0)
            # Counts and amounts follow a place's size, so on the raw scale the biggest places would
            # decide: with a zero somewhere, only the places that have one are left out of the log scale.
            sized = np.array([u in ("count", "money") or (u not in OWN_SCALE and (some[i] >= 0).all())
                              for i, u in enumerate(units)])
            usable = (some > 0).all(axis=2, keepdims=True)
            usable = np.where(sized[:, None, None], usable, usable.all(axis=1, keepdims=True))
            with np.errstate(divide="ignore", invalid="ignore"):
                logs = np.where(usable, np.log(grid), np.nan)
            out.append(Data(list(fk), grid, logs, sized))
    return out


def _scaled(data: Data, keys: list[str]) -> tuple[np.ndarray | None, str]:
    """The series on the log scale where they can be, else as they are (None: neither is fair)."""
    at = data.at
    idx = [at[k] for k in keys]
    logs = data.logs[idx]
    if np.isfinite(logs).any(axis=(1, 2)).all():
        return logs, "log"
    return (None if data.sized[idx].any() else data.grid[idx]), "raw"


def _screened(figures: dict, data: Data, links: Links) -> list[tuple[str, str]]:
    """Allowed pairs whose movements agree at all, the closest first."""
    onward: dict[str, set[str]] = defaultdict(set)
    for a in links.arrows:
        onward[a["from"]].add(a["to"])
    worked_out = {*links.totals, *links.ratios, *links.contains, *links.formulas}
    series = np.where(np.isfinite(data.logs).any(axis=(1, 2), keepdims=True), data.logs, data.grid)
    mask = np.isfinite(series)
    left = np.stack([_levels(np.nan_to_num(s), m)[0] for s, m in zip(series, mask)]).reshape(len(series), -1).astype(np.float32)
    norm = np.sqrt((left ** 2).sum(1))
    unit = left / np.maximum(norm, 1e-30)[:, None]
    close = np.abs(unit @ unit.T)
    step = np.array([STEPS.index(figures[k]["step"]) for k in data.keys])
    allowed = (step[:, None] < step[None, :]) & (close >= SCREEN)
    allowed[:, [k in worked_out for k in data.keys]] = False
    xi, yi = np.nonzero(allowed)
    out = []
    memo: dict[str, set[str]] = {}

    def beyond(k: str) -> set[str]:
        if k not in memo:
            seen, todo = set(), [k]
            while todo:
                for n in onward.get(todo.pop(), ()):
                    if n not in seen:
                        seen.add(n)
                        todo.append(n)
            memo[k] = seen
        return memo[k]

    for i in np.argsort(-close[xi, yi]):
        x, y = data.keys[xi[i]], data.keys[yi[i]]
        if x not in beyond(y) and y not in beyond(x):
            out.append((x, y))
    return out


def _allowed(figures: dict, x: str, y: str, strength: float) -> bool:
    """Not when the data runs against what the two figures mean: a better x with a worse y (more
    nurses, more deaths) is something else at work, such as better reporting."""
    way = {"higher": 1, "lower": -1}
    a, b = (way.get(figures[k].get("direction") or "", 0) for k in (x, y))
    return a * b * strength >= 0


def candidates(figures: dict, data: Data, links: Links, until: float | None = None) -> tuple[list[Found], bool]:
    """Pairs that pass the tests on the data alone, and whether every pair could be looked at."""
    pairs = _screened(figures, data, links)
    out = []
    for n, (x, y) in enumerate(pairs):
        if n >= MAX_TESTED or (until is not None and time.monotonic() > until):
            return out, False
        series, _scale = _scaled(data, [y, x])
        fit = None if series is None else Panel(series).fit()
        if fit is not None and fit.ok[0] and _allowed(figures, x, y, fit.strength[0]):
            out.append(Found(x, y, fit))
    return out, True


def together(figures: dict, data: Data, y: str, xs: list[str]) -> tuple[list[str], Fit | None, Panel | None, str]:
    """The x's of one y that still pass when fitted together (≤ 3), the most telling first."""
    def test(keys: list[str]):
        series, scale = _scaled(data, [y, *keys])
        if series is None:
            return None, None, scale
        panel = Panel(series)
        fit = panel.fit()
        if fit is not None:
            fit.ok = fit.ok & [_allowed(figures, x, y, s) for x, s in zip(keys, fit.strength)]
        return panel, fit, scale

    kept: list[str] = []
    best = (None, None, "")
    for x in xs:
        if len(kept) == MAX_TOGETHER:
            break
        trial = [*kept, x]
        panel, fit, scale = test(trial)
        if fit is None or not fit.ok[-1]:
            continue
        while fit is not None and not fit.ok.all():        # x explains one that was kept before
            trial = [k for k, ok in zip(trial, fit.ok) if ok]
            if not trial:
                break
            panel, fit, scale = test(trial)
        if fit is not None and trial and len(trial) >= len(kept):
            kept, best = trial, (fit, panel, scale)
    return (kept, *best)


def _widest(data: Data, x: str, scale: str) -> float:
    """The biggest difference between two years any place has seen: the pattern says nothing beyond."""
    g = (data.logs if scale == "log" else data.grid)[data.at[x]]
    g = g[np.isfinite(g).sum(1) >= 2]
    return float((np.nanmax(g, 1) - np.nanmin(g, 1)).max()) if len(g) else 0.0


def _round_down(v: float) -> float:
    """To one leading digit: 0.034 → 0.03."""
    if not v > 0:
        return 0.0
    unit = 10.0 ** math.floor(math.log10(v) + 1e-9)
    return math.floor(v / unit + 1e-9) * unit


def _step(data: Data, x: str, scale: str, widest: float) -> float:
    """A round move of x for the sentence, never bigger than any the files have shown: a percent
    on the log scale (10 at most), else an ordinary move among the places that moved."""
    if scale == "log":
        return min(10.0, _round_down(math.expm1(widest) * 100))
    g = data.grid[data.at[x]]
    g = g[np.isfinite(g).sum(1) >= 2]
    moves = np.nanmax(g, 1) - np.nanmin(g, 1)
    return _round_down(float(np.median(moves[moves > 0])))


def no_circles(learned: list[dict], exact: list[dict]) -> list[dict]:
    """The patterns that can stand beside the exact arrows without any figure leading back to itself,
    the most telling first (an exact arrow may point to a figure on an earlier step)."""
    onward: dict[str, set[str]] = defaultdict(set)
    for a in exact:
        onward[a["from"]].add(a["to"])
    out = []
    for a in sorted(learned, key=lambda a: -a["tests"]["miss_cut"]):
        seen, todo = {a["to"]}, [a["to"]]
        while todo:
            for n in onward.get(todo.pop(), ()):
                if n not in seen:
                    seen.add(n)
                    todo.append(n)
        if a["from"] not in seen:
            onward[a["from"]].add(a["to"])
            out.append(a)
    return out


def find(figures: dict, places: dict, values: pd.DataFrame, links: Links, ask) -> tuple[list[dict], bool]:
    """Every pattern arrow, and whether all pairs could be looked at in time. `ask(pairs)` returns the
    (x, y) pairs the assistant says have a known way to affect each other."""
    until, whole = time.monotonic() + BUDGET_SECONDS, True
    passed: list[tuple[Data, dict[str, list[Found]]]] = []
    for data in grids(figures, places, values):
        found, done = candidates(figures, data, links, until)
        whole = whole and done
        by: dict[str, list[Found]] = defaultdict(list)
        for f in sorted(found, key=lambda f: -f.fit.gain[0]):
            if len(by[f.y]) < MAX_ASKED_PER_FIGURE:
                by[f.y].append(f)
        passed.append((data, by))
    known = ask(list(dict.fromkeys((f.x, f.y) for _d, by in passed for fs in by.values() for f in fs)))
    out, done_for = [], set()
    for data, by in passed:                                 # districts first: many more places
        for y, fs in by.items():
            xs = [f.x for f in fs if (f.x, f.y) in known]
            if y in done_for or not xs:
                continue
            kept, fit, panel, scale = together(figures, data, y, xs)
            for i, x in enumerate(kept):
                widest = _widest(data, x, scale)
                out.append({"from": x, "to": y, "kind": "pattern", "scale": scale, "strength": float(fit.strength[i]),
                            "low": float(fit.low[i]), "high": float(fit.high[i]), "widest": widest,
                            "step": _step(data, x, scale, widest),
                            "places": panel.places, "years": panel.years, "rows": panel.rows,
                            "tests": {"miss_cut": round(float(fit.gain[i]), 4),
                                      "halves": [round(float(h), 4) for h in fit.halves[:, i]]}})
                done_for.add(y)
    return no_circles(out, links.arrows), whole


# --- words -----------------------------------------------------------------------------------------

def _size(v: float) -> str:
    v = abs(v)
    text = f"{v:.1f}" if v < 9.95 else f"{v:.0f}"
    text = f"{v:.1g}" if v and float(text) == 0 else text
    return text[:-2] if text.endswith(".0") else text


def sentence(arrow: dict, x: str, y: str, amount=None) -> str:
    """The one fixed wording of a pattern. `amount(which, value)` writes a raw-scale amount of x or y."""
    if arrow["scale"] == "log":
        step = arrow["step"] or 10
        effect = lambda b: ((1 + step / 100) ** b - 1) * 100  # noqa: E731
        main, ends = effect(arrow["strength"]), sorted(abs(effect(b)) for b in (arrow["low"], arrow["high"]))
        move, by, between = f"{_size(step)}%", f"{_size(main)}%", f"{_size(ends[0])}% and {_size(ends[1])}%"
    else:
        amount = amount or (lambda _which, v: _size(v))
        d = arrow["step"]
        main, ends = arrow["strength"] * d, sorted(abs(b * d) for b in (arrow["low"], arrow["high"]))
        move, by = amount("x", d), amount("y", abs(main))
        between = f"{amount('y', ends[0])} and {amount('y', ends[1])}"
    return (f"Where {x} was {move} higher than usual, {y} was usually about {by} {'higher' if main > 0 else 'lower'} "
            f"(between {between}). {CAUTION} {x} causes it.")
