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
from collections import OrderedDict
from collections.abc import Iterable

import pandas as pd
from sqlalchemy import (JSON, BigInteger, Column, DateTime, Float, Index, MetaData, Table, Text,
                        inspect, select, text)
from sqlalchemy.dialects.postgresql import JSONB

from app.models.web_base import BIGINT_ID
from app.modules.merging import figure_kinds, schema as merging_schema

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
        # Ids are never reused (Postgres sequences never are), so the newest id tells whether
        # the table changed: the figure-list cache below relies on it.
        sqlite_autoincrement=True,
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
        kind = figure_kinds.kind_of(name)
        if kind is not None:
            return 2 + figure_kinds.KINDS.index(kind)
        return 2 + len(figure_kinds.KINDS)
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
        return _utc_clock(value).isoformat()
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
        return _utc_clock(value).to_pydatetime()
    if isinstance(value, float) and value.is_integer():
        return str(int(value))  # a year read as a number: "2019", never "2019.0"
    return str(value)


def _utc_clock(value) -> pd.Timestamp:
    """A time as its UTC clock time, without a zone, as a TIMESTAMP column has always held it
    (Postgres would otherwise shift an aware time into the session's zone)."""
    stamp = pd.Timestamp(value)
    return stamp.tz_convert("UTC").tz_localize(None) if stamp.tzinfo is not None else stamp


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


# ---- paging (Merged Data view, layer exports) ----------------------------------------------

MAX_LIMIT = 1000
_DEFAULT_ORDER = {
    MASTER: ("_dataset_id", "unique_id", "year", "id"),
    STATE: ("_dataset_id", "state_id", "year", "id"),
}


class StoreReadError(Exception):
    """A page request naming something the table doesn't hold (shown to the caller as a 400)."""


def _figure_sql(conn, param: str, *, as_text: bool) -> str:
    """One figure of each row, its name bound as `:param` (never pasted into the SQL).

    As text for filters (values compare as text, as query strings do); as the JSON value for
    sorting, so numbers sort as numbers."""
    if conn.dialect.name == "postgresql":
        return f"(t.{FIGURES_COL} {'->>' if as_text else '->'} :{param})"
    value = f"(SELECT j.value FROM json_each(t.{FIGURES_COL}) AS j WHERE j.key = :{param})"
    return f"CAST({value} AS TEXT)" if as_text else value


def _spellings(value) -> list[str]:
    """A filter value, plus the way JSON spells it as a number ("5" also matches a stored 5.0)."""
    text_value = str(value)
    try:
        number = repr(float(text_value))
    except ValueError:
        return [text_value]
    return [text_value] if number == text_value else [text_value, number]


def _address_param(column: str, value):
    if column == SURVEY_COL or column in _NUMBER_ADDRESS:
        try:
            number = float(value)
        except (TypeError, ValueError):
            raise StoreReadError(f"Column '{column}' needs a number.") from None
        return int(number) if column == SURVEY_COL else number
    return str(value)


# Answers that scan the whole scope (which figures exist), kept while the rows in that scope stay
# the same. Paging through a survey, or exporting it 1,000 rows at a time, then lists its figures
# once. "The same" is the scope's row count, newest id and sum of ids: the table's newest id alone
# missed a re-merge that committed ids below another survey's newer rows (Postgres hands ids out
# at insert, not at commit) and a survey emptied without new rows (review 2026-12-16).
_CACHE_SIZE = 256
_cache: OrderedDict[tuple, tuple] = OrderedDict()


def _fingerprint(conn, quoted: str, where: str, params: dict) -> tuple:
    return tuple(conn.execute(text(f"SELECT count(*), max(t.id), sum(t.id) FROM {quoted} AS t{where}"),
                              params).one())


def _remembered(conn, quoted: str, key: tuple, compute, where: str = "", params: dict | None = None):
    key = (str(conn.engine.url), quoted, *key)
    now = _fingerprint(conn, quoted, where, params or {})
    hit = _cache.get(key)
    if hit is not None and hit[0] == now:
        _cache.move_to_end(key)
        return hit[1]
    value = compute()
    _cache[key] = (now, value)
    while len(_cache) > _CACHE_SIZE:
        _cache.popitem(last=False)
    return value


def _names(conn, quoted: str, where: str, params: dict) -> tuple:
    """Figure names the rows matching `where` carry, in `figure_order` (remembered)."""
    if conn.dialect.name == "postgresql":
        sql = f"SELECT DISTINCT jsonb_object_keys(t.{FIGURES_COL}) FROM {quoted} AS t{where}"
    else:
        sql = f"SELECT DISTINCT j.key FROM {quoted} AS t, json_each(t.{FIGURES_COL}) AS j{where}"
    scope = ("names", where, tuple(sorted((k, repr(v)) for k, v in params.items())))
    return _remembered(conn, quoted, scope,
                       lambda: tuple(figure_order(r[0] for r in conn.execute(text(sql), params))),
                       where, params)


def _has_figure(conn, quoted: str, figure: str) -> bool:
    """Any row of the table carries `figure` (another survey's figure filters to no rows, not a 400)."""
    sql = f"SELECT 1 FROM {quoted} AS t WHERE {_figure_sql(conn, 'k', as_text=True)} IS NOT NULL LIMIT 1"
    return _remembered(conn, quoted, ("has", figure),
                       lambda: conn.execute(text(sql), {"k": figure}).first() is not None)


def _known(conn, quoted: str, where: str, params: dict, figure: str) -> bool:
    """A figure of the rows in scope (one cheap remembered list), else of any row."""
    return figure in _names(conn, quoted, where, params) or _has_figure(conn, quoted, figure)


def _where(conn, name: str, quoted: str, *, survey_id=None, dataset_ids=None,
           filters=None) -> tuple[str, dict]:
    quote = conn.dialect.identifier_preparer.quote
    address = ADDRESS[name]
    clauses, params = [], {}
    figure_filters = []
    if survey_id is not None:
        clauses.append("t.survey_id = :_survey")
        params["_survey"] = int(survey_id)
    if dataset_ids is not None:
        if not dataset_ids:
            clauses.append("1 = 0")
        else:
            names = ", ".join(f":_d{i}" for i in range(len(dataset_ids)))
            clauses.append(f"t._dataset_id IN ({names})")
            params |= {f"_d{i}": v for i, v in enumerate(dataset_ids)}
    for i, (key, value) in enumerate((filters or {}).items()):
        if key in address:
            clauses.append(f"t.{quote(key)} = :_f{i}")
            params[f"_f{i}"] = _address_param(key, value)
        else:
            figure_filters.append((i, key, value))
    scope_where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
    scope_params = dict(params)
    for i, key, value in figure_filters:
        if not _known(conn, quoted, scope_where, scope_params, key):
            raise StoreReadError(f"Unknown column '{key}'. Available: {', '.join(address)} "
                                 "and the figures this table holds.")
        options = _spellings(value)
        names = ", ".join(f":_f{i}_{j}" for j in range(len(options)))
        clauses.append(f"{_figure_sql(conn, f'_k{i}', as_text=True)} IN ({names})")
        params[f"_k{i}"] = key
        params |= {f"_f{i}_{j}": v for j, v in enumerate(options)}
    return (f" WHERE {' AND '.join(clauses)}" if clauses else ""), params


def figure_names(conn, name: str, *, survey_id: int | None = None,
                 dataset_ids: list[str] | None = None, filters: dict | None = None) -> list[str]:
    """Every figure name the rows in scope carry, in `figure_order`."""
    table_for(name)
    if not check_shape(conn, name):
        return []
    quoted = conn.dialect.identifier_preparer.quote(name)
    where, params = _where(conn, name, quoted, survey_id=survey_id, dataset_ids=dataset_ids,
                           filters=filters)
    return list(_names(conn, quoted, where, params))


def page(conn, name: str, *, limit: int = 50, offset: int = 0,
         dataset_ids: list[str] | None = None, filters: dict | None = None,
         count: bool = True, order_by: list[str] | None = None) -> dict:
    """One page of rows, one column per figure: the answer `warehouse_rows.read_rows` gives.

    Paged in SQL. `columns` lists every figure of the whole query, so it is the same on every
    page and a CSV written page by page keeps one header."""
    table_for(name)
    if not check_shape(conn, name):
        raise StoreReadError(f"{name} does not exist yet — build it first.")
    quote = conn.dialect.identifier_preparer.quote
    quoted = quote(name)
    address = ADDRESS[name]
    limit = max(1, min(int(limit), MAX_LIMIT))
    offset = max(0, int(offset))

    where, params = _where(conn, name, quoted, dataset_ids=dataset_ids, filters=filters)

    sort = []
    if order_by:
        scope_where, scope_params = _where(conn, name, quoted, dataset_ids=dataset_ids,
                                           filters={k: v for k, v in (filters or {}).items() if k in address})
        unknown = [c for c in order_by
                   if c not in (*address, "id") and not _known(conn, quoted, scope_where, scope_params, c)]
        if unknown:
            raise StoreReadError(f"Cannot order by unknown column(s): {', '.join(unknown)}.")
        for i, column in enumerate(order_by):
            if column in (*address, "id"):
                sort.append(f"t.{quote(column)}")
            else:
                sort.append(_figure_sql(conn, f"_o{i}", as_text=False))
                params[f"_o{i}"] = column
    else:
        sort = [f"t.{quote(c)}" for c in _DEFAULT_ORDER[name]]

    total = None
    if count:
        total = int(conn.execute(text(f"SELECT count(*) FROM {quoted} AS t{where}"), params).scalar_one())

    selected = ", ".join(f"t.{quote(c)}" for c in address)
    rows = conn.execute(text(
        f"SELECT {selected}, t.{FIGURES_COL} FROM {quoted} AS t{where} "
        f"ORDER BY {', '.join(sort)} LIMIT :_limit OFFSET :_offset"
    ), {**params, "_limit": limit, "_offset": offset}).all()

    columns = list(address) + figure_names(conn, name, dataset_ids=dataset_ids, filters=filters)
    frame = unpack(name, rows).reindex(columns=columns)
    return {
        "layer": name,
        "total": total,
        "limit": limit,
        "offset": offset,
        "returned": int(frame.shape[0]),
        "columns": columns,
        "rows": frame.astype(object).where(pd.notnull(frame), None).to_dict(orient="records"),
    }


# ---- parity --------------------------------------------------------------------------------

def _normalised(df: pd.DataFrame) -> pd.DataFrame:
    out = df.reset_index(drop=True).copy()
    for column in out.columns:
        series = out[column]
        if column in _NUMBER_ADDRESS:
            out[column] = pd.to_numeric(series, errors="coerce")
        elif pd.api.types.is_numeric_dtype(series) and not pd.api.types.is_bool_dtype(series):
            out[column] = series.replace([math.inf, -math.inf], math.nan)  # JSON holds no inf
        elif column == "_ingested_at" or pd.api.types.is_datetime64_any_dtype(series):
            out[column] = series.map(lambda v: None if _missing(v) else _utc_clock(v).isoformat())
    return out.dropna(axis=1, how="all")  # empty everywhere = not stored


def _same(a: pd.Series, b: pd.Series) -> pd.Series:
    numeric = all(pd.api.types.is_numeric_dtype(s) and not pd.api.types.is_bool_dtype(s)
                  for s in (a, b))
    if numeric:
        a, b = a.astype("float64"), b.astype("float64")
        return (a == b) | (a.isna() & b.isna())
    a_missing, b_missing = a.map(_missing), b.map(_missing)
    return (a_missing & b_missing) | (~a_missing & ~b_missing & (a.astype(str) == b.astype(str)))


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
