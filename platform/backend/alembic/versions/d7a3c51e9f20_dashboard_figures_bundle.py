"""dashboard_master / dashboard_state: figures in one bundle column, data moved and checked

Revision ID: d7a3c51e9f20
Revises: a1476127a2c0
Create Date: 2026-12-11 18:00:00

Hand-written (Alembic's autogenerate ignores dashboard_* tables).

Both tables are shared by every survey and used to get one column per figure, so they ran
towards Postgres's 1,600-column limit. The new shape is fixed: address columns + `figures`, the
row's values as {name: value} (JSONB on Postgres), empty values left out.

Upgrade moves the data itself, so nothing else has to be run on a server:
  1. checks every district / state id in the old tables is a number (nothing is touched if not);
  2. renames each old table to <table>_wide_old and creates the new one;
  3. copies survey by survey, reads each survey back and compares it with the old rows;
  4. drops the old tables once every survey matched. Rows with no survey_id (no screen can show
     them) are kept aside in <table>_unsurveyed rather than dropped.
Any problem raises and, inside Alembic's one transaction, leaves the database as it was.
Downgrade rebuilds the wide tables from the bundle the same way.

Each survey reads only the old columns it fills (the shared tables are up to ~1,500 columns
wide; reading them all took GBs). The renamed table stays locked until the end: stop the app
(or at least its job workers) while this runs.

The packing rules are written out here on purpose rather than imported from
app/modules/merging/store.py: a migration must keep doing what it did when it was written.
"""
import json
import math
from typing import Sequence, Union

import pandas as pd
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = 'd7a3c51e9f20'
down_revision: Union[str, Sequence[str], None] = 'a1476127a2c0'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

BIGINT_ID = sa.BigInteger().with_variant(sa.Integer(), "sqlite")
FIGURES = "figures"
ADDRESS = {
    "dashboard_master": ("survey_id", "_dataset_id", "_ingested_at", "unique_id", "year"),
    "dashboard_state": ("survey_id", "_dataset_id", "_ingested_at", "state_id", "state_name", "year"),
}
NUMBER_IDS = ("unique_id", "state_id")
# Postgres's 1,600 columns, less room for the address columns.
MAX_WIDE_FIGURES = 1590
BATCH = 1000


# ---- shapes --------------------------------------------------------------------------------

def _address_columns(name: str) -> list[sa.Column]:
    place = ([sa.Column("unique_id", sa.Float())] if name == "dashboard_master"
             else [sa.Column("state_id", sa.Float()), sa.Column("state_name", sa.Text())])
    return [
        sa.Column("survey_id", sa.BigInteger(), nullable=False),
        sa.Column("_dataset_id", sa.Text()),
        sa.Column("_ingested_at", sa.DateTime()),
        *place,
        sa.Column("year", sa.Text()),
    ]


def _bundle_table(name: str) -> sa.Table:
    return sa.Table(
        name, sa.MetaData(),
        sa.Column("id", BIGINT_ID, primary_key=True, autoincrement=True),
        *_address_columns(name),
        sa.Column(FIGURES, sa.JSON().with_variant(JSONB(), "postgresql"), nullable=False),
        sa.Index(f"ix_{name}_bundle_survey_id", "survey_id"),
        sa.Index(f"ix_{name}_bundle_dataset_id", "_dataset_id"),
        sqlite_autoincrement=True,  # ids never reused, as on Postgres
    )


def _wide_table(name: str, kinds: dict[str, str]) -> sa.Table:
    types = {"number": sa.Float(), "bool": sa.Boolean(), "text": sa.Text()}
    address = [c for c in _address_columns(name)]
    address[0] = sa.Column("survey_id", sa.BigInteger())
    return sa.Table(name, sa.MetaData(), *address,
                    *[sa.Column(figure, types[kind]) for figure, kind in kinds.items()])


# ---- values (the same rules as app/modules/merging/store.py on 2026-12-11) ------------------

_SKIP = object()


def _missing(value) -> bool:
    try:
        return bool(pd.isna(value))
    except (TypeError, ValueError):
        return False


def _kind(series: pd.Series) -> str:
    kind = pd.api.types.infer_dtype(series, skipna=True)
    if kind in ("floating", "integer", "mixed-integer-float", "decimal"):
        return "number"
    if kind == "boolean":
        return "bool"
    if kind in ("datetime64", "datetime", "date"):
        return "date"
    return "text"


def _utc_clock(value) -> pd.Timestamp:
    stamp = pd.Timestamp(value)
    return stamp.tz_convert("UTC").tz_localize(None) if stamp.tzinfo is not None else stamp


def _json_value(value, kind: str):
    if _missing(value):
        return _SKIP
    if kind == "number":
        number = float(value)
        return number if math.isfinite(number) else _SKIP
    if kind == "bool":
        return bool(value)
    if kind == "date":
        return _utc_clock(value).isoformat()
    return str(value)


def _address_value(column: str, value):
    if _missing(value):
        return None
    if column == "survey_id":
        return int(value)
    if column in NUMBER_IDS:
        return float(value)
    if column == "_ingested_at":
        return _utc_clock(value).to_pydatetime()
    if isinstance(value, float) and value.is_integer():
        return str(int(value))  # a year column held as numbers: "2019", never "2019.0"
    return str(value)


def _pack(name: str, df: pd.DataFrame) -> list[dict]:
    address = ADDRESS[name]
    packed = {c: [_json_value(v, _kind(df[c])) for v in df[c].tolist()]
              for c in df.columns if c not in address}
    heads = {c: [_address_value(c, v) for v in df[c].tolist()] if c in df.columns else [None] * len(df)
             for c in address}
    rows = []
    for i in range(len(df)):
        row = {c: heads[c][i] for c in address}
        row[FIGURES] = {c: values[i] for c, values in packed.items() if values[i] is not _SKIP}
        rows.append(row)
    return rows


def _bundle(value) -> dict:
    if value is None:
        return {}
    while isinstance(value, str):
        value = json.loads(value)
    return value


def _unpack(name: str, rows) -> pd.DataFrame:
    address = list(ADDRESS[name])
    if not rows:
        return pd.DataFrame(columns=address)
    heads = pd.DataFrame([tuple(r[:-1]) for r in rows], columns=address)
    figures = pd.DataFrame.from_records([_bundle(r[-1]) for r in rows])
    for column in figures.columns:
        series = figures[column]
        if pd.api.types.is_numeric_dtype(series) and not pd.api.types.is_bool_dtype(series):
            figures[column] = series.astype("float64")
        else:
            figures[column] = series.astype(object).where(series.notna(), None)
    return pd.concat([heads, figures], axis=1)


def _normalised(df: pd.DataFrame) -> pd.DataFrame:
    out = df.reset_index(drop=True).copy()
    for column in out.columns:
        series = out[column]
        if column in NUMBER_IDS:
            out[column] = pd.to_numeric(series, errors="coerce")
        elif column == "year":  # stored as text: 2019.0 -> "2019"
            out[column] = series.map(lambda v: None if _missing(v) else _address_value("year", v))
        elif pd.api.types.is_numeric_dtype(series) and not pd.api.types.is_bool_dtype(series):
            out[column] = series.replace([math.inf, -math.inf], math.nan)  # stored as empty
        elif column == "_ingested_at" or pd.api.types.is_datetime64_any_dtype(series):
            out[column] = series.map(lambda v: None if _missing(v) else _utc_clock(v).isoformat())
    return out.dropna(axis=1, how="all")  # empty everywhere = not stored


def _same(a: pd.Series, b: pd.Series) -> pd.Series:
    if all(pd.api.types.is_numeric_dtype(s) and not pd.api.types.is_bool_dtype(s) for s in (a, b)):
        a, b = a.astype("float64"), b.astype("float64")
        return (a == b) | (a.isna() & b.isna())
    a_missing, b_missing = a.map(_missing), b.map(_missing)
    return (a_missing & b_missing) | (~a_missing & ~b_missing & (a.astype(str) == b.astype(str)))


def _compare(old: pd.DataFrame, new: pd.DataFrame) -> list[str]:
    old, new = _normalised(old), _normalised(new)
    problems = []
    missing = sorted(set(old.columns) - set(new.columns))
    extra = sorted(set(new.columns) - set(old.columns))
    if missing:
        problems.append(f"missing column(s): {', '.join(missing[:10])}")
    if extra:
        problems.append(f"unexpected column(s): {', '.join(extra[:10])}")
    if len(old) != len(new):
        return problems + [f"{len(old)} row(s) before, {len(new)} after"]
    for column in sorted(set(old.columns) & set(new.columns)):
        same = _same(old[column], new[column])
        if not same.all():
            i = int((~same).idxmax())
            problems.append(f"{column}: {int((~same).sum())} value(s) differ, first at row {i}: "
                            f"{old[column][i]!r} vs {new[column][i]!r}")
    return problems


# ---- helpers -------------------------------------------------------------------------------

def _q(bind, name: str) -> str:
    return bind.dialect.identifier_preparer.quote(name)


def _columns(bind, name: str) -> set[str]:
    return {c["name"] for c in sa.inspect(bind).get_columns(name)}


def _has(bind, name: str) -> bool:
    return sa.inspect(bind).has_table(name)


def _surveys(bind, table: str) -> list[int]:
    rows = bind.execute(sa.text(f"SELECT DISTINCT survey_id FROM {_q(bind, table)} "
                                "WHERE survey_id IS NOT NULL ORDER BY 1"))
    return [r[0] for r in rows]


def _survey_frame(bind, table: str, survey_id) -> pd.DataFrame:
    return pd.read_sql_query(sa.text(f"SELECT * FROM {_q(bind, table)} WHERE survey_id = :s"),
                             bind, params={"s": survey_id})


COUNT_BATCH = 500  # columns counted per query (Postgres allows ~1,600 result columns)


def _filled_frame(bind, name: str, table: str, survey_id) -> pd.DataFrame:
    """The survey's rows of a wide table with only the columns it fills (plus the address)."""
    address = set(ADDRESS[name])
    others = [c for c in sorted(_columns(bind, table)) if c not in address]
    filled = []
    for start in range(0, len(others), COUNT_BATCH):
        part = others[start:start + COUNT_BATCH]
        counts = bind.execute(sa.text(
            f"SELECT {', '.join(f'count({_q(bind, c)})' for c in part)} FROM {_q(bind, table)} "
            "WHERE survey_id = :s"), {"s": survey_id}).one()
        filled += [c for c, n in zip(part, counts) if n]
    present = [c for c in ADDRESS[name] if c in _columns(bind, table)]
    columns = ", ".join(_q(bind, c) for c in present + filled)
    return pd.read_sql_query(sa.text(f"SELECT {columns} FROM {_q(bind, table)} WHERE survey_id = :s"),
                             bind, params={"s": survey_id})


def _refuse(message: str):
    raise RuntimeError(f"{message}. Nothing was changed.")


def _check_ids(bind, name: str) -> None:
    """Every district / state id must be a number before anything moves."""
    for column in NUMBER_IDS:
        if column not in _columns(bind, name):
            continue
        values = [r[0] for r in bind.execute(sa.text(
            f"SELECT DISTINCT {_q(bind, column)} FROM {_q(bind, name)} "
            f"WHERE {_q(bind, column)} IS NOT NULL"))]
        bad = []
        for value in values:
            try:
                float(value)
            except (TypeError, ValueError):
                bad.append(value)
        if bad:
            _refuse(f"{name}: {column} values that aren't numbers: {bad[:5]}")


# ---- upgrade -------------------------------------------------------------------------------

def _is_wide(bind, name: str) -> bool:
    return _has(bind, name) and FIGURES not in _columns(bind, name)


def _move_to_bundle(bind, name: str) -> None:
    old = f"{name}_wide_old"
    op.rename_table(name, old)
    table = _bundle_table(name)
    table.create(bind)
    skipped = bind.execute(sa.text(f"SELECT count(*) FROM {_q(bind, old)} WHERE survey_id IS NULL")).scalar()
    if skipped:
        print(f"{name}: {skipped:,} row(s) with no survey_id not copied (no screen can show them); "
              f"kept in {name}_unsurveyed.")
    for survey_id in _surveys(bind, old):
        frame = _filled_frame(bind, name, old, survey_id)
        for column in NUMBER_IDS:
            if column in frame.columns:
                frame[column] = pd.to_numeric(frame[column])
        rows = _pack(name, frame)
        for start in range(0, len(rows), BATCH):
            bind.execute(table.insert(), rows[start:start + BATCH])
        back = bind.execute(
            sa.select(*[table.c[c] for c in ADDRESS[name]], table.c[FIGURES])
            .where(table.c.survey_id == int(survey_id)).order_by(table.c.id)).all()
        problems = _compare(frame, _unpack(name, back))
        if problems:
            _refuse(f"{name} survey {survey_id}: {'; '.join(problems)}")
        figures = len({k for row in rows for k in row[FIGURES]})
        print(f"{name} survey {survey_id}: {len(frame):,} rows, {figures:,} figures copied, check ok")
    if skipped:
        bind.execute(sa.text(f"DELETE FROM {_q(bind, old)} WHERE survey_id IS NOT NULL"))
        op.rename_table(old, f"{name}_unsurveyed")
    else:
        op.drop_table(old)


def upgrade() -> None:
    bind = op.get_bind()
    wide = [name for name in ADDRESS if _is_wide(bind, name)]
    for name in wide:
        _check_ids(bind, name)
    for name in ADDRESS:
        if name in wide:
            _move_to_bundle(bind, name)
        elif not _has(bind, name):
            _bundle_table(name).create(bind)


# ---- downgrade -----------------------------------------------------------------------------

def _wide_kind(series: pd.Series) -> str:
    values = series.dropna()
    if values.empty or all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in values):
        return "number"
    if all(isinstance(v, bool) for v in values):
        return "bool"
    return "text"


def _move_to_wide(bind, name: str) -> None:
    bundle = f"{name}_bundle_old"
    op.rename_table(name, bundle)
    source = _bundle_table(name)
    source.name = bundle
    select = sa.select(*[source.c[c] for c in ADDRESS[name]], source.c[FIGURES])

    def survey_frame(s):
        return _unpack(name, bind.execute(select.where(source.c.survey_id == int(s))
                                          .order_by(source.c.id)).all())

    surveys = _surveys(bind, bundle)
    kinds: dict[str, str] = {}
    for s in surveys:  # first pass: column kinds, one survey in memory at a time
        frame = survey_frame(s)
        for column in frame.columns:
            if column not in ADDRESS[name]:
                kind = _wide_kind(frame[column])
                kinds[column] = kind if kinds.get(column, kind) == kind else "text"
    if len(kinds) > MAX_WIDE_FIGURES:
        _refuse(f"{name}: too many figures to go back to the wide table ({len(kinds):,}); "
                "re-merge fewer surveys first")
    table = _wide_table(name, kinds)
    table.create(bind)
    for survey_id in surveys:  # second pass: write
        frame = survey_frame(survey_id)
        for column, kind in kinds.items():
            if column in frame.columns and kind == "text":
                frame[column] = frame[column].map(lambda v: None if _missing(v) else str(v))
        records = frame.astype(object).where(pd.notnull(frame), None).to_dict(orient="records")
        for start in range(0, len(records), BATCH):
            bind.execute(table.insert(), records[start:start + BATCH])
        problems = _compare(frame, _survey_frame(bind, name, survey_id))
        if problems:
            _refuse(f"{name} survey {survey_id}: {'; '.join(problems)}")
    op.drop_table(bundle)


def downgrade() -> None:
    bind = op.get_bind()
    for name in ADDRESS:
        if _has(bind, name) and FIGURES in _columns(bind, name):
            _move_to_wide(bind, name)
