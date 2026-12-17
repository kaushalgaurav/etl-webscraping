"""Merge with Website tables: join on district and year, not district alone.

Census describes a district once, so it joins on `unique_id`. HMIS and every
Website table describe a district once per year, so they join each other on
(`unique_id`, `year`): a Website value for 2019-2020 lands on that district's
2019-2020 HMIS rows, never on 2018-2019. The result has one shared `year`
column (HMIS's report_year, or the Website year where HMIS has no row).

Each Website table becomes columns named from its table name, so the same
table saved for several years fills the same columns on different rows.
Spec: docs/superpowers/specs/2026-11-05-website-warehouse-design.md §5.4.
"""
import functools
import hashlib
import re

import pandas as pd
from sqlalchemy.orm import Session

from app.helpers.dataframe import snake_case
from app.models import WebMaster, WebTable
from app.models.web_base import parse_key
from app.modules.merging import figure_kinds
from app.modules.merging.figure_kinds import WEB_KIND
from app.modules.web_warehouse import schema as web_schema, years
from app.modules.web_warehouse.family import TableFamily, UPLOAD, WEB

KEY = "unique_id"
YEAR = web_schema.YEAR_COL
MAX_NAME = figure_kinds.MAX_NAME


class WebMergeError(ValueError):
    """A Website table can't be merged as asked; the merge job reports the message."""


def _slug(name: str) -> str:
    """snake_case of the table name; a name with no Latin letters gets a stable hash."""
    return figure_kinds.slug(name)


def web_column(table_name: str, indicator: str) -> str:
    """`web_<table>_<indicator>`, cut to 63 characters with a hash keeping it unique."""
    return figure_kinds.table_column(WEB_KIND, table_name, indicator)


def merged_column(table_name: str, indicator: str) -> str:
    """The column a figure gets in the merged tables (dashboard_master, dashboard_state)."""
    return figure_kinds.merged_column(WEB_KIND, table_name, indicator)


def column_labels(db: Session, survey_id: int, columns) -> dict[str, str]:
    """Readable names for a survey's Website and uploaded columns: '<table> · <figure>',
    or the figure alone when it already carries the table's name. Only columns in `columns`."""
    wanted, labels = set(columns), {}
    for family in (WEB, UPLOAD):
        id_col = family.table_id(family.master)
        pairs = (db.query(family.table.id, family.table.name, family.master.indicator)
                 .join(family.master, id_col == family.table.id)
                 .filter(family.table.survey_id == survey_id).distinct().all())
        shown = _percent_headers(db, family, {table_id for table_id, _n, _i in pairs})
        for table_id, table_name, indicator in pairs:
            column = figure_kinds.merged_column(family.figures, table_name, indicator)
            if column in wanted:
                name = shown.get((table_id, indicator), indicator)
                same = table_name.strip().lower() in name.lower()
                labels[column] = name if same else f"{table_name} · {name}"
    return labels


def _percent_headers(db: Session, family: TableFamily, table_ids: set) -> dict[tuple, str]:
    """{(table id, indicator): header as written} for headers with a "%" sign. An indicator is
    the header in snake_case ("Coverage %" -> coverage), which drops the sign; without it in
    the label the figure isn't a percentage (no 0-100 limit, no over-100% warning, no "%").
    The stored indicator and merged column keep their names."""
    if not table_ids:
        return {}
    from sqlalchemy import func
    from app.modules.web_warehouse.service import indicator_names
    raw, id_col = family.raw, family.table_id(family.raw)
    found = (db.query(id_col, raw.column_name, func.min(raw.row_number), func.min(raw.id))
             .filter(id_col.in_(table_ids)).group_by(id_col, raw.column_name).all())
    headers: dict = {}
    for table_id, header, *_order in sorted(found, key=lambda r: (r[0], r[2], r[3])):
        headers.setdefault(table_id, []).append(header)
    out = {}
    for table_id, names in headers.items():
        if any("%" in h for h in names):
            for header, indicator in indicator_names(names).items():
                if "%" in header:
                    out[(table_id, indicator)] = header.strip()
    return out


def _as_key(series: pd.Series) -> pd.Series:
    return pd.to_numeric(series, errors="coerce").astype("Int64")


def has_live_feed(db: Session, survey_id: int, web_table_ids: list[str]) -> bool:
    keys = [k for k in (parse_key(i) for i in web_table_ids) if k]
    return bool(keys) and db.query(WebTable.id).filter(
        WebTable.survey_id == survey_id, WebTable.external_id.in_(keys),
        WebTable.kind == "feed").first() is not None


def load_table_frames(db: Session, survey_id: int, table_ids: list[str],
                      family: TableFamily) -> tuple[list[pd.DataFrame], pd.DataFrame]:
    """(one wide frame per table name keyed unique_id + year, the places they name)."""
    kind = family.figures
    noun = family.noun[0].upper() + family.noun[1:]
    id_col = family.table_id(family.master)
    groups: dict[str, list[tuple[object, list]]] = {}
    for table_id in table_ids:
        key = parse_key(table_id)
        table = db.query(family.table).filter(family.table.external_id == key).first() if key else None
        if table is None or table.survey_id != survey_id:
            raise WebMergeError(f"{noun} '{table_id}' is not part of survey {survey_id}.")
        rows = db.query(family.master).filter(id_col == table.id,
                                               family.master.level == "district").all()
        if not rows:
            if family.is_feed(table) and db.query(family.master.id).filter(
                    id_col == table.id).first() is not None:
                continue  # state-level only: it goes to dashboard_state, not here
            raise WebMergeError(
                f"{noun} '{table.name}' has no master rows; rebuild its master first.")
        groups.setdefault(_slug(table.name), []).append((table, rows))

    frames, places = [], []
    owner: dict[str, str] = {}  # dashboard column -> the table name filling it
    for members in groups.values():
        records = [{"table_id": t.id, "name": t.name, KEY: r.unique_id, YEAR: r.year,
                    "indicator": r.indicator, "value": r.value,
                    "state_name": r.state_name, "district_name": r.district_name,
                    "state_id": r.state_id, "district_id": r.district_id}
                   for t, rows in members for r in rows]
        long = pd.DataFrame(records)
        clash = long[long.duplicated([KEY, YEAR, "indicator"], keep=False)]
        if not clash.empty:
            first = clash.iloc[0]
            raise WebMergeError(
                f"Two ticked {family.noun}s are both called '{first['name']}' and both have "
                f"'{first['indicator']}' for {first[YEAR]}; rename one.")
        name = members[0][0].name
        wide = long.pivot(index=[KEY, YEAR], columns="indicator", values="value").reset_index()
        wide.columns.name = None
        wide = wide.rename(columns={
            c: figure_kinds.table_column(kind, name, c)
            for c in wide.columns if c not in (KEY, YEAR)
        })
        for column in wide.columns:
            if column in (KEY, YEAR):
                continue
            if column in owner:
                raise WebMergeError(f"{noun}s '{owner[column]}' and '{name}' would both fill "
                                    f"column '{column}'; rename one.")
            owner[column] = name
        wide[KEY] = _as_key(wide[KEY])
        frames.append(wide)
        places.append(long[[KEY, "state_name", "district_name", "state_id", "district_id"]])

    if not places:
        return [], pd.DataFrame(columns=[KEY, *kind.place_columns])
    place_frame = (pd.concat(places).drop_duplicates(KEY)
                   .rename(columns={"state_name": kind.state_name,
                                    "district_name": kind.district_name,
                                    "state_id": kind.state_id,
                                    "district_id": kind.district_id}))
    place_frame[KEY] = _as_key(place_frame[KEY])
    return frames, place_frame


def load_web_frames(db: Session, survey_id: int,
                    web_table_ids: list[str]) -> tuple[list[pd.DataFrame], pd.DataFrame]:
    return load_table_frames(db, survey_id, web_table_ids, WEB)


def _keyed(df: pd.DataFrame, name: str, report: list[str]) -> pd.DataFrame:
    """Rows with a district id. Rows without one are a source's own totals."""
    df = df.copy()
    df[KEY] = _as_key(df[KEY])
    blank = df[KEY].isna()
    if blank.any():
        report.append(f"Dropped rows with no '{KEY}' ({name}: {int(blank.sum()):,}) — unjoinable, "
                      "and typically a source's own subtotal of rows already present.")
    return df[~blank]


def _suffixed(df: pd.DataFrame, name: str) -> pd.DataFrame:
    return df.rename(columns={c: f"{c}__{name}" for c in df.columns if c != KEY})


def _year_kinds_note(timed: list[pd.DataFrame], has_hmis: bool) -> str | None:
    """Calendar (2019) and April–March (2019-2020) years never match on year: say so."""
    labels = (["HMIS"] if has_hmis else []) + [f"table {i}" for i in range(1, len(timed) + 1 - has_hmis)]
    by_kind: dict[str, list[str]] = {}
    for label, frame in zip(labels, timed):
        for kind in {years.year_kind(str(y)) for y in frame[YEAR].dropna().unique()} - {None}:
            by_kind.setdefault(kind, []).append(label)
    if len(by_kind) < 2:
        return None
    parts = [f"{', '.join(by_kind[k])} ({'2019' if k == 'calendar' else '2019-2020'})"
             for k in ("calendar", "financial") if k in by_kind]
    return ("Years written two ways (2019 and 2019-2020) were not joined on year: "
            + " and ".join(parts) + ".")


def join_with_web(census: pd.DataFrame | None, hmis: pd.DataFrame | None,
                  web: list[pd.DataFrame],
                  places: pd.DataFrame | list[pd.DataFrame] | None = None,
                  uploads: list[pd.DataFrame] | None = None) -> tuple[pd.DataFrame, list[str]]:
    """Year-varying sources joined on (unique_id, year), then Census on unique_id."""
    report: list[str] = []
    timed: list[pd.DataFrame] = []
    uploads = uploads or []
    if hmis is not None:
        h = _keyed(hmis, "hmis", report)
        year = h["report_year"].astype(object)
        h = _suffixed(h, "hmis")
        h[YEAR] = year
        timed.append(h)
    timed += [_keyed(frame, "website", report) for frame in web]
    timed += [_keyed(frame, "upload", report) for frame in uploads]

    note = _year_kinds_note(timed, hmis is not None)
    if note:
        report.append(note)
    merged = functools.reduce(
        lambda left, right: pd.merge(left, right, on=[KEY, YEAR], how="outer"), timed)
    if census is not None:
        merged = pd.merge(merged, _suffixed(_keyed(census, "census", report), "census"),
                          on=KEY, how="outer")
    place_list = places if isinstance(places, list) else ([places] if places is not None else [])
    for place_frame in place_list:
        if place_frame is not None and not place_frame.empty:
            merged = merged.merge(place_frame, on=KEY, how="left")
    merged = merged[[KEY, YEAR] + [c for c in merged.columns if c not in (KEY, YEAR)]]
    sources = (["census"] if census is not None else []) + (["hmis"] if hmis is not None else [])
    table_counts = [f"{len(web)} Website table name(s)", f"{len(uploads)} uploaded table name(s)"]
    report.append(f"Joined {', '.join(sources + table_counts)} on "
                  f"'{KEY}' (+ '{YEAR}' for HMIS, Website and uploads) -> {merged.shape[0]:,} rows, "
                  f"{merged.shape[1]:,} columns.")
    return merged.reset_index(drop=True), report

