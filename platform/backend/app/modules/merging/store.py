"""dashboard_master and dashboard_state: a fixed shape, figures in one bundle column.

Both tables are shared by every survey. They used to get one column per figure, added with
ALTER TABLE the first time any survey brought it, so one survey's figures used up room all the
others shared (Postgres stops at 1,600 columns). Now each row is its address (survey, merge run,
district or state, year) plus `figures`: the row's values as {name: value}, empty ones left out.

Readers never see the bundle: `read` and `page` unpack it into one column per figure, under the
same names as before, holding only the figures the survey's own rows carry.
Spec: docs/superpowers/specs/2026-12-11-dashboard-figures-bundle-design.md
"""
import json
import math
from collections.abc import Iterable

import pandas as pd
from sqlalchemy import (JSON, BigInteger, Column, DateTime, Float, Index, MetaData, Table, Text,
                        inspect, select)
from sqlalchemy.dialects.postgresql import JSONB

from app.models.web_base import BIGINT_ID
from app.modules.merging import schema as merging_schema

MASTER = merging_schema.DASHBOARD_TABLE
STATE = merging_schema.DASHBOARD_STATE_TABLE
FIGURES_COL = "figures"
SURVEY_COL = "survey_id"

# The columns that say which row this is; everything else in a frame is a figure.
ADDRESS: dict[str, tuple[str, ...]] = {
    MASTER: ("survey_id", "_dataset_id", "_ingested_at", "unique_id", "year"),
    STATE: ("survey_id", "_dataset_id", "_ingested_at", "state_id", "state_name", "year"),
}
_NUMBER_ADDRESS = {"unique_id", "state_id"}

SHAPE_MESSAGE = ("{table} still has the old shape (one column per figure). "
                 "Apply migration d7a3c51e9f20: alembic upgrade head")

INSERT_BATCH = 1000


class StoreError(ValueError):
    """A frame or table name the store can't take."""


class StoreShapeError(RuntimeError):
    """The table still has the old wide shape (migration not applied)."""


_META = MetaData()


def _table(name: str, *place: Column) -> Table:
    # Not on Base.metadata: Alembic's autogenerate ignores dashboard_* tables, and the store
    # creates a missing table itself on first write.
    return Table(
        name, _META,
        Column("id", BIGINT_ID, primary_key=True, autoincrement=True),
        Column("survey_id", BigInteger, nullable=False),
        Column("_dataset_id", Text),
        Column("_ingested_at", DateTime),
        *place,
        Column("year", Text),
        Column(FIGURES_COL, JSON().with_variant(JSONB(), "postgresql"), nullable=False),
        Index(f"ix_{name}_bundle_survey_id", "survey_id"),
        Index(f"ix_{name}_bundle_dataset_id", "_dataset_id"),
    )


_TABLES = {
    MASTER: _table(MASTER, Column("unique_id", Float)),
    STATE: _table(STATE, Column("state_id", Float), Column("state_name", Text)),
}

# Tables known to have the new shape, per database. Only a good answer is remembered: a missing
# table may be created a moment later, and an old one is about to be migrated.
_shape_ok: set[tuple[str, str]] = set()


def is_store_table(name: str | None) -> bool:
    return merging_schema.is_layer_table(name)


def table_for(name: str) -> Table:
    try:
        return _TABLES[name]
    except KeyError:
        raise StoreError(f"{name} is not a figures-bundle table.") from None


def check_shape(conn, name: str) -> bool:
    """False when the table doesn't exist yet, True when it has the new shape; refuses the old one."""
    table_for(name)
    key = (str(conn.engine.url), name)
    if key in _shape_ok:
        return True
    insp = inspect(conn)
    if not insp.has_table(name):
        return False
    if FIGURES_COL not in {c["name"] for c in insp.get_columns(name)}:
        raise StoreShapeError(SHAPE_MESSAGE.format(table=name))
    _shape_ok.add(key)
    return True


def figure_order(names: Iterable[str]) -> list[str]:
    """Census figures, then HMIS, then Website, then the rest, each by name.

    JSONB keeps no key order, so this fixed order replaces "the order a merge wrote them";
    it is also the order a merge writes them in."""
    def group(name: str) -> int:
        if name.endswith("_census"):
            return 0
        if name.endswith("_hmis"):
            return 1
        if name.startswith("web_"):
            return 2
        return 3
    return sorted(names, key=lambda n: (group(n), n))


# ---- writing -------------------------------------------------------------------------------

_SKIP = object()
_NUMBER_KINDS = {"floating", "integer", "mixed-integer-float", "decimal"}
_DATE_KINDS = {"datetime64", "datetime", "date"}


def _kind(series: pd.Series) -> str:
    """How a column's values go into JSON, decided as pandas' to_sql would type the column."""
    kind = pd.api.types.infer_dtype(series, skipna=True)
    if kind in _NUMBER_KINDS:
        return "number"
    if kind == "boolean":
        return "bool"
    if kind in _DATE_KINDS:
        return "date"
    return "text"


def _missing(value) -> bool:
    try:
        return bool(pd.isna(value))
    except (TypeError, ValueError):  # a list or array cell
        return False


def _json_value(value, kind: str):
    if _missing(value):
        return _SKIP
    if kind == "number":
        number = float(value)
        return number if math.isfinite(number) else _SKIP  # JSON holds no NaN / inf
    if kind == "bool":
        return bool(value)
    if kind == "date":
        return pd.Timestamp(value).isoformat()
    return str(value)


def _address_value(column: str, value):
    if _missing(value):
        return None
    if column == SURVEY_COL:
        return int(value)
    if column in _NUMBER_ADDRESS:
        try:
            return float(value)
        except (TypeError, ValueError):
            raise StoreError(f"{column} {value!r} is not a number.") from None
    if column == "_ingested_at":
        return pd.Timestamp(value).to_pydatetime()
    return str(value)


def _rows(name: str, df: pd.DataFrame) -> list[dict]:
    address = ADDRESS[name]
    if SURVEY_COL not in df.columns or df[SURVEY_COL].isna().any():
        raise StoreError(f"Every {name} row needs a survey_id.")
    figures = [c for c in df.columns if c not in address]
    packed = {}
    for column in figures:
        kind = _kind(df[column])
        packed[column] = [_json_value(v, kind) for v in df[column].tolist()]
    heads = {c: [_address_value(c, v) for v in df[c].tolist()] if c in df.columns else [None] * len(df)
             for c in address}
    rows = []
    for i in range(len(df)):
        row = {c: heads[c][i] for c in address}
        row[FIGURES_COL] = {c: values[i] for c, values in packed.items() if values[i] is not _SKIP}
        rows.append(row)
    return rows


def write(conn, name: str, df: pd.DataFrame) -> int:
    """Append a frame's rows: address columns from the frame, every other column into `figures`.

    The frame must carry `survey_id` on every row (`persist_dataframe` stamps it, with
    `_dataset_id` and `_ingested_at`). Names are taken as given: pass them through
    `safe_column_names` first, as `persist_dataframe` does. Never alters the table."""
    table = table_for(name)
    rows = _rows(name, df)
    if not check_shape(conn, name):
        table.create(conn)
    for start in range(0, len(rows), INSERT_BATCH):
        conn.execute(table.insert(), rows[start:start + INSERT_BATCH])
    return len(rows)


# ---- reading -------------------------------------------------------------------------------

def _bundle(value) -> dict:
    if value is None:
        return {}
    while isinstance(value, str):  # JSON stored as text (a plain copy of the table)
        value = json.loads(value)
    return value


def unpack(name: str, rows) -> pd.DataFrame:
    """Rows of (address values..., figures) -> one column per figure, address columns first."""
    address = list(ADDRESS[name])
    if not rows:
        return pd.DataFrame(columns=address)
    heads = pd.DataFrame([tuple(r[:-1]) for r in rows], columns=address)
    figures = pd.DataFrame.from_records([_bundle(r[-1]) for r in rows])
    figures = figures[figure_order(figures.columns)]
    for column in figures.columns:
        series = figures[column]
        if pd.api.types.is_numeric_dtype(series) and not pd.api.types.is_bool_dtype(series):
            figures[column] = series.astype("float64")  # stored numbers read back as float, as before
        else:
            figures[column] = series.astype(object).where(series.notna(), None)
    return pd.concat([heads, figures], axis=1)


def read(conn, name: str, *, survey_id: int | None = None,
         dataset_ids: list[str] | None = None) -> pd.DataFrame:
    """The rows in scope, one column per figure they carry (never the table's `id`)."""
    table = table_for(name)
    if not check_shape(conn, name):
        return pd.DataFrame(columns=list(ADDRESS[name]))
    stmt = (select(*[table.c[c] for c in ADDRESS[name]], table.c[FIGURES_COL])
            .order_by(table.c.id))
    if survey_id is not None:
        stmt = stmt.where(table.c.survey_id == survey_id)
    if dataset_ids is not None:
        stmt = stmt.where(table.c._dataset_id.in_(dataset_ids))
    return unpack(name, conn.execute(stmt).all())


# ---- parity --------------------------------------------------------------------------------

def _normalised(df: pd.DataFrame) -> pd.DataFrame:
    out = df.dropna(axis=1, how="all").reset_index(drop=True).copy()
    for column in out.columns:
        series = out[column]
        if column in _NUMBER_ADDRESS:
            out[column] = pd.to_numeric(series, errors="coerce")
        elif column == "_ingested_at" or pd.api.types.is_datetime64_any_dtype(series):
            stamps = pd.to_datetime(series, errors="coerce")
            out[column] = stamps.map(lambda v: None if pd.isna(v) else v.isoformat())
    return out


def _same(a: pd.Series, b: pd.Series) -> pd.Series:
    numeric = all(pd.api.types.is_numeric_dtype(s) and not pd.api.types.is_bool_dtype(s)
                  for s in (a, b))
    if numeric:
        a, b = a.astype("float64"), b.astype("float64")
        return (a == b) | (a.isna() & b.isna())
    as_text = lambda v: None if _missing(v) else str(v)  # noqa: E731
    return a.map(as_text) == b.map(as_text)


def compare(old: pd.DataFrame, new: pd.DataFrame) -> list[str]:
    """What differs between a survey's old wide rows and the same rows read from the bundle.

    Columns that are empty on every row don't count (the bundle leaves empty values out).
    Rows are compared in order. [] means the same."""
    old, new = _normalised(old), _normalised(new)
    problems = []
    missing = sorted(set(old.columns) - set(new.columns))
    extra = sorted(set(new.columns) - set(old.columns))
    if missing:
        problems.append(f"missing column(s): {', '.join(missing[:10])}")
    if extra:
        problems.append(f"unexpected column(s): {', '.join(extra[:10])}")
    if len(old) != len(new):
        problems.append(f"{len(old)} row(s) before, {len(new)} after")
        return problems
    for column in sorted(set(old.columns) & set(new.columns)):
        same = _same(old[column], new[column])
        if not same.all():
            i = int((~same).idxmax())
            problems.append(f"{column}: {int((~same).sum())} value(s) differ, first at row {i}: "
                            f"{old[column][i]!r} vs {new[column][i]!r}")
    return problems
