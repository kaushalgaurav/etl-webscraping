"""Fill merged cells: a state or year label printed once over several rows is spread to the rows it
covers, from the table's own labels only. Nothing is invented: a row no label reaches stays empty
and is counted. None of these functions changes the frame it is given."""
from functools import lru_cache

import pandas as pd

from app.constants import district_crosswalk
from app.modules.web_warehouse import years


def _empty(value) -> bool:
    try:
        if pd.isna(value):
            return True
    except (TypeError, ValueError):
        pass
    return not str(value).strip()


def _text(value) -> str:
    return " ".join(str(value).split())


def _labels(values: list) -> list[dict]:
    """The state labels in order: {"rows": [row positions], "state": crosswalk row}.
    Consecutive non-empty fragments that together name a state ("Andaman And Nicobar" +
    "Islands") are one label."""
    cells = [(i, _text(v)) for i, v in enumerate(values) if not _empty(v)]
    out, k = [], 0
    while k < len(cells):
        row, text = cells[k]
        hit = district_crosswalk.lookup_state(text)
        if hit:
            out.append({"rows": [row], "state": hit})
            k += 1
            continue
        joined, rows, found = text, [row], None
        for j in range(k + 1, min(k + 4, len(cells))):
            joined, rows = f"{joined} {cells[j][1]}", [*rows, cells[j][0]]
            found = district_crosswalk.lookup_state(joined)
            if found:
                out.append({"rows": rows, "state": found})
                k = j + 1
                break
        else:
            k += 1   # not a state: left as written, claims nothing
    return out


@lru_cache(maxsize=4096)
def _state_ids(district: str) -> frozenset:
    return frozenset(e["state_id"] for e in district_crosswalk.find_district(district))


def _fits(district, state_id: int) -> bool:
    """A row can belong to the state's run: its district is unknown, or is in that state."""
    if _empty(district):
        return True
    ids = _state_ids(_text(district))
    return not ids or state_id in ids


def fill_states(df: pd.DataFrame, district_col: str, state_col: str) -> tuple[pd.DataFrame, dict]:
    out = df.copy()
    values = out[state_col].tolist()
    districts = out[district_col].tolist()
    labels = _labels(values)
    label_rows = {r for lab in labels for r in lab["rows"]}
    claimed: dict[int, str] = {}
    for lab in labels:
        sid, name = lab["state"]["state_id"], lab["state"]["state"]
        low, high = min(lab["rows"]), max(lab["rows"])
        for r in range(low, high + 1):
            claimed.setdefault(r, name)
        r = low - 1
        while r >= 0 and r not in claimed and r not in label_rows and _fits(districts[r], sid):
            claimed[r] = name
            r -= 1
        r = high + 1
        while r < len(values) and r not in claimed and r not in label_rows \
                and _fits(districts[r], sid):
            claimed[r] = name
            r += 1
    filled = sum(1 for r, _ in claimed.items() if _empty(values[r]))
    for r, name in claimed.items():
        values[r] = name
    out[state_col] = values
    empty = sum(1 for v in values if _empty(v))
    return out, {"filled": filled, "left_empty": empty}


def fill_years(df: pd.DataFrame, district_col: str, state_col: str | None, year_col: str,
               part_note: str | None = None) -> tuple[pd.DataFrame, dict]:
    out = df.copy()
    districts = out[district_col].tolist()
    states = out[state_col].tolist() if state_col else [None] * len(out)
    values = out[year_col].tolist()
    blocks, current, seen = [], [], set()
    for i, (state, district) in enumerate(zip(states, districts)):
        key = (None if state is None or _empty(state) else _text(state).lower(),
               "" if _empty(district) else _text(district).lower())
        if key in seen:
            blocks.append(current)
            current, seen = [], set()
        current.append(i)
        seen.add(key)
    if current:
        blocks.append(current)
    labelled = []
    for rows in blocks:
        found = {years.read_year(values[r]) for r in rows if not _empty(values[r])} - {None}
        labelled.append(next(iter(found)) if len(found) == 1 else None)
    # Two or more labelled blocks beside an unlabelled one: a repeated district may have cut a year
    # in two, so no block's label can be trusted. Nothing is invented (the part note still goes on).
    if sum(y is not None for y in labelled) >= 2 and any(y is None for y in labelled):
        out[year_col] = note_latest(values, part_note)
        return out, {"filled": 0, "left_empty": sum(1 for v in values if _empty(v)), "ambiguous": True}
    filled = 0
    for rows, year in zip(blocks, labelled):
        if year is None:
            continue
        for r in rows:
            filled += _empty(values[r])
            values[r] = year
    out[year_col] = note_latest(values, part_note)
    return out, {"filled": filled, "left_empty": sum(1 for v in values if _empty(v))}


def note_latest(values: list, part_note: str | None) -> list:
    """The title's part note ("till April") on every row of the latest year, wherever those rows
    are: '2024' -> '2024 (till April)'. Other years, empty cells and text that isn't a year stay
    as written. Without a note, the values come back unchanged."""
    if not part_note:
        return list(values)
    read = [None if _empty(v) else years.read_year(v) for v in values]
    found = [(i, y) for i, y in enumerate(read) if y]
    if not found:
        return list(values)
    # the latest start year (a year already noted counts, so a second call changes nothing);
    # between two kinds of the same start year, the one written last
    _, latest = max(found, key=lambda iy: (int(years.base_year(iy[1])[:4]), iy[0]))
    latest = years.base_year(latest)
    return [years.read_year(v, part_note=part_note) if y == latest else v
            for v, y in zip(values, read)]


def fill_merged(df: pd.DataFrame, district_col: str, state_col: str | None, year_col: str | None,
                which: list[str], part_note: str | None = None) -> tuple[pd.DataFrame, dict]:
    report: dict = {}
    if "state" in which and state_col:
        df, report["state"] = fill_states(df, district_col, state_col)
    if "year" in which and year_col:
        df, report["year"] = fill_years(df, district_col, state_col, year_col, part_note)
    return df, report
