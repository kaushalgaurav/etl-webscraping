"""India where the files only have states (spec §5.17; the user's request, 23 Dec).

A figure with values for nearly every state but none for India gets an India row worked out from
them: counts and amounts are added up; rates, shares and scores can't be, so they are the plain
average of the states, each counting the same. It is never passed off as the country's official
figure: the figure carries how it was made (`india`), and every screen says so. A file's own India
always wins. Runs after the links are found (the rows are ours, not evidence) and before the estimates.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from app.modules.sectors.arrows import _is_rate
from app.modules.sectors.reading import tokens

INDIA = "India"
MIN_STATES = 25


# Money that is an amount spent or received; a cost, price, wage or income may be one visit's or one person's.
SPENT_WORDS = {"spending", "spent", "expenditure", "budget", "allocation", "allocated", "revenue", "amount", "total"}


def _adds_up(f: dict) -> bool:
    """When in doubt it is averaged: an average that says so misleads nobody, a sum of prices does."""
    if f.get("over_year") == "average" or _is_rate(f):
        return False
    return f["unit"] == "count" or (f["unit"] == "money" and bool(tokens(f["name"]) & SPENT_WORDS))


def _families(totals: dict[str, list[str]]) -> dict[str, set[str]]:
    """Every total with its parts (and theirs): official and worked-out numbers never meet in one."""
    out: dict[str, set[str]] = {}
    for total, parts in totals.items():
        joined = {total, *parts}
        for k in list(joined):
            joined |= out.get(k, set())
        for k in joined:
            out[k] = joined
    return out


def add(figures: dict[str, dict], places: dict[str, dict], values: pd.DataFrame,
        totals: dict[str, list[str]]) -> pd.DataFrame:
    """`values` with the India rows added; `figures[k]["india"]` = {how, states} where they were."""
    states = {n for n, p in places.items() if p["level"] == "state"}
    if len(states) < MIN_STATES:
        return values
    official = set(values.loc[values["place"] == INDIA, "figure_key"])
    families = _families(totals)
    rows = []
    mine = values[values["place"].isin(states)]
    for key, g in mine.groupby("figure_key", sort=False):
        if key in official or families.get(key, set()) & official or g["place"].nunique() < MIN_STATES:
            continue
        g = g.assign(_p=g["period"].fillna(""))
        grid = g.pivot_table(index="_p", columns="place", values="value", aggfunc="first")
        # The same states every year, or the average would move when a state joins or leaves.
        same = grid.columns[grid.notna().all()]
        adds = _adds_up(figures[key])
        if len(same) < MIN_STATES or (adds and len(same) < grid.shape[1]):
            last = grid.iloc[-1]
            same = last.index[last.notna()]
            grid = grid[grid[same].notna().all(axis=1)]
            if len(same) < MIN_STATES or (adds and len(same) < len(states)):
                continue
        grid = grid[same]
        first = g.drop_duplicates("_p").set_index("_p")
        odd = g.groupby("_p")["unusual"].mean() >= 0.5
        made = grid.sum(axis=1) if adds else grid.mean(axis=1)
        for p, v in made.items():
            if np.isfinite(v):
                rows.append({"figure_key": key, "place": INDIA, "period": first.at[p, "period"],
                             "start_year": first.at[p, "start_year"], "value": float(v), "low": np.nan, "high": np.nan,
                             "source": first.at[p, "source"], "unusual": bool(odd[p]),
                             "method": "total of states" if adds else "average of states"})
        figures[key]["india"] = {"how": "total" if adds else "average", "states": int(len(same))}
    if not rows:
        return values
    if INDIA not in places:
        places[INDIA] = {"name": INDIA, "level": "india", "state": None, "state_id": None, "district_id": None,
                         "district": None, "unique_id": None, "written": [], "made": True}
    new = pd.DataFrame(rows)
    return pd.concat([values.assign(method=None), new], ignore_index=True)


def label(fig: dict, place: str) -> str:
    """The place as a card names it: "India (average of 29 states)"."""
    made = fig.get("india") if place == INDIA else None
    return f"{place} ({made['how']} of {made['states']} states)" if made else place


def note(fig: dict, place: str) -> str | None:
    made = fig.get("india") if place == INDIA else None
    if not made:
        return None
    if made["how"] == "total":
        return f"The files have no row for India, so this is the total of the {made['states']} states in them."
    return (f"The files have no row for India, so this is the plain average of the {made['states']} states in them, each "
            "counting the same. It is not the country's official figure, which would count bigger states more.")
