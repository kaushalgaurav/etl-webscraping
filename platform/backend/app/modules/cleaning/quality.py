"""How good the data is before and after a Clean: four checks, one 0-100 score.

Every Clean (Census, HMIS, Website table) measures the rows it read and the
rows it wrote, so the admin can see whether cleaning helped. Spec:
docs/superpowers/specs/2026-12-04-clean-quality-score-design.md.

    Filled-in cells    cells holding a value (blanks and 'NA', '-'... are empty on both sides),
                       in the columns that hold at least one value
    Numbers readable   in number columns, values stored as real numbers, not text like "1,234"
    Unique rows        rows that aren't exact copies of another row
    Places recognised  distinct places found in the district master (within their state)

A check is a percentage, or None when it doesn't apply (no number columns, no
places). The score is the plain average of the checks that apply on both sides,
so before and after are always averaged over the same checks.

`measure` only counts, so counts from many datasets (an HMIS Clean) add up
before any percentage is taken. Nothing here changes the data.
"""
import logging
import math
from dataclasses import dataclass, field
from typing import Callable

import numpy as np
import pandas as pd
from sqlalchemy import func, inspect
from sqlalchemy.exc import SQLAlchemyError

from app.constants import district_crosswalk
from app.models import CleanScore, UploadTable, WebTable
from app.modules.cleaning.service import NULL_LIKE

log = logging.getLogger(__name__)

# The same rule coerce_numeric uses to call a text column numeric.
NUMBER_SHARE = 0.9

PlaceFinder = Callable[[pd.DataFrame], dict]

CHECKS = (
    ("filled", "Filled-in cells"),
    ("numbers", "Numbers readable"),
    ("unique", "Unique rows"),
    ("places", "Places recognised"),
)


@dataclass
class Counts:
    cells: int = 0
    filled: int = 0
    number_cells: int = 0
    readable: int = 0
    rows: int = 0
    duplicates: int = 0
    # place key -> found in the district master
    places: dict = field(default_factory=dict)

    def add(self, other: "Counts") -> "Counts":
        self.cells += other.cells
        self.filled += other.filled
        self.number_cells += other.number_cells
        self.readable += other.readable
        self.rows += other.rows
        self.duplicates += other.duplicates
        for key, ok in other.places.items():
            self.places[key] = self.places.get(key, False) or ok
        return self


def _filled_mask(col: pd.Series) -> pd.Series:
    mask = col.notna()
    if col.dtype == object:
        text = col[mask].astype(str).str.strip().str.lower()
        mask.loc[mask] = ~text.isin(NULL_LIKE)
    return mask


def _is_number(value) -> bool:
    return isinstance(value, (int, float, np.integer, np.floating)) and not isinstance(value, (bool, np.bool_))


def _number_counts(col: pd.Series, filled: pd.Series) -> tuple[int, int]:
    """(cells in a number column, of which stored as numbers); (0, 0) when not a number column."""
    n = int(filled.sum())
    if n == 0 or pd.api.types.is_bool_dtype(col):
        return 0, 0
    if pd.api.types.is_numeric_dtype(col):
        return n, n
    values = col[filled]
    text = values.astype(str).str.replace(",", "", regex=False).str.replace("%", "", regex=False).str.strip()
    if pd.to_numeric(text, errors="coerce").notna().mean() < NUMBER_SHARE:
        return 0, 0
    return n, int(values.map(_is_number).sum())


def _duplicates(df: pd.DataFrame) -> int:
    if df.empty or not len(df.columns):
        return 0
    try:
        return int(df.duplicated().sum())
    except TypeError:  # unhashable cells (lists, dicts)
        return int(df.astype(str).duplicated().sum())


def measure(df: pd.DataFrame, places: PlaceFinder | None = None, *, filled: bool = True) -> Counts:
    """Count what the four checks need in `df`; `places` finds the frame's places.

    `filled=False` leaves the Filled-in check out (it then shows as not applying):
    HMIS raw rows split one place's values over several partly filled rows that
    master joins, so their blanks say nothing about the data."""
    counts = Counts(rows=int(len(df)), duplicates=_duplicates(df))
    for name in df.columns:
        col = df[name]
        if isinstance(col, pd.DataFrame):  # repeated column name: take each copy
            for i in range(col.shape[1]):
                counts.add(_column_counts(col.iloc[:, i]))
            continue
        counts.add(_column_counts(col))
    if places is not None and len(df):
        counts.places = places(df)
    if not filled:
        counts.cells = counts.filled = 0
    return counts


def _column_counts(col: pd.Series) -> Counts:
    """A column with no value at all isn't counted: in the shared Census/HMIS layers
    it is another report's column, not missing data."""
    filled = _filled_mask(col)
    n = int(filled.sum())
    if n == 0:
        return Counts()
    number_cells, readable = _number_counts(col, filled)
    return Counts(cells=int(len(col)), filled=n, number_cells=number_cells, readable=readable)


def _blank(value) -> bool:
    return value is None or (isinstance(value, float) and math.isnan(value)) \
        or str(value).strip().lower() in NULL_LIKE


def _key(*parts) -> tuple:
    return tuple("" if _blank(p) else str(p).strip().lower() for p in parts)


def district_places(df: pd.DataFrame, state_col: str | None, district_col: str | None, *,
                    default_state: str | None = None, state_rows: bool = True,
                    skip: Callable[[str], bool] | None = None) -> dict:
    """Places named by a state column (or `default_state`) and a district column.

    A row with no district is a state place when `state_rows`, else ignored.
    `skip` drops names that aren't places (a table's Total row)."""
    cols = [c for c in (state_col, district_col) if c and c in df.columns]
    if district_col and district_col not in df.columns:
        district_col = None
    if state_col and state_col not in df.columns:
        state_col = None
    if not cols or (state_col is None and default_state is None):
        return {}
    found: dict = {}
    for row in df[cols].drop_duplicates().itertuples(index=False):
        values = dict(zip(cols, row))
        state = values.get(state_col) if state_col else None
        state = default_state if _blank(state) else state
        district = values.get(district_col) if district_col else None
        if _blank(district):
            if not state_rows or _blank(state):
                continue
            ok = district_crosswalk.lookup_state(str(state)) is not None
            key = _key(state, None)
        else:
            if skip is not None and skip(str(district)):
                continue
            ok = not _blank(state) and district_crosswalk.lookup_district(str(state), str(district)) is not None
            key = _key(state, district)
        found[key] = found.get(key, False) or ok
    return found


def hmis_places(df: pd.DataFrame) -> dict:
    """HMIS rows name places by (level, parent_area, area): the national row is no
    place, a state row is its area (minus a leading '_'), a district row sits in
    its parent state. The same reading hmis_warehouse._resolve_geography uses."""
    cols = ["level", "parent_area", "area"]
    if any(c not in df.columns for c in cols):
        return {}
    found: dict = {}
    for level, parent, area in df[cols].drop_duplicates().itertuples(index=False):
        if level == "national" or _blank(area):
            continue
        if level == "state":
            name = str(area).lstrip("_")
            ok = district_crosswalk.lookup_state(name) is not None
            key = _key(name, None)
        else:
            ok = not _blank(parent) and district_crosswalk.lookup_district(str(parent), str(area)) is not None
            key = _key(parent, area)
        found[key] = found.get(key, False) or ok
    return found


def _pct(part: int, whole: int) -> float | None:
    return None if whole == 0 else round(100.0 * part / whole, 1)


def _parts(c: Counts) -> dict:
    return {
        "filled": _pct(c.filled, c.cells),
        "numbers": _pct(c.readable, c.number_cells),
        "unique": _pct(c.rows - c.duplicates, c.rows),
        "places": _pct(sum(c.places.values()), len(c.places)),
    }


def _average(values: list[float]) -> int | None:
    if not values:
        return None
    return int(math.floor(sum(values) / len(values) + 0.5))


def score(before: Counts, after: Counts) -> dict:
    """The reply's `quality` block: score before/after, change, and each check."""
    b, a = _parts(before), _parts(after)
    both = [k for k, _ in CHECKS if b[k] is not None and a[k] is not None]
    checks = {k: {"label": label, "before": b[k], "after": a[k]} for k, label in CHECKS}
    checks["unique"]["removed"] = max(before.duplicates - after.duplicates, 0)
    checks["places"]["unrecognised"] = sum(1 for ok in after.places.values() if not ok)
    s_before = _average([b[k] for k in both])
    s_after = _average([a[k] for k in both])
    return {
        "before": s_before,
        "after": s_after,
        "change": None if s_before is None or s_after is None else s_after - s_before,
        "rows_before": before.rows,
        "rows_after": after.rows,
        "checks": checks,
    }


# Saved scores ------------------------------------------------------------------
TABLE = "clean_scores"


def record(db, connector: str, survey_id: int | None, quality: dict,
           web_table_id: int | None = None, upload_table_id: int | None = None) -> bool:
    """Save one Clean's score (of one Website or uploaded table, when given); True when saved.

    Not saved when the Clean wasn't for one survey, or when the clean_scores
    table doesn't exist yet (migration not applied): Clean must still work, and
    its reply still carries the score."""
    if survey_id is None or (quality.get("before") is None and quality.get("after") is None):
        return False
    try:
        if not inspect(db.connection()).has_table(TABLE):
            log.warning("%s table missing (migration not applied): Clean score not saved.", TABLE)
            return False
        db.add(CleanScore(survey_id=int(survey_id), connector=connector, web_table_id=web_table_id,
                          upload_table_id=upload_table_id,
                          score_before=quality["before"], score_after=quality["after"],
                          rows_before=quality["rows_before"], rows_after=quality["rows_after"],
                          checks=quality["checks"]))
        db.commit()
        return True
    except SQLAlchemyError:
        db.rollback()
        log.warning("Clean score not saved for %s survey %s.", connector, survey_id, exc_info=True)
        return False


# Which saved tables a connector's scores belong to: (model, clean_scores column).
_TABLES = {"upload": (UploadTable, "upload_table_id")}
_DEFAULT_TABLES = (WebTable, "web_table_id")


def _tables_of(connector: str) -> tuple[type, str]:
    return _TABLES.get(connector, _DEFAULT_TABLES)


def public(row, table_key: str | None = None) -> dict:
    """A saved score as the API shows it; the table is named under its own id key."""
    id_key = _tables_of(row.connector)[1]
    return {"connector": row.connector, "survey_id": row.survey_id, id_key: table_key,
            "cleaned_at": row.created_at.isoformat() if row.created_at else None,
            "before": row.score_before, "after": row.score_after,
            "change": (None if row.score_before is None or row.score_after is None
                       else row.score_after - row.score_before),
            "rows_before": row.rows_before, "rows_after": row.rows_after, "checks": row.checks}


def history(db, connector: str, survey_id: int, web_table_id: int | None = None,
            limit: int = 10, upload_table_id: int | None = None) -> list[dict]:
    """Saved scores, newest first; [] when the table doesn't exist yet. `web_table_id` /
    `upload_table_id` narrow them to one saved table."""
    if not inspect(db.connection()).has_table(TABLE):
        return []
    model, column = _tables_of(connector)
    own = getattr(CleanScore, column)
    q = (db.query(CleanScore, model.external_id)
         .outerjoin(model, model.id == own)
         .filter(CleanScore.connector == connector, CleanScore.survey_id == survey_id))
    table_id = upload_table_id if column == "upload_table_id" else web_table_id
    if table_id is not None:
        q = q.filter(own == table_id)
    rows = q.order_by(CleanScore.created_at.desc(), CleanScore.id.desc()).limit(limit).all()
    return [public(r, str(key) if key else None) for r, key in rows]


def latest_per_table(db, table_ids: list[int], column: str = "web_table_id") -> dict[int, dict]:
    """The newest saved score of each saved table (internal id -> score); `column` is
    `web_table_id` (Website tables) or `upload_table_id` (uploaded tables)."""
    if not table_ids or not inspect(db.connection()).has_table(TABLE):
        return {}
    own = getattr(CleanScore, column)
    newest = db.query(func.max(CleanScore.id)).filter(own.in_(table_ids)).group_by(own)
    rows = db.query(CleanScore).filter(CleanScore.id.in_(newest)).all()
    return {getattr(r, column): public(r) for r in rows}
