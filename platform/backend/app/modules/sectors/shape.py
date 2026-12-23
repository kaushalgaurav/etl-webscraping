"""Any sheet → one row per place and year (spec §5.15).

`reading.read_frame` reads a plain table: one heading row, places and years down the side (or years
across). `rework` turns the other shapes into that one, by what the cells hold and never by where
they are: several heading rows (an indicator over its years, Male / Female over 2019 2020), states
across the top, a year or a month written inside the headings ("Beds 2019"). A sheet that is plain
already comes back as None, so nothing about it changes.

Months, quarters and dates are read here too (`read_part`): `reading` rolls them up into years.
"""
from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime

import numpy as np
import pandas as pd

from app.modules.sectors.places import known
from app.modules.web_warehouse.years import read_year

MAX_HEAD_ROWS = 6
MAX_TITLE_ROWS = 12
VALUE = "Value"
PLACE, YEAR, PART, GROUP = "State", "Year", "Month", "Category"

_MONTHS = {m: i for i, m in enumerate(("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov",
                                       "dec"), start=1)}
_MONTH = (r"(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sept?(?:ember)?|"
          r"oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)")
_M_Y = re.compile(rf"^{_MONTH}\.?[\s,'’/-]*(\d{{4}}|\d{{2}})$", re.IGNORECASE)
_Y_M = re.compile(rf"^(\d{{4}})[\s,/-]*{_MONTH}\.?$", re.IGNORECASE)
_M = re.compile(rf"^{_MONTH}\.?$", re.IGNORECASE)
_ISO = re.compile(r"^(\d{4})[-/](\d{1,2})(?:[-/](\d{1,2}))?(?:[ T]00:00(?::00(?:\.0+)?)?)?$")
_MY = re.compile(r"^(\d{1,2})[-/](\d{4})$")
_DMY = re.compile(r"^(\d{1,2})[-/.](\d{1,2})[-/.](\d{4})$")
_Q = re.compile(r"^(?:q(?:uarter)?\s*-?\s*([1-4]))(?:[\s,/-]*(\d{4}(?:\s*[-–/]\s*\d{2,4})?))?$", re.IGNORECASE)
_Y_Q = re.compile(r"^(\d{4}(?:\s*[-–/]\s*\d{2,4})?)[\s,/-]*q(?:uarter)?\s*-?\s*([1-4])$", re.IGNORECASE)
_SPAN = re.compile(rf"^{_MONTH}\s*(?:-|–|to)\s*{_MONTH}(?:[\s,]+(\d{{4}}))?$", re.IGNORECASE)
_YEAR_INSIDE = re.compile(r"(?<![\d.])((?:FY\s*)?(?:19|20)\d{2}(?:\s*[-–—/]\s*(?:\d{4}|\d{2}))?)(?![\d.])", re.IGNORECASE)


@dataclass(frozen=True)
class Part:
    """A piece of a year: `at` orders the pieces inside it (100 × month + day, or the quarter)."""
    year: str | None
    at: int
    kind: str                       # month | quarter | day
    start_month: int | None = None


def _month(text: str) -> int:
    return _MONTHS[text[:3].lower()]


def read_part(v) -> Part | None:
    """"Jan 2022", "2022-01", "Q1 2022", "April", "Apr-Jun 2022", a date; None for anything else."""
    if v is None or isinstance(v, (int, float, np.integer, np.floating)):
        return None
    if isinstance(v, (datetime, pd.Timestamp)):
        return None if pd.isna(v) else _dated(v.year, v.month, v.day)
    text = " ".join(str(v).split())
    if not text or len(text) > 30:
        return None
    if m := _M_Y.match(text):
        y = int(m[2]) + (2000 if len(m[2]) == 2 else 0)
        return _dated(y, _month(m[1]))
    if m := _Y_M.match(text):
        return _dated(int(m[1]), _month(m[2]))
    if m := _M.match(text):
        return Part(None, _month(m[1]) * 100, "month", _month(m[1]))
    if m := _ISO.match(text):
        if m[3] is None and len(m[2]) == 2 and int(m[2]) == (int(m[1]) + 1) % 100 and int(m[2]) > 12:
            return None                                   # 2019-20 is a financial year
        return _dated(int(m[1]), int(m[2]), int(m[3] or 1))
    if m := _MY.match(text):
        return _dated(int(m[2]), int(m[1]))
    if m := _DMY.match(text):
        return _dated(int(m[3]), int(m[2]), int(m[1]))
    if m := _Q.match(text) or None:
        return _quarter(int(m[1]), m[2])
    if m := _Y_Q.match(text):
        return _quarter(int(m[2]), m[1])
    if m := _SPAN.match(text):
        a, b = _month(m[1]), _month(m[2])
        if (b - a) % 12 == 2:
            year = read_year(m[3]) if m[3] else None
            return None if m[3] and not year else Part(year, a * 100, "quarter", a)
    return None


def _dated(year: int, month: int, day: int = 1) -> Part | None:
    name = read_year(str(year))
    if name is None or not 1 <= month <= 12 or not 1 <= day <= 31:
        return None
    return Part(name, month * 100 + (day if day > 1 else 0), "day" if day > 1 else "month", month)


def _quarter(q: int, year: str | None) -> Part | None:
    name = read_year(year) if year else None
    return None if year and not name else Part(name, q, "quarter")


# --- the cells --------------------------------------------------------------------------------

def _null(v) -> bool:
    return v is None or (isinstance(v, float) and np.isnan(v)) or v is pd.NaT or (isinstance(v, str) and not v.strip())


def _number(v) -> float | None:
    if isinstance(v, (int, float, np.integer, np.floating)) and not isinstance(v, bool):
        return None if _null(v) else float(v)
    if not isinstance(v, str):
        return None
    try:
        return float(v.replace(",", "").replace("%", "").replace("₹", "").strip())
    except ValueError:
        return None


def _period(v) -> bool:
    return read_year(v) is not None or read_part(v) is not None


def _label(v) -> str:
    return " ".join(str(v).split())


def grid_of(df: pd.DataFrame) -> list[list]:
    """The sheet as it was typed: the reader's own headings ("Unnamed: 3", "Male.1") put back."""
    names = [str(c) for c in df.columns]
    seen = set(names)
    head = []
    for n in names:
        base, dot, tail = n.rpartition(".")
        if n.startswith("Unnamed:"):
            head.append(None)
        elif dot and tail.isdigit() and base in seen:
            head.append(base)
        else:
            head.append(n)
    return [head] + df.astype(object).values.tolist()


def _is_numbering(row: list) -> bool:
    """The row of column numbers under government headings: 1, 2, 3, … or (1), (2), (3)."""
    got = [_number(str(v).strip(" ()")) for v in row if not _null(v)]
    return len(got) >= 3 and got == [float(i) for i in range(int(got[0] or 0), int(got[0] or 0) + len(got))] and got[0] == 1


def _heading_like(row: list) -> bool:
    return all(_number(v) is None or read_year(v) is not None for v in row if not _null(v))


@dataclass
class Heads:
    titles: list[str]
    rows: list[list]
    body: list[list]


def split(grid: list[list], titles: int | None = None, heads: int | None = None) -> Heads | None:
    """Title rows, heading rows and the numbers below. `titles` / `heads`: how many, when the
    assistant has said so; else the rows are looked at."""
    if titles is not None and heads:
        end = titles + heads
        if end >= len(grid):
            return None
        said = [" ".join(_label(v) for v in r if not _null(v)) for r in grid[:titles]]
        return Heads([t for t in said if t], grid[titles:end], grid[end:])
    top, said = 0, []
    while top < min(MAX_TITLE_ROWS, len(grid)) and sum(not _null(v) for v in grid[top]) < 2:
        text = " ".join(_label(v) for v in grid[top] if not _null(v))
        if text:
            said.append(text)
        top += 1
    if top >= len(grid) or not _heading_like(grid[top]):
        return None
    rows, at = [grid[top]], top + 1
    while at < len(grid) and len(rows) < MAX_HEAD_ROWS:
        row = grid[at]
        rest = [v for v in row[1:] if not _null(v)]
        if _is_numbering(row):
            at += 1
            break
        same = _null(row[0]) or (not _null(rows[-1][0]) and _label(row[0]) == _label(rows[-1][0])) or _null(rows[-1][0])
        if not rest or not _heading_like(row) or not same:      # "Bihar 2010 2005" may well be numbers of beds
            break
        if _null(rows[-1][0]) and not _null(row[0]) and (known(row[0]) or _period(row[0])):
            break                                        # "Bihar" under a blank corner starts the numbers
        rows.append(row)
        at += 1
    body = [r for r in grid[at:] if any(not _null(v) for v in r)]
    return Heads(said, rows, body) if body else None


# --- the columns -------------------------------------------------------------------------------

@dataclass
class Column:
    index: int
    words: list[str] = field(default_factory=list)
    year: str | None = None
    part: str | None = None
    place: str | None = None

    @property
    def text(self) -> str:
        return " · ".join(dict.fromkeys(self.words))


def _filled_across(rows: list[list], columns: list[int]) -> list[list]:
    """A merged heading covers the columns after it, up to the next one written in its row or in a
    row above it."""
    out = [list(r) for r in rows]
    for level in range(len(rows) - 1):                   # the lowest row names its own column only
        last = None
        for c in columns:
            if not _null(out[level][c]):
                last = out[level][c]
            elif any(not _null(rows[up][c]) for up in range(level)):
                last = None
            elif last is not None and not all(_null(rows[low][c]) for low in range(level + 1, len(rows))):
                out[level][c] = last
    return out


def _inside(text: str) -> tuple[str, str] | None:
    """("Beds", "2019") from "Beds 2019" or "2019 - Beds": the one year a heading holds."""
    found = [m for m in _YEAR_INSIDE.finditer(text) if read_year(m[1])]
    if len(found) != 1:
        return None
    m = found[0]
    rest = " ".join((text[:m.start()] + " " + text[m.end():]).split())
    rest = re.sub(r"\(\s*\)|\[\s*\]", "", rest)
    rest = re.sub(r"^[\s\-–—:,_/|]+|[\s\-–—:,_/|]+$", "", rest)
    return rest, read_year(m[1])


def _values_in(body: list[list], c: int) -> bool:
    cells = [r[c] for r in body if not _null(r[c])]
    return bool(cells) and sum(_number(v) is not None for v in cells) >= 0.6 * len(cells)


def _place_name(v) -> bool:
    return isinstance(v, str) and len(v.strip()) > 2 and _number(v) is None and known(v)


def rework(df: pd.DataFrame, is_measure, titles: int | None = None, heads: int | None = None
           ) -> tuple[pd.DataFrame, list[str], list[str]] | None:
    """(plain table, title rows, notes), or None when the sheet needs nothing done.
    `is_measure(heading)`: whether a heading says what is measured (reading's own words)."""
    grid = grid_of(df)
    if len(grid) < 2 or len(grid[0]) < 2:
        return None
    found = split(grid, titles, heads)
    if found is None:
        return None
    width = len(grid[0])
    names = [next((_label(r[c]) for r in reversed(found.rows) if not _null(r[c])), None) for c in range(width)]
    numeric = [c for c in range(width) if _values_in(found.body, c)]
    stacked = len(found.rows) > 1

    def is_time(c: int) -> bool:
        cells = [r[c] for r in found.body if not _null(r[c])]
        return bool(cells) and sum(read_year(v) is not None for v in cells) >= 0.9 * len(cells) and \
            not (names[c] and _period(names[c]))

    side = [c for c in range(width) if c not in numeric]
    first_value = next((c for c in numeric if not is_time(c)), None)
    # A column of years is a side column when it stands before the numbers or is headed like one.
    side += [c for c in numeric if is_time(c) and (first_value is None or c < first_value
                                                   or (names[c] or "").strip().lower() in ("year", "years", "period", "fy"))]
    side += [c for c in numeric if c not in side and names[c] and re.match(r"^(?:s|sl|sr)\.?\s*(?:no|number)?\.?$",
                                                                          names[c], re.IGNORECASE)]
    # A blank column (nothing below its heading) is no column at all.
    side = sorted(c for c in set(side) if any(not _null(r[c]) for r in found.body))
    values = [c for c in numeric if c not in side]
    if not values:
        return None
    rows = _filled_across(found.rows, values)
    columns = []
    for c in values:
        col = Column(c)
        for r in rows:
            v = r[c]
            if _null(v):
                continue
            if read_year(v) is not None:
                col.year = read_year(v)
            elif read_part(v) is not None:
                col.part = _label(v)
            elif _place_name(v):
                col.place = _label(v)
            else:
                col.words.append(_label(v))
        columns.append(col)
    placed = [c for c in columns if c.place]
    if len(placed) < 3 or len(placed) < 0.5 * len(columns):
        for c in placed:                                  # one heading that happens to be a place's name
            c.words.append(c.place)
            c.place = None
        placed = []
    timed = [c for c in columns if c.year or c.part]
    has_time_column = any(is_time(c) for c in side)
    if not timed and not has_time_column:
        inside = {c.index: _inside(c.text) for c in columns if c.text}
        same = Counter(v[0] for v in inside.values() if v)
        if any(n >= 2 for n in same.values()):
            for c in columns:
                if inside.get(c.index) and same[inside[c.index][0]] >= 2:
                    rest, c.year = inside[c.index]
                    c.words = [rest] if rest else []
            timed = [c for c in columns if c.year]
    plain = not stacked and not placed and not found.titles and not any(c.part for c in columns)
    if plain and (not timed or all(not c.words for c in timed)):
        return _cut(found, names, titles)                 # one heading row, years across at most
    if not stacked and not placed and all(c.year and not c.words and not c.part for c in timed):
        return _cut(found, names, titles)                 # titles above a plain table: fix_header's work

    notes = []
    kept = columns
    if placed or timed:
        # Beside places or years, a column without one (Total, Change) has no place in the table.
        kept = [c for c in columns if (not placed or c.place) and (not timed or c.year or c.part)]
        left = [c.text or f"column {c.index + 1}" for c in columns if c not in kept]
        if left:
            notes.append(f"columns beside the {'places' if placed else 'years'} were not used: "
                         + ", ".join(dict.fromkeys(left)))
    words = list(dict.fromkeys(c.text for c in kept))
    grouped = any(words) and bool(found.titles) and not any(is_measure(w) for w in words)
    side_names = _side_names(side, names)
    body = pd.DataFrame([[r[c] for c in side] for r in found.body], columns=side_names, dtype=object)
    for n in side_names:                                  # a state written once over its rows
        if not pd.to_numeric(body[n], errors="coerce").notna().any():
            body[n] = body[n].map(lambda v: None if _null(v) else v).ffill()
    if not (placed or timed) and not grouped:
        # Several heading rows over an otherwise plain table: one name per column is enough.
        for c in kept:
            body[_free(c.text or VALUE, body.columns)] = [r[c.index] for r in found.body]
        return body, found.titles, notes
    spots: dict[tuple, pd.DataFrame] = {}
    order: list[str] = []
    for c in kept:
        measure = VALUE if grouped or not c.text else c.text
        spot = (c.place, c.year, c.part, c.text if grouped else None)
        frame = spots.get(spot)
        if frame is None:
            frame = spots[spot] = body.copy()
            for name, v in ((PLACE, c.place if placed else None), (YEAR, c.year), (PART, c.part), (GROUP, spot[3])):
                if v is not None:
                    frame[_free(name, side_names)] = v
        if measure in frame.columns:                      # the same place, year and heading twice
            measure = f"{measure} (2)"
        if measure not in order:
            order.append(measure)
        frame[measure] = [r[c.index] for r in found.body]
    out = pd.concat(spots.values(), ignore_index=True)
    out = out[[c for c in out.columns if c not in order] + order]
    out = out[out[order].map(lambda v: not _null(v)).any(axis=1)].reset_index(drop=True)
    return out, found.titles, notes


def _cut(found: Heads, names: list[str | None], titles: int | None):
    """A plain table needs nothing done, unless the assistant said where its heading is."""
    if titles is None:
        return None
    heads: list[str] = []
    for i, n in enumerate(names):
        heads.append(_free(n or f"Column {i + 1}", heads))
    return pd.DataFrame(found.body, columns=heads), found.titles, []


def _side_names(side: list[int], names: list[str | None]) -> list[str]:
    out: list[str] = []
    for c in side:
        out.append(_free(names[c] or ("Name" if c == side[0] else f"Column {c + 1}"), out))
    return out


def _free(name: str, taken) -> str:
    n, k = name, 2
    while n in taken:
        n, k = f"{name} ({k})", k + 1
    return n
