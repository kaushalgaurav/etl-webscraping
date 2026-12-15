"""Clamp, judge and word the model's quantiles. Every sentence is a fixed template
filled by code: no model writes text (spec §6)."""
from __future__ import annotations

from dataclasses import dataclass

from app.modules.dashboard.findings import _Text
from app.modules.forecast.series import Refusal, Series

FOOTNOTE = ("Estimates from past values by a forecasting model (Chronos). "
            "Not a certainty: real values depend on what changes.")
OLDER_YEAR_NOTE = "Estimates are shown for the latest year only."


@dataclass(frozen=True)
class Estimate:
    target: str
    step: int
    value: float | None
    low: float | None
    high: float | None
    status: str          # ok | irregular


def _clamp(v: float, unit: str) -> float:
    top = 100.0 if (unit or "").strip() == "%" else float("inf")
    return min(top, max(0.0, float(v)))


def finish(series: Series, quantiles: list[tuple[float, float, float]]) -> list[Estimate]:
    out = []
    for step, ((lo, mid, hi), target) in enumerate(zip(quantiles, series.targets), start=1):
        value = _clamp(mid, series.unit)
        low = min(_clamp(lo, series.unit), value)
        high = max(_clamp(hi, series.unit), value)
        status = "irregular" if high - low > abs(value) else "ok"
        out.append(Estimate(target, step, value, low, high, status))
    return out


def rows(item: Series | Refusal, estimates: list[Estimate] | None, figure_key: str) -> list[dict]:
    """Dicts for `store.save`: one per estimate, or one `refused` row for a refusal."""
    if isinstance(item, Refusal):
        history = [[label, value] for label, value in item.history]
        return [{"figure_key": figure_key, "place_key": item.place_key, "freq": item.freq,
                 "history": history, "target": None, "step": None, "value": None, "low": None,
                 "high": None, "status": "refused", "reason": item.reason}]
    history = [[label, value] for label, value in zip(item.labels, item.values)]
    return [{"figure_key": figure_key, "place_key": item.place_key, "freq": item.freq,
             "history": history, "target": e.target, "step": e.step, "value": e.value,
             "low": e.low, "high": e.high, "status": e.status, "reason": None}
            for e in estimates or []]


def sentence(label: str, unit: str, direction: str, history: list[tuple[str, float]],
             first: Estimate) -> tuple[str, list[dict]]:
    """The fixed sentence for one estimate and the numbers written in it."""
    t = _Text()
    if first.status == "irregular":
        values = [v for _, v in history]
        return (f"Too irregular to estimate: values have moved between "
                f"{t.value(min(values), unit, 'min')} and {t.value(max(values), unit, 'max')}.", t.numbers)
    last_label, last = history[-1]
    value, low, high = first.value, first.low, first.high
    head = f"Estimate for {first.target}: "
    if low <= last <= high:
        text = (f"{head}about the same as now, {t.value(value, unit, 'projection')} "
                f"(likely {t.value(low, unit, 'low')}–{t.value(high, unit, 'high')}, about 8 in 10).")
        return text, t.numbers
    up = value > last
    text = (f"{head}about {t.value(value, unit, 'projection')} "
            f"(likely {t.value(low, unit, 'low')}–{t.value(high, unit, 'high')}, about 8 in 10), "
            f"{'up' if up else 'down'} from {t.value(last, unit, 'last')} in {last_label}.")
    if direction in ("up", "down"):
        good = up if direction == "up" else not up
        text += " That would be an improvement." if good else " That would be a step back."
    return text, t.numbers
