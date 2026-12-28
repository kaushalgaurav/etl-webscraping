"""The right answers, worked out a second time straight from the workbook.

Nothing here imports the sector code: if both sides shared a helper, a mistake in it would pass
unseen. Rules are the ones written in the spec (§5.5–5.10), in plain Python."""
from __future__ import annotations

import math
from collections import defaultdict
from pathlib import Path

import openpyxl

SAMPLE = Path(__file__).with_name("fixtures") / "ihme_data.xlsx"
MEASURE = "Deaths (% of all deaths)"
TOTAL, WHOLE = "Maternal disorders", "Maternal and neonatal disorders"
HEM = "Maternal hemorrhage"
UNUSUAL = (2020, 2021)
NOT_STATES = {"India", "Jammu & Kashmir and Ladakh", "Other Union Territories"}
AHEAD = [2024, 2025, 2026, 2027, 2028]


def workbook() -> dict[tuple[str, str], dict[int, tuple[float, float, float]]]:
    """{(cause, place): {year: (value, low, high)}} from the Data sheet, cell by cell."""
    sheet = openpyxl.load_workbook(SAMPLE, read_only=True, data_only=True)["Data"]
    rows = sheet.iter_rows(values_only=True)
    at = {h: i for i, h in enumerate(next(rows))}
    out: dict = defaultdict(dict)
    for r in rows:
        if r[at["Cause"]] is not None:
            out[r[at["Cause"]], r[at["Location"]]][int(r[at["Year"]])] = (
                r[at[MEASURE]], r[at["Lower bound"]], r[at["Upper bound"]])
    return dict(out)


# --- words ---------------------------------------------------------------------------------------

def three_figures(x: float) -> str:
    """Three significant figures, never in 1e-05 form: 0.390, 4.09, 32.1, 108."""
    if x == 0:
        return "0"
    places = max(0, 2 - int(math.floor(math.log10(abs(x)))))
    return format(x, f".{places}f")


def pct(share: float) -> str:
    return three_figures(share * 100) + "%"


def moved(before: float, now: float) -> str:
    if pct(before) == pct(now):
        return f"unchanged from {pct(before)}"
    return f"{'up' if now > before else 'down'} {three_figures(abs(now - before) * 100)} points from {pct(before)}"


# --- estimates (spec §5.6) -------------------------------------------------------------------------

def trend(known: dict[int, float], years: list[int]) -> dict[str, list[float]]:
    """Weighted least squares on ln(value), solved from the normal equations; each year counts 0.7
    times the next. `line` keeps the pace, `fading` keeps 80% of the pace each further year."""
    last = max(known)
    sw = swt = swy = swtt = swty = 0.0
    for t, v in known.items():
        w, y = 0.7 ** (last - t), math.log(v)
        t -= last                                    # small numbers: t² of 2023 would eat the digits
        sw, swt, swy, swtt, swty = sw + w, swt + w * t, swy + w * y, swtt + w * t * t, swty + w * t * y
    pace = (sw * swty - swt * swy) / (sw * swtt - swt * swt)
    return {"line": [known[last] * math.exp(pace * (y - last)) for y in years],
            "fading": [known[last] * math.exp(pace * sum(0.8 ** i for i in range(1, y - last + 1))) for y in years]}


def weighted_median(pairs: list[tuple[float, float]]) -> float:
    pairs = sorted(pairs)
    half, run = sum(w for _m, w in pairs) / 2, 0.0
    for m, w in pairs:
        run += w
        if run >= half - 1e-12:
            return m
    raise AssertionError


def quantile(xs: list[float], q: float) -> float:
    xs = sorted(xs)
    at = (len(xs) - 1) * q
    lo = int(at)
    return xs[lo] + (xs[min(lo + 1, len(xs) - 1)] - xs[lo]) * (at - lo)


def contest(series: dict[str, dict[int, float]], third) -> dict:
    """`series`: {place: known normal years}. `third(known, years)` stands in for chronos."""
    misses: dict[str, list] = {"line": [], "fading": [], "chronos": []}
    for start in range(2018, 2013, -1):
        targets = list(range(start + 1, start + 6))
        for known in series.values():
            upto = {t: v for t, v in known.items() if t <= start}
            if len(upto) < 5:
                continue
            guess = {**trend(upto, targets), "chronos": third(upto, targets)}
            for k, year in enumerate(targets):
                if year in known:
                    for m in misses:
                        misses[m].append((k + 1, year, abs(guess[m][k] - known[year]) / known[year]))
    newest = max(y for _k, y, _m in misses["line"])
    typical = {m: weighted_median([(x, 0.7 ** (newest - y)) for _k, y, x in rows]) for m, rows in misses.items()}
    winner = next(m for m in ("line", "fading", "chronos") if typical[m] <= min(typical.values()) + 0.005)
    widths, widest = [], 0.0
    for step in range(1, 6):
        widest = max(widest, quantile([x for k, _y, x in misses[winner] if k == step], 0.8))
        widths.append(widest)
    out = {}
    for place, known in series.items():
        mid = ({**trend(known, AHEAD), "chronos": third(known, AHEAD)})[winner]
        out[place] = {y: (v, v * (1 - w), min(1.0, v * (1 + w))) for y, v, w in zip(AHEAD, mid, widths)}
    return {"winner": winner, "typical": typical, "widths": widths, "estimates": out}


def yearly_pace(known: dict[int, float]) -> float:
    """The steady yearly change through the last 5 known years (spec §5.10)."""
    pts = sorted(known.items())[-5:]
    mt = sum(t for t, _v in pts) / len(pts)
    my = sum(math.log(v) for _t, v in pts) / len(pts)
    return math.exp(sum((t - mt) * (math.log(v) - my) for t, v in pts) / sum((t - mt) ** 2 for t, _v in pts)) - 1
