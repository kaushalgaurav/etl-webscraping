"""A figure worked out from others of its table by multiplying or by weighting (spec §5.16).

Beside sums and ratios (`arrows.py`): total spending = visits × cost per visit, an index = 0.5 ×
access + 0.3 × quality + 0.2 × equity. The only question is whether the numbers fit, on (nearly)
every row and within the files' own rounding:

- product: y = a × b (× c), or that divided by a round factor (lakh, crore, 100, 1,000…);
- weighted: y = w₁a + w₂b + … (+ a constant) with every weight above zero, learned on half of the
  places and checked on the other half. The weights' signs say which figure is the result: turned
  round, the same equation has a negative weight.
"""
from __future__ import annotations

from collections import defaultdict
from itertools import combinations

import numpy as np
import pandas as pd

HOLD = 0.99
MIN_ROWS = 30
MAX_COLUMNS = 40            # figures of one table looked at together
MAX_FOR_THREE = 15          # a × b × c only in tables this narrow
MAX_WEIGHTED = 8
MAX_GROUPS = 200
FACTORS = (1, 100, 1_000, 10_000, 100_000, 10_000_000)
REL_TOL = 0.005
AMOUNTS = ("count", "money")


def rounding(values: np.ndarray) -> float:
    """Half the step the numbers are written in: 0.05 for one decimal, 0 for full precision."""
    sample = values[np.isfinite(values)][:2000]
    for d in range(0, 10):
        scaled = sample * 10 ** d
        if np.all(np.abs(scaled - np.round(scaled)) < 1e-6 * np.maximum(1, np.abs(scaled))):
            return 0.5 * 10.0 ** -d
    return 0.0


def tables(figures: dict[str, dict], known) -> list[list[str]]:
    """The figures of one table and one set of categories: what a formula can be made of."""
    out: dict[tuple, list[str]] = defaultdict(list)
    for k, f in figures.items():
        if k in known:
            out[f.get("table"), tuple(sorted((f.get("categories") or {}).items()))].append(k)
    return [keys for keys in out.values() if len(keys) >= 3][:MAX_GROUPS]


def find(figures: dict[str, dict], table: pd.DataFrame, taken: set[str], ratios: dict[str, dict]) -> dict[str, dict]:
    """{figure: {kind, inputs, weights, constant, k, rows_tested, rows_holding}}. `taken`: figures
    already worked out as a sum or a ratio."""
    out: dict[str, dict] = {}
    same = {frozenset((r, x["numerator"], x["denominator"])) for r, x in ratios.items()}
    for keys in tables(figures, table.columns):
        keys = keys[:MAX_COLUMNS]
        grid = table[keys].dropna(how="all")
        if len(grid) < MIN_ROWS:
            continue
        v = grid.to_numpy(dtype=float)
        half = np.array([rounding(c) for c in v.T])
        for j, y in enumerate(keys):
            if y in taken:
                continue
            hit = _product(v, half, j, [frozenset(keys.index(k) for k in t) for t in same if t <= set(keys)])
            if hit is None and figures[y]["unit"] not in AMOUNTS:
                hit = _weighted(v, half, j, grid.index.get_level_values(0))
            if hit:
                out[y] = {**hit, "inputs": [keys[i] for i in hit["inputs"]]}
    return out


def _varies(x: np.ndarray) -> bool:
    x = x[np.isfinite(x)]
    return len(np.unique(x)) >= 5


def _product(v: np.ndarray, half: np.ndarray, j: int, same: list[frozenset]) -> dict | None:
    y = v[:, j]
    usable = [i for i in range(v.shape[1]) if i != j and _varies(v[:, i]) and (v[:, i][np.isfinite(v[:, i])] >= 0).all()]
    if not _varies(y) or len(usable) < 2 or (y[np.isfinite(y)] < 0).any():
        return None
    with np.errstate(divide="ignore", invalid="ignore"):
        logs, target = np.log(np.where(v > 0, v, np.nan)), np.log(np.where(y > 0, y, np.nan))
        slack = np.where(v > 0, half / v, np.nan)               # how far rounding can move each value
        own = np.where(y > 0, half[j] / y, np.nan)
    filled = np.flatnonzero(np.isfinite(target))
    few = filled[np.linspace(0, len(filled) - 1, min(24, len(filled))).astype(int)]
    best = None
    sizes = (2, 3) if len(usable) <= MAX_FOR_THREE else (2,)
    for size in sizes:
        for combo in combinations(usable, size):
            if frozenset((j, *combo)) in same:
                continue
            # A few rows first: a × b must leave the same round factor on all of them.
            left = target[few] - logs[np.ix_(few, combo)].sum(axis=1)
            left = left[np.isfinite(left)]
            if len(left) and np.mean(np.abs(left - np.median(left)) <= 0.04) < 0.8:
                continue
            total = logs[:, combo].sum(axis=1)
            off = target - total
            ok = np.isfinite(off)
            if ok.sum() < MIN_ROWS:
                continue
            k = min(FACTORS, key=lambda f: abs(np.median(off[ok]) + np.log(f)))
            miss = np.abs(off[ok] + np.log(k))
            tol = np.minimum(np.maximum(REL_TOL, slack[:, combo].sum(axis=1)[ok] + own[ok]), 0.02)
            holds = miss <= tol
            middle = float(np.median(miss))
            if holds.mean() < HOLD or middle > 0.02 * float(np.std(target[ok])):
                continue
            if best is None or middle < best[0]:
                best = (middle, {"kind": "product", "inputs": list(combo), "k": k, "weights": None, "constant": 0.0,
                                 "rows_tested": int(ok.sum()), "rows_holding": int(holds.sum())})
        if best:
            break
    return best[1] if best else None


def _fit(x: np.ndarray, y: np.ndarray) -> tuple[np.ndarray, float]:
    a = np.column_stack([x, np.ones(len(x))])
    scale = np.maximum(np.abs(a).max(axis=0), 1e-12)
    w = np.linalg.lstsq(a / scale, y, rcond=None)[0] / scale
    return w[:-1], float(w[-1])


def _weighted(v: np.ndarray, half: np.ndarray, j: int, places) -> dict | None:
    y = v[:, j]
    usable = [i for i in range(v.shape[1]) if i != j and _varies(v[:, i])]
    if not _varies(y) or len(usable) < 2:
        return None
    if len(usable) > 2 * MAX_WEIGHTED:                          # the closest ones
        close = lambda i: -abs(pd.Series(v[:, i]).corr(pd.Series(y)))  # noqa: E731
        usable = sorted(usable, key=close)[:2 * MAX_WEIGHTED]
    ok = np.isfinite(v[:, [j, *usable]]).all(axis=1)
    if ok.sum() < max(MIN_ROWS, 5 * len(usable)):
        return None
    y, spread = y[ok], float(np.std(y[ok]))
    group = pd.factorize(np.asarray(places)[ok])[0]
    learn = group % 2 == 0 if group.max() >= 3 else np.arange(len(y)) % 2 == 0

    def misses(use: list[int]) -> tuple[np.ndarray, float]:
        """(which held-out rows fit, the widest miss that rounding can explain)."""
        x = v[ok][:, use]
        w, c = _fit(x[learn], y[learn])
        tol = 1.5 * (half[j] + float(np.abs(w) @ half[use])) + 1e-6 * max(float(np.abs(y).max()), 1e-12)
        return np.abs(y - x @ w - c)[~learn] <= tol, tol

    use = list(usable)
    while len(use) >= 2:                                        # nothing pulls the result down, and each one counts
        x = v[ok][:, use]
        w, _c = _fit(x[learn], y[learn])
        weight = w * x.std(axis=0)
        worst = int(np.argmin(weight))
        if weight[worst] >= 0.02 * spread:
            break
        use.pop(worst)
    if len(use) < 2 or len(use) > MAX_WEIGHTED or ok.sum() < 10 * (len(use) + 1):
        return None
    fits, tol = misses(use)
    if fits.mean() < HOLD or tol > 0.1 * spread:
        return None
    for i in list(use):                                         # the fewest that still explain it
        fewer = [k for k in use if k != i]
        if len(fewer) >= 1 and misses(fewer)[0].mean() >= HOLD:
            if len(fewer) < 2:
                return None                                     # one figure alone: a copy in another unit
            use = fewer
    x = v[ok][:, use]
    w, c = _fit(x, y)
    if (w <= 0).any():
        return None
    tol = 1.5 * (half[j] + float(w @ half[use])) + 1e-6 * max(float(np.abs(y).max()), 1e-12)
    holds = np.abs(y - x @ w - c) <= tol
    return {"kind": "weighted", "inputs": use, "weights": [float(k) for k in w], "k": 1,
            "constant": 0.0 if abs(c) <= tol else c, "rows_tested": int(ok.sum()), "rows_holding": int(holds.sum())}


def words(f: dict, names: dict[str, str]) -> str:
    """"visits × cost per visit ÷ 100,000", "0.5 × access + 0.3 × quality"."""
    if f["kind"] == "product":
        return " × ".join(names[i] for i in f["inputs"]) + ("" if f["k"] == 1 else f" ÷ {f['k']:,}")
    said = " + ".join(f"{w:.3g} × {names[i]}" for w, i in zip(f["weights"], f["inputs"]))
    c = f.get("constant") or 0
    return said + (f" {'+' if c > 0 else '−'} {abs(c):.3g}" if c else "")
