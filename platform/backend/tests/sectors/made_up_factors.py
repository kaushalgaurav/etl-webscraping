"""MADE-UP factors to go with the sample's real deaths, to see relations being found. Not real data.

What is planted (each state's own level and each year's all-state level aside):
- hospital births → haemorrhage deaths: 10% more hospital births, about 7% fewer (strength −0.8);
- nurses → hospital births: 10% more nurses, about 6% more (strength 0.6);
- ambulances and rainfall: nothing at all. They must not be linked to anything.
The deaths are the workbook's own, so hospital births are worked back from them.

    python -m tests.sectors.made_up_factors        writes fixtures/made_up_health_factors.csv
"""
from pathlib import Path

import numpy as np
import pandas as pd

from tests.sectors import oracle

FILE = Path(__file__).with_name("fixtures") / "made_up_health_factors.csv"
NURSES, BIRTHS, AMBULANCES, RAIN = ("Nurses per 10,000 people", "Births in hospital (%)",
                                    "Ambulances per 100,000 people", "Rainfall (mm)")
ON_DEATHS, ON_BIRTHS, FIT = -0.8, 0.6, 0.75


def _own_moves(v: np.ndarray) -> np.ndarray:
    return v - v.mean(1, keepdims=True) - v.mean(0, keepdims=True) + v.mean()


def _cause_of(effect: np.ndarray, strength: float, rng) -> np.ndarray:
    """Moves x such that `effect` follows x with this strength and x explains FIT of it."""
    back = FIT / strength * effect
    noise = _own_moves(rng.normal(size=effect.shape))
    noise -= effect * (noise * effect).sum() / (effect ** 2).sum()
    return back + noise * np.sqrt((back ** 2).sum() * (1 / FIT - 1) / (noise ** 2).sum())


def table(seed: int = 7) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    book = oracle.workbook()
    states = sorted({p for _c, p in book} - oracle.NOT_STATES)
    years = list(range(2010, 2024))
    n, t = len(states), np.arange(len(years))
    deaths = _own_moves(np.log([[book[oracle.HEM, s][y][0] for y in years] for s in states]))
    births = _cause_of(deaths, ON_DEATHS, rng)
    nurses = _cause_of(births, ON_BIRTHS, rng)
    level = lambda lo, hi: np.log(rng.uniform(lo, hi, (n, 1)))  # noqa: E731
    cols = {NURSES: np.exp(level(10, 25) + 0.02 * t + nurses),
            BIRTHS: np.exp(level(38, 55) + 0.015 * t + births),
            AMBULANCES: np.exp(level(1, 4) + 0.03 * t + rng.normal(0, 0.1, (n, len(years)))),
            RAIN: np.exp(level(500, 2500) + rng.normal(0, 0.15, (n, len(years))))}
    return pd.DataFrame([{"State": s, "Year": y, **{c: round(float(v[i, j]), 1 if c == RAIN else 2) for c, v in cols.items()}}
                         for i, s in enumerate(states) for j, y in enumerate(years)])


if __name__ == "__main__":
    table().to_csv(FILE, index=False)
    print(FILE)
