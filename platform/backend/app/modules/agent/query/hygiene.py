"""Figures that would mislead Nima, found from their values (2026-12-08: "Ayushman cards per
1,000" was answered with ABHA accounts, stored twice, once as "% ABHAs Created Vs Est.
Population", while the source's estimated population sat under another "%" name).

- `duplicates`: figures of one table holding exactly the same values (at least 3 different
  ones) are one figure: the plainer name is kept (a "%" in the name of a count loses, then
  the shorter label).
- `name_caution`: a figure whose name says "%" but whose values are in the thousands or
  millions, or mostly over 100, is a count or a population under the wrong name.
- `coverage_caution`: a figure most districts leave empty in its latest year: the answer says how
  many report, and a missing value is never a zero.
"""
from __future__ import annotations

import pandas as pd

MIN_DISTINCT = 3
PERCENT_LIMIT = 1000  # a % whose typical value is past this is not a percentage
MOSTLY_OVER = 200     # ... nor one mostly over 100 whose typical value is past this


def values_of(f, tables: dict[str, pd.DataFrame], *, states: bool = False) -> pd.Series | None:
    """The figure's values: its column, or (`states`, or a state-only figure) its state_figures rows."""
    if states or f.table == "state_figures":
        frame = tables.get("state_figures")
        if frame is None or frame.empty:
            return None
        rows = frame[frame["figure"] == f.name]
        if rows.empty:
            return None
        return pd.to_numeric(rows.set_index(["state", "year"])["value"], errors="coerce").sort_index()
    frame = tables.get(f.table)
    if frame is None or f.name not in frame.columns:
        return None
    return pd.to_numeric(frame[f.name], errors="coerce")


def _says_percent(f) -> bool:
    return "%" in f.label or f.unit == "%"


def _preference(f, i: int) -> tuple:
    misleading = _says_percent(f) and f.kind == "count"
    return (misleading, f.table == "state_figures", len(f.label), i)


def _key(values: pd.Series) -> int:
    return int(pd.util.hash_pandas_object(values.fillna(-1.234567e-300), index=True).sum())


def duplicates(figures: list, tables: dict[str, pd.DataFrame]) -> set[int]:
    """Positions in `figures` to drop: figures under another name holding exactly the values of
    one kept. Two entries for the same column stay (both lead to the same data, and the
    longer one is often the precise official name). A state-only figure is also compared with
    a live figure's state values (a feed's copy of it)."""
    groups: dict[tuple, list[tuple[int, pd.Series]]] = {}
    for i, f in enumerate(figures):
        for states in (False, True):
            if states and f.table == "state_figures":
                continue  # its own values are its state values
            values = values_of(f, tables, states=states)
            if values is None or values.nunique() < MIN_DISTINCT:
                continue
            table = "state_figures" if states else f.table
            groups.setdefault((table, _key(values)), []).append((i, values))
    drop: set[int] = set()
    for (table, _), members in groups.items():
        by_name: dict[str, tuple[int, pd.Series]] = {}
        for i, values in members:
            by_name.setdefault(figures[i].name, (i, values))
        if len(by_name) < 2:
            continue
        keep = min(by_name.values(), key=lambda m: _preference(figures[m[0]], m[0]))
        for i, values in members:
            f = figures[i]
            if f.name == figures[keep[0]].name or not values.equals(keep[1]):
                continue
            if table == "state_figures" and f.table != "state_figures":
                continue  # same state values, but its districts may differ: keep it
            drop.add(i)
    return drop


def name_caution(f, tables: dict[str, pd.DataFrame]) -> str | None:
    if not _says_percent(f):
        return None
    values = values_of(f, tables)
    if values is None or values.dropna().empty:
        return None
    known = values.dropna().abs()
    typical = float(known.median())
    # most values over 100 is no percentage either (2026-12-09: HFR "%" = facility counts, typical 664)
    # (a % a little over 100 is common in HMIS coverage: BCG 105%, so the typical value must be far off)
    if typical <= PERCENT_LIMIT and not (typical > MOSTLY_OVER and (known > 100).mean() > 0.5):
        return None
    return (f"Its name says a percentage, but its values are counts (typical value {typical:,.0f}): "
            "it is probably a count or a population under the wrong name. Use it as such only if "
            "that is clearly what it is, say so, and never read it as a %.")


REPORTING = 0.5   # fewer districts than this share with a value: say how many report


def _start(year: str) -> int:
    from app.modules.web_warehouse.years import base_year
    base = base_year(year) or ""
    return int(base[:4]) if base[:4].isdigit() else -1


def coverage_caution(f, tables: dict[str, pd.DataFrame]) -> str | None:
    """'In 2019-2020, only 121 of 609 districts report a value' for a mostly empty figure."""
    from app.modules.agent.query.breaks import FULL, _ORDER
    frame = tables.get(f.table)
    if f.table not in ("hmis", "web", "uploads") or frame is None or f.name not in frame.columns:
        return None
    found = frame.loc[frame[f.name].notna(), "year"].dropna().astype(str)
    if found.empty:
        return None
    # the latest year by its start ("2024 (till April)" and "2024-2025" both after "2023-2024"),
    # not the largest string, which mixed kinds put out of order (review 2026-12-16)
    year = max(found, key=lambda y: (_start(y), y))
    rows = frame[frame["year"].astype(str) == year]
    if "period" in rows.columns:
        periods = set(rows.loc[rows[f.name].notna(), "period"].dropna())
        period = FULL if FULL in periods else max(periods, key=lambda p: (_ORDER.get(p, -1), p))
        rows = rows[rows["period"] == period]
    rows = rows.drop_duplicates("district_id")
    reporting, districts = int(rows[f.name].notna().sum()), len(rows)
    if districts == 0 or reporting >= REPORTING * districts:
        return None
    return (f"In {year}, only {reporting} of {districts} districts report a value: say so, and never "
            "treat the others as zero.")
