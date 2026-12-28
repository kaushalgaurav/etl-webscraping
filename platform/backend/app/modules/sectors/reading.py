"""Reading a sector file by itself (spec §5.4), rules only.

`read_tables` gives one `ReadTable` per sheet (or CSV): its header row (found below any title
rows), its layout (long / wide by period / matrix), each column's role (place, place code,
category, period, value, low/high bound, derived) and its numbers as long `records`:

    measure, cats (tuple of (dimension, value) pairs), place, parent, period, value, low, high

`period` is the year as `web_warehouse/years.read_year` writes it, or None when the table has no
period of its own (then it comes from the sheet, title or file name: `figures.py`). Sheets
of any other shape (stacked headings, places across the top) are made plain first by `shape.py`;
months and quarters are rolled up into years here (`_roll_up`). Views of the same numbers, figure identity and place levels are decided across tables in `figures.py`.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from app.modules.scraping.files import read_file
from app.modules.web_warehouse.years import read_year
from app.modules.sectors import shape
from app.modules.sectors.places import PLACE_WORDS, known

MAX_CATEGORY_VALUES = 200
GENERIC = "Value"
RECORD_COLUMNS = ["measure", "cats", "place", "parent", "period", "value", "low", "high"]

PERIOD_WORDS = {"year", "years", "period", "fy", "session", "yr"}
LOW_WORDS = {"lower", "low", "lb", "min", "minimum", "lci", "ll", "lo"}
HIGH_WORDS = {"upper", "high", "ub", "max", "maximum", "uci", "ul", "hi"}
CHANGE_WORDS = {"change", "difference", "diff", "gap", "growth", "increase", "decrease", "delta", "pp", "cagr"}
PCT_WORDS = {"percent", "percentage", "pct", "share", "proportion"}
MONEY_WORDS = {"rs", "inr", "rupees", "rupee", "lakh", "lakhs", "crore", "crores", "cr", "budget", "expenditure",
               "cost", "costs", "spend", "spending", "amount", "income", "revenue", "salary", "usd", "allocation"}
COUNT_WORDS = {"number", "no", "count", "population", "cases", "deaths", "births", "people", "persons",
               "households", "beds", "facilities", "staff", "teachers", "students", "enrolment", "enrollment"}
# A heading that says how many or how much: never a place code, however steady its numbers are.
AMOUNT_WORDS = (COUNT_WORDS | MONEY_WORDS | PCT_WORDS) - {"no", "number"}
CODE_WORDS = {"id", "code", "cd", "lgd"}
# A numeric column with one of these words, few whole-number values and several rows per place and
# year is a category (age 15, 20, 25…), not a figure.
CATEGORY_WORDS = {"age", "group", "class", "grade", "category", "size", "standard", "std", "band", "quintile",
                  "decile"}
# Values of a place-worded column that are not places ("Area": Urban / Rural / Total).
NOT_PLACES = {"urban", "rural", "total", "all", "male", "female", "combined", "overall", "both", "others", "other"}
# A column that names one person or case per row: such a table is a list to count, not figures.
PERSON_WORDS = {"person", "respondent", "patient", "student", "beneficiary", "member", "child", "name", "id", "uid",
                "case", "applicant", "employee", "worker"}
PERSON = ("each row looks like one person or case, not a figure for a place and year: count or average the rows by "
          "place and year first")
MIN_PERSON_ROWS = 20
_SERIAL = re.compile(r"^(?:s|sl|sr|serial)\.?\s*(?:no|number|num)?\.?$", re.IGNORECASE)
_BLANK_HEADING = re.compile(r"^(?:Unnamed: \d+|Column \d+)$")
# Words that say a column is its own measure (so a table of such columns is not a matrix).
MEASURE_MARKERS = PCT_WORDS | MONEY_WORDS | {"number", "no", "count", "population", "total", "index", "ratio",
                                             "average", "mean", "rate", "per"}
_PER_N = re.compile(r"\bper\s*(?:1[,\s]?000|100|10[,\s]?000|100[,\s]?000|1[,\s]?00[,\s]?000|lakh|thousand|"
                    r"million|capita|hundred)\b", re.IGNORECASE)


def tokens(text) -> set[str]:
    return set(re.findall(r"[a-z0-9]+", str(text or "").lower()))


@dataclass
class ReadTable:
    file: str
    sheet: str | None
    title: str
    title_rows: list[str]
    columns: list[str]
    layout: str                                        # long | wide | matrix | none
    roles: dict[str, str] = field(default_factory=dict)
    bounds: dict[str, dict] = field(default_factory=dict)
    units: dict[str, str] = field(default_factory=dict)
    records: pd.DataFrame = field(default_factory=lambda: pd.DataFrame(columns=RECORD_COLUMNS))
    notes: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)  # what a reader of the dashboard must know
    over: dict[str, str] = field(default_factory=dict)  # measure -> how months became years: total | latest | average
    helped: bool = False                               # the assistant said how the sheet is laid out

    @property
    def name(self) -> str:
        return f"{self.file} · {self.sheet}" if self.sheet else self.file

    def context(self) -> str:
        """The table's own words around its numbers: title rows, sheet and title."""
        return " ".join([*self.title_rows, self.sheet or "", self.title or ""])


# --- the header row --------------------------------------------------------------------------

def _null(v) -> bool:
    return v is None or (isinstance(v, float) and np.isnan(v)) or (isinstance(v, str) and not v.strip())


def _is_text(v) -> bool:
    if not isinstance(v, str):
        return False
    try:
        float(v.replace(",", ""))
        return False
    except ValueError:
        return True


STACKED = "could not find its headings (more than one header row)"


def _stacked(header: list, below: list) -> bool:
    """The row under the header is a second header row: its first cell is blank, and its other
    cells are all words or years, at least one of them under a blank heading (Male / Female over
    2019 2020 2019 2020)."""
    if not below or not _null(below[0]):
        return False
    cells = [(h, v) for h, v in zip(header[1:], below[1:]) if not _null(v)]
    if len(cells) < 2:
        return False
    wordy = all(_is_text(v) or read_year(v) is not None for _h, v in cells)
    under_blank = any(_null(h) or str(h).startswith("Unnamed:") for h, _v in cells)
    return wordy and under_blank


def fix_header(df: pd.DataFrame) -> tuple[pd.DataFrame, list[str]]:
    """When most headings are blank ("Unnamed: n"), the header is lower down: the first row whose
    cells are mostly text, spanning most columns, followed by rows that are mostly filled. The rows
    above it are kept as title rows (they may hold the period or unit)."""
    cols = [str(c) for c in df.columns]
    if sum(c.startswith("Unnamed:") for c in cols) < len(cols) / 2:
        if len(df) and _stacked(cols, df.astype(object).iloc[0].tolist()):
            return df.iloc[0:0], [STACKED]
        return df, []
    grid = [[None if c.startswith("Unnamed:") else c for c in cols]] + df.astype(object).values.tolist()
    width = len(cols)
    for r in range(min(20, len(grid) - 1)):
        row = grid[r]
        filled = [i for i, v in enumerate(row) if not _null(v)]
        if len(filled) < 2 or len(filled) < 0.5 * width:
            continue
        if sum(_is_text(row[i]) for i in filled) / len(filled) < 0.8:
            continue
        below = grid[r + 1:r + 6]
        if not below or np.mean([sum(not _null(b[i]) for i in filled) / len(filled) for b in below]) < 0.5:
            continue
        if _stacked(row, grid[r + 1]):
            return df.iloc[0:0], [STACKED]
        header = [str(v).strip() if not _null(v) else f"Column {i + 1}" for i, v in enumerate(row)]
        titles = [" ".join(str(v).strip() for v in g if not _null(v)) for g in grid[:r]]
        body = pd.DataFrame(grid[r + 1:], columns=_unique(header))
        return body, [t for t in titles if t]
    return df, []


def _unique(names: list[str]) -> list[str]:
    seen: dict[str, int] = {}
    out = []
    for n in names:
        n = " ".join(str(n).split()) or "Column"
        if n in seen:
            seen[n] += 1
            n = f"{n} ({seen[n]})"
        else:
            seen[n] = 1
        out.append(n)
    return out


# --- columns ---------------------------------------------------------------------------------

def _numbers(s: pd.Series) -> pd.Series:
    if pd.api.types.is_numeric_dtype(s):
        return pd.to_numeric(s, errors="coerce").astype(float)
    text = s.astype(str).str.replace(",", "", regex=False).str.replace("%", "", regex=False).str.strip()
    return pd.to_numeric(text.where(~s.isna()), errors="coerce").astype(float)


def _years(s: pd.Series) -> pd.Series:
    cache: dict = {}

    def one(v):
        if _null(v):
            return None
        if v not in cache:
            cache[v] = read_year(v)
        return cache[v]
    return s.map(one)


def _state_share(s: pd.Series) -> float:
    from app.constants.district_crosswalk import lookup_state

    values = s.dropna().astype(str).str.strip().unique()[:500]
    return sum(lookup_state(v) is not None for v in values) / max(1, len(values))


def pct_in_cells(s: pd.Series) -> bool:
    """Most written cells end with a % sign ("69.2%")."""
    text = s.dropna()
    text = text[text.map(lambda v: isinstance(v, str))]
    return len(text) > 0 and text.str.strip().str.endswith("%").mean() >= 0.8


def unit_of(header: str, values: pd.Series, context: str = "", pct_cells: bool = False) -> str:
    """fraction | percent | rate | money | count | index | number, from words then values."""
    text = header if header != GENERIC else f"{header} {context}"
    words = tokens(text)
    finite = values[np.isfinite(values)]
    if pct_cells:
        return "percent"
    if "%" in text or words & PCT_WORDS:
        return "fraction" if len(finite) and finite.min() >= 0 and finite.max() <= 1 else "percent"
    if _PER_N.search(text) or "rate" in words:
        return "rate"
    if words & MONEY_WORDS or "₹" in text:
        return "money"
    if words & COUNT_WORDS:
        return "count"
    if "index" in words:
        return "index"
    return "number"


def _is_measure_header(header: str) -> bool:
    return "%" in header or "₹" in header or bool(tokens(header) & MEASURE_MARKERS) or bool(_PER_N.search(header))


def _brackets(value: pd.Series, bound: pd.Series, side: str) -> float:
    both = value.notna() & bound.notna()
    if both.sum() < 1:
        return 0.0
    ok = (bound[both] <= value[both] + 1e-12) if side == "low" else (bound[both] >= value[both] - 1e-12)
    return float(ok.mean())


def _is_derived(c: pd.Series, operands: dict[str, pd.Series]) -> bool:
    """c = (a − b) × k or a ÷ b × k for two other columns, k ∈ {1, 100, 1000}, in ≥ 99% of rows."""
    names = list(operands)
    for i, a in enumerate(names):
        for b in names:
            if a == b:
                continue
            x, y = operands[a], operands[b]
            both = c.notna() & x.notna() & y.notna()
            if both.sum() < 3:
                continue
            cc, xx, yy = c[both].to_numpy(), x[both].to_numpy(), y[both].to_numpy()
            with np.errstate(divide="ignore", invalid="ignore"):
                candidates = [xx - yy, xx / yy]
            for base in candidates:
                for k in (1, 100, 1000):
                    if np.mean(np.isclose(cc, base * k, rtol=1e-4, atol=1e-9)) >= 0.99:
                        return True
    return False


def read_frame(file: str, sheet: str | None, df: pd.DataFrame, title_rows: list[str],
               title: str = "", hints: dict | None = None, over_year=None) -> ReadTable:
    """`hints`: {"place": column, "period": column} said by the assistant. `over_year(measures)`:
    {measure: total | latest | average}, how a year is made from its months."""
    df = df.dropna(how="all").dropna(axis=1, how="all").reset_index(drop=True)
    df.columns = _unique([str(c) for c in df.columns])
    table = ReadTable(file=file, sheet=sheet, title=title or (sheet or file), title_rows=title_rows,
                      columns=list(df.columns), layout="none")
    if df.empty:
        table.notes.append(STACKED if STACKED in title_rows else "no rows")
        return table
    if sum(bool(_BLANK_HEADING.match(c)) for c in df.columns) >= len(df.columns) / 2:
        table.notes.append("could not find its headings (more than one header row, or none)")
        return table
    roles = table.roles
    nums = {c: _numbers(df[c]) for c in df.columns}
    filled = {c: max(1, int(df[c].notna().sum())) for c in df.columns}
    numeric = {c for c in df.columns if nums[c].notna().sum() / filled[c] >= 0.8}

    hints = hints or {}
    for c in df.columns:
        if c in numeric and _SERIAL.match(c.strip()) and nums[c].dropna().is_monotonic_increasing:
            roles[c] = "ignored"

    # Period headings (wide by period) and a period column.
    headings = [c for c in df.columns if c in numeric and read_year(c) is not None]
    if len(headings) >= 3:
        for c in headings:
            roles[c] = "period_heading"
    period_col = None
    for c in df.columns:
        if c in roles:
            continue
        years = _years(df[c])
        share = years.notna().sum() / filled[c]
        named = bool(tokens(c) & PERIOD_WORDS) or hints.get("period") == c
        if share >= 0.9 and (named or years.nunique() <= 60):
            period_col = c
            roles[c] = "period"
            break

    part_col, parts, period = _part_column(df, roles, nums, filled, period_col)
    if part_col:
        roles[part_col] = "part"

    # Place column(s): text whose values are known places, or a place heading.
    texts = [c for c in df.columns if c not in roles and c not in numeric]
    scored = []
    for c in texts:
        values = df[c].dropna().astype(str).str.strip().unique()
        share = sum(known(v) for v in values[:500]) / max(1, min(len(values), 500))
        generic = sum(v.lower() in NOT_PLACES for v in values) / max(1, len(values))
        # A place heading alone ("Area", "Region") is not enough when its values are Urban/Rural/Total.
        if share >= 0.5 or hints.get("place") == c or (tokens(c) & PLACE_WORDS and len(values) >= 8 and generic < 0.5):
            scored.append((share, len(values), c))
    place_col = parent_col = None
    if scored:
        scored.sort(key=lambda t: (-t[0], -t[1]))
        candidates = [c for _s, _n, c in scored[:2]]
        if len(candidates) == 2:
            a, b = candidates
            sa, sb = _state_share(df[a]), _state_share(df[b])
            if sa >= 0.8 and sb < 0.5:
                place_col, parent_col = b, a              # states and their districts
            elif sb >= 0.8 and sa < 0.5:
                place_col, parent_col = a, b
            else:
                place_col = a                             # two place-like columns: the other is a category
        else:
            place_col = candidates[0]
        roles[place_col] = "place"
        if parent_col:
            roles[parent_col] = "place_parent"

    if hints.get("place") in texts and place_col is None:
        place_col = hints["place"]
        roles[place_col] = "place"

    # Place code: whole numbers one-to-one with the place names.
    # One-to-one only means something when places repeat (several years or categories each),
    # else any column of distinct whole numbers would pass; an id/code heading is enough alone.
    repeats = bool(place_col) and df[place_col].nunique() >= 3 and \
        df.drop_duplicates().groupby(place_col).size().max() > 1
    if place_col:
        for c in df.columns:
            coded = bool(tokens(c) & CODE_WORDS)
            if c in roles or c not in numeric or not (repeats or coded):
                continue
            if not coded and (tokens(c) & AMOUNT_WORDS or re.search(r"\b(number|no\.?) of\b", str(c), re.IGNORECASE)):
                continue                             # 500 schools every year is a figure, not a code
            v = nums[c]
            if v.notna().all() and (v.dropna() % 1 == 0).all() and v.nunique() > 1:
                pair = pd.DataFrame({"code": v, "place": df[place_col]}).dropna()
                if pair.groupby("code")["place"].nunique().max() == 1 and \
                        pair.groupby("place")["code"].nunique().max() == 1:
                    roles[c] = "place_code"

    # Numeric categories: age 15, 20, 25… repeated for every place and year.
    keys = [k for k in (place_col, period_col) if k]
    if keys and df.groupby(keys).size().max() > 1:
        for c in df.columns:
            if c in roles or c not in numeric or not tokens(c) & CATEGORY_WORDS:
                continue
            v = nums[c].dropna()
            if len(v) and (v % 1 == 0).all() and v.nunique() <= 30:
                roles[c] = "category"
                df[c] = v.astype(int).astype(str).reindex(df.index)
                numeric.discard(c)

    # Categories: other text with few values.
    for c in df.columns:
        if c in roles or c in numeric:
            continue
        roles[c] = "category" if df[c].nunique() <= MAX_CATEGORY_VALUES else "ignored"

    # Bounds, derived, values.
    rest = [c for c in df.columns if c not in roles]
    bound_side = {c: ("low" if tokens(c) & LOW_WORDS else "high" if tokens(c) & HIGH_WORDS else None) for c in rest}
    plain = [c for c in rest if bound_side[c] is None]
    for c in rest:
        side = bound_side[c]
        if side is None:
            continue
        best = max(plain, key=lambda v: _brackets(nums[v], nums[c], side), default=None)
        if best is not None and _brackets(nums[best], nums[c], side) >= 0.99 and \
                side not in table.bounds.get(best, {}):
            roles[c] = side
            table.bounds.setdefault(best, {})[side] = c
    operands = {c: nums[c] for c in [*headings, *rest] if c in numeric}
    for c in rest:
        if c in roles:
            continue
        named_change = bool(tokens(c) & CHANGE_WORDS)
        # Only a column named like a change, or beside year headings, is tested: "Female" = Total − Male
        # is a figure of its own.
        if (named_change or len(headings) >= 3) and len(operands) >= 3 \
                and _is_derived(nums[c], {k: v for k, v in operands.items() if k != c}):
            roles[c] = "derived"
    values = [c for c in rest if c not in roles]
    twins = [c for c in values if (m := re.match(r"^(.*?)(?: \((\d+)\)|\.(\d+))$", c)) and m[1] in values]
    if twins:
        firsts = {re.sub(r"(?: \(\d+\)|\.\d+)$", "", c) for c in twins}
        for c in [*firsts, *twins]:
            roles[c] = "ignored"
        values = [c for c in values if c not in roles]
        table.warnings.append(f"Columns that share one heading ({', '.join(sorted(firsts)[:3])}) were left out: nothing "
                              "in the sheet tells them apart.")
    for c in values:
        roles[c] = "value"
    table.roles = {c: roles[c] for c in df.columns if c in roles}

    categories = [c for c in df.columns if roles.get(c) == "category"]
    # Merged cells (a state written once over its districts) come out blank below the first row.
    for c in [place_col, parent_col, *categories]:
        if c:
            df[c] = df[c].ffill()
    base = pd.DataFrame({
        "place": _text(df[place_col]) if place_col else None,
        "parent": _text(df[parent_col]) if parent_col else None,
        "cat_values": list(zip(*[_text(df[c]).fillna("") for c in categories])) if categories
        else [()] * len(df),
    })
    if period_col:
        period = _years(df[period_col])
    elif period is None:
        period = pd.Series([None] * len(df))
    dated = period.notna().any()
    if dated:
        unread = int(period.isna().sum())
        if unread:
            table.notes.append(f"{unread} rows without a readable period were left out")

    frames = []
    if len(headings) >= 3:
        table.layout = "wide"
        context = table.context()
        unit = unit_of(GENERIC, pd.concat([nums[h] for h in headings]), context,
                       any(pct_in_cells(df[h]) for h in headings))
        for h in headings:
            frames.append(_records(base, period=pd.Series([read_year(h)] * len(df)), measure=GENERIC,
                                   cats=categories, values=nums[h]))
        table.units[GENERIC] = unit
        if values:
            table.notes.append("columns beside the years were not used: " + ", ".join(values))
    elif not dated and place_col and len(values) >= 3 and not any(_is_measure_header(v) for v in values):
        table.layout = "matrix"
        table.units[GENERIC] = unit_of(GENERIC, pd.concat([nums[v] for v in values]), table.context(),
                                       any(pct_in_cells(df[v]) for v in values))
        for v in values:
            frames.append(_records(base, period=period, measure=GENERIC, cats=categories, values=nums[v],
                                   extra=("Category", v)))
    elif values:
        table.layout = "long"
        for v in values:
            b = table.bounds.get(v, {})
            frames.append(_records(base, period=period, measure=v, cats=categories, values=nums[v],
                                   low=nums[b["low"]] if "low" in b else None,
                                   high=nums[b["high"]] if "high" in b else None))
            table.units[v] = unit_of(v, nums[v], table.context(), pct_in_cells(df[v]))
    else:
        table.notes.append("no columns of numbers")
    if frames:
        records = pd.concat(frames, ignore_index=True)
        records["part"] = np.tile(parts.to_numpy(), len(frames)) if part_col else None
        records = records[records["value"].notna() & np.isfinite(records["value"].astype(float))]
        if dated:
            records = records[records["period"].notna()]
        if place_col:
            unplaced = int(records["place"].isna().sum())
            if unplaced:
                table.notes.append(f"{unplaced} values without a place were left out")
            records = records[records["place"].notna()]
        if part_col:
            records = _roll_up(table, records[records["part"].notna()], over_year)
        table.records = records.reset_index(drop=True)[RECORD_COLUMNS]
    if _is_list(df, table, place_col, period):
        table.records, table.layout = table.records.iloc[0:0], "none"
        table.notes[:] = [PERSON]
    return table


def _is_list(df: pd.DataFrame, table: ReadTable, place_col: str | None, period: pd.Series) -> bool:
    """One row per person: a column of names or ids that never repeats, under places and years that do."""
    if len(df) < MIN_PERSON_ROWS or not place_col:
        return False
    if not pd.DataFrame({"place": df[place_col], "period": period}).duplicated(keep=False).mean() >= 0.8:
        return False
    return any(tokens(c) & PERSON_WORDS and c != place_col and table.roles.get(c) != "place_parent"
               and df[c].notna().all() and df[c].nunique() == len(df) for c in df.columns)


# --- months and quarters -------------------------------------------------------------------------

def _part_column(df: pd.DataFrame, roles: dict, nums: dict, filled: dict, period_col: str | None):
    """(column of months, quarters or dates, each row's (year, place in the year), each row's year)."""
    for c in df.columns:
        if c in roles:
            continue
        got = df[c].map(shape.read_part)
        if period_col and "month" in tokens(c) and nums[c].notna().sum() >= 0.9 * filled[c] \
                and nums[c].dropna().isin(range(1, 13)).all():
            got = nums[c].map(lambda v: None if pd.isna(v) else shape.Part(None, int(v) * 100, "month", int(v)))
        if got.notna().sum() < 0.9 * filled[c]:
            continue
        own = got.map(lambda p: p.year if p else None)
        if not period_col and own.notna().sum() < 0.9 * filled[c]:
            return None, None, None                    # "April" without any year: a category
        if period_col:
            return c, got, None
        months = got.map(lambda p: p.start_month if p else None)
        return c, got, _best_years(own, months)
    return None, None, None


def _best_years(years: pd.Series, months: pd.Series) -> pd.Series:
    """Months written with their calendar year: kept so, or read as April–March years when that
    leaves more of them whole (a file from April 2021 to March 2024)."""
    if months.isna().all() or years.dropna().str.contains("-").any():
        return years
    y = pd.to_numeric(years, errors="coerce")
    start = y - (months < 4)
    financial = start.map(lambda v: None if pd.isna(v) else f"{int(v)}-{int(v) + 1}")

    def whole(name: pd.Series) -> int:
        seen = pd.DataFrame({"y": name, "m": months}).dropna().drop_duplicates().groupby("y").size()
        return int((seen == seen.max()).sum()) if len(seen) and seen.max() >= months.nunique() else 0
    return financial if whole(financial) > whole(years) else years


def _roll_up(table: ReadTable, records: pd.DataFrame, over_year) -> pd.DataFrame:
    """One value a year from its months or quarters. Only whole years count: a year with fewer of
    them than the others, or a place that misses one, is left out and said so."""
    if records.empty:
        return records
    r = records.assign(_c=records["cats"].map(str), _parent=records["parent"].fillna(""), _place=records["place"].fillna(""),
                       _at=records["part"].map(lambda p: p.at))
    kinds = {p.kind for p in r["part"]}
    word = "months" if kinds == {"month"} else "quarters" if kinds == {"quarter"} else "dates"
    r = r[r["period"].notna()] if r["period"].notna().any() else r.assign(period="")
    key = ["measure", "_c", "_place", "_parent", "period"]
    if r.drop_duplicates([*key, "_at", "value"]).duplicated([*key, "_at"]).any():
        return records                                    # misread or a list: `_repeats` refuses it
    r = r.drop_duplicates([*key, "_at"])
    per_year = r.groupby("period")["_at"].nunique()
    full = int(per_year.max())
    short = sorted(per_year[per_year < full].index)
    if short:
        table.warnings.append(f"{', '.join(short)} {'has' if len(short) == 1 else 'have'} fewer {word} than the other years, "
                              "so left out.")
        r = r[~r["period"].isin(short)]
    size = r.groupby(key)["_at"].transform("nunique")
    gaps = r[size < full]
    if len(gaps):
        table.notes.append(f"{len(gaps[key].drop_duplicates())} yearly values were left out: some of their {word} are missing")
        r = r[size == full]
    if r.empty:
        return r[records.columns]
    how = {}
    open_ones = [m for m in r["measure"].unique() if table.units.get(m) in ("count", "money", "number")]
    said = over_year(open_ones) if over_year and open_ones else {}
    for m in r["measure"].unique():
        mine = r[r["measure"] == m].sort_values("_at")
        steps = mine.groupby(key)["value"].agg(lambda v: bool((np.diff(v) >= 0).all() and v.iloc[-1] > 1.5 * v.iloc[0]))
        grows = full >= 4 and len(steps) >= 5 and steps.mean() >= 0.95      # "so far this year" counts
        how[m] = "average" if m not in open_ones else "latest" if grows else said.get(m) or "average"
    table.over = how
    out = []
    for m, g in r.sort_values("_at").groupby("measure", sort=False):
        way = {"total": "sum", "latest": "last", "average": "mean"}[how[m]]
        some = lambda v, way=way: np.nan if v.isna().any() else getattr(v, way)() if way != "last" else v.iloc[-1]  # noqa: E731
        out.append(g.groupby(key, sort=False).agg(
            cats=("cats", "first"), place=("place", "first"), parent=("parent", "first"),
            value=("value", some), low=("low", some), high=("high", some)).reset_index())
    done = pd.concat(out, ignore_index=True)
    done["period"] = done["period"].map(lambda p: p or None)
    done["part"] = None
    for way, said_as in (("total", "added up"), ("latest", "taken from the last one"), ("average", "averaged")):
        names = [m for m, h in how.items() if h == way]
        if names:
            table.notes.append(f"{word} were {said_as} into years: {', '.join(names)}")
    return done


def _text(s: pd.Series) -> pd.Series:
    """Cells as stripped text; a blank cell stays None (never the text "nan")."""
    return s.map(lambda v: None if _null(v) else (str(int(v)) if isinstance(v, float) and v.is_integer()
                                                   else str(v).strip()))


def _records(base: pd.DataFrame, *, period: pd.Series, measure: str, cats: list[str], values: pd.Series,
             low: pd.Series | None = None, high: pd.Series | None = None, extra: tuple | None = None) -> pd.DataFrame:
    pairs = [tuple(zip(cats, cv)) + ((extra,) if extra else ()) for cv in base["cat_values"]]
    return pd.DataFrame({
        "measure": measure, "cats": pairs, "place": base["place"], "parent": base["parent"],
        "period": period.to_numpy(), "value": values.to_numpy(dtype=float),
        "low": low.to_numpy(dtype=float) if low is not None else np.nan,
        "high": high.to_numpy(dtype=float) if high is not None else np.nan,
    })


def unsure(table: ReadTable) -> bool:
    """The rules may have misread it: nothing usable, or words in it that could be places."""
    if table.layout == "none":
        return PERSON not in table.notes
    if any("share one heading" in w for w in table.warnings):
        return True
    return "place" not in table.roles.values() and any(
        r == "category" for r in table.roles.values()) and not table.records.empty


def _better(new: ReadTable, old: ReadTable) -> bool:
    """The assistant's reading is taken only when it holds together and says more than the rules'."""
    if new.records.empty or _conflicts(new.records):
        return False
    if old.records.empty or _conflicts(old.records):
        return True
    score = lambda t: ("place" in t.roles.values(), t.records["period"].notna().any(), not t.warnings, len(t.records))  # noqa: E731
    return score(new) > score(old)


def _conflicts(records: pd.DataFrame) -> bool:
    """The same figure, place and year more than once with different numbers: a misread table."""
    key = ["measure", "_cats", "place", "_parent", "_period"]
    r = records.assign(_cats=records["cats"].map(str), _parent=records["parent"].fillna(""), place=records["place"].fillna(""),
                       _period=records["period"].fillna(""))
    return bool(r.drop_duplicates([*key, "value"]).duplicated(key).any())


def _read(file: str, item, over_year, said: dict | None = None) -> ReadTable:
    sheet, said = item.locator.get("sheet"), said or {}
    made = shape.rework(item.df, _is_measure_header, said.get("title_rows"), said.get("heading_rows"))
    if made is not None:
        df, title_rows, notes = made
    else:
        df, title_rows = fix_header(item.df)
        notes = []
    names = {" ".join(str(c).split()): c for c in df.columns}
    hints = {k: " ".join(said[k].split()) for k in ("place", "period") if said.get(k) and " ".join(said[k].split()) in names}
    table = read_frame(file, sheet, df, title_rows, title=item.title, hints=hints, over_year=over_year)
    table.notes += notes
    table.helped = bool(said)
    return table


def read_tables(file: str, content: bytes, helper=None) -> list[ReadTable]:
    """Every table of one uploaded file; [] when it can't be read. `helper` (assistant.Reader) is asked
    how a sheet is laid out when the rules aren't sure, and how a year is made from months."""
    extract = read_file(content, file, "")
    out = []
    for item in extract.tables:
        over = helper.over_year if helper else None
        table = _read(file, item, over)
        if helper and unsure(table):
            said = helper.layout(file, item.locator.get("sheet"), shape.grid_of(item.df))
            if said and said.get("one_row_per_person") and table.records.empty:
                table.notes[:] = [PERSON]
            elif said:
                again = _read(file, item, over, said)
                if _better(again, table):
                    table = again
        out.append(table)
    return out
