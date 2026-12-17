"""The Website warehouse: web_raw -> web_clean -> web_master, one saved table at a time.

Exposes the same functions as census_warehouse.service / hmis_warehouse.service
(summary, build_clean, build_master, export_layer), so the generic
/warehouse/{connector} router serves it as connector `web`.

Each Website table has its own columns, so values are stored one per row.
Clean rebuilds a table in its original shape, runs the same cleaning
operations the Clean pop-up offers, then matches every place to the district
master (scoped to the state) and turns each cell back into one row.
Spec: docs/superpowers/specs/2026-11-05-website-warehouse-design.md §5.2-5.3.

The table logic takes a `family` (web_warehouse/family.py, default Website), so uploaded
tables (upload_*) are rebuilt, cleaned, mastered and listed by this same code. Live-feed
branches run only for the Website family.
"""
import uuid
from collections import Counter
from pathlib import Path

import pandas as pd
from sqlalchemy import and_, func, select
from sqlalchemy.orm import Session

from app.constants import district_crosswalk
from app.core.config import EXPORTS_DIR
from app.helpers.dataframe import snake_case
from app.models import Dataset, WebClean, WebMaster, WebRaw, WebTable
from app.models.web_base import bulk_insert, parse_key
from app.modules.cleaning import quality
from app.modules.cleaning import service as cleaning
from app.modules.scraping.scoring import parse_number
from app.modules.web_warehouse import unmatched
from app.modules.web_warehouse.family import WEB, TableFamily
from app.modules.web_warehouse.years import read_year

LIST_LIMIT = 20
# Applied here rather than by clean_dataframe: the rebuilt table carries
# `row_number`, which makes every row unique and never empty.
ROW_OPERATIONS = ("drop_duplicates", "drop_empty_rows")
# Reserved names in the rebuilt table. Value columns become v0..vN, so no
# header can collide with these, standardize_columns leaves them alone, and
# standardize_states sees `state`.
ROW, DISTRICT, STATE, YEAR = "row_number", "district", "state", "year"
ROW_SPLIT = 10**9
REBUILD_BATCH = 10_000   # raw rows read at a time
CLEAN_BATCH = 10_000     # clean rows written at a time


def select_tables(db: Session, survey_id: int | None, table: str | None,
                  family: TableFamily = WEB) -> list:
    model = family.table
    query = db.query(model)
    if survey_id is not None:
        query = query.filter(model.survey_id == survey_id)
    if table is not None:
        query = query.filter(model.external_id == parse_key(table)) if parse_key(table) \
            else query.filter(False)
    found = query.order_by(model.id).all()
    if not found:
        noun = family.noun
        if table is not None:
            raise ValueError(f"{noun[0].upper()}{noun[1:]} '{table}' not found.")
        raise ValueError(f"No {noun}s found." if survey_id is None
                         else f"No {noun}s found for survey {survey_id}.")
    return found


def select_tables_or_none(db: Session, survey_id: int | None, table: str,
                          family: TableFamily = WEB):
    """The one table `table` of the family (of `survey_id` when given), or None."""
    try:
        return select_tables(db, survey_id, table, family)[0]
    except ValueError:
        return None


# A Website table's own total rows. Not districts: matching them would fail
# (or worse, hit a district of the same name), and merging them would count
# their districts twice.
TOTAL_ROWS = {"total", "grand total", "state total", "all india", "india", "overall", "sub total",
              "subtotal"}


def is_total_row(name: str) -> bool:
    text = " ".join(str(name).lower().replace(":", " ").split())
    return district_crosswalk.is_summary_row(name) or text in TOTAL_ROWS \
        or text.startswith(("total ", "grand total"))


def _blank(value) -> bool:
    return value is None or (isinstance(value, float) and pd.isna(value)) or str(value).strip() == ""


def indicator_names(headers: list[str]) -> dict[str, str]:
    """Header -> snake_case indicator, unique within the table (total, total_2).

    The suffix keeps counting until the name is free, so "Total %", "Total"
    and "Total 2" can't end up sharing total_2.
    """
    taken: set[str] = set()
    out = {}
    for header in headers:
        base = name = snake_case(header)
        n = 1
        while name in taken:
            n += 1
            name = f"{base}_{n}"
        taken.add(name)
        out[header] = name
    return out


def _rebuild(db: Session, table, family: TableFamily = WEB
             ) -> tuple[pd.DataFrame, dict[str, str], dict, list[str]]:
    """The table in its original shape: (frame, {vK: header}, {(row, header): raw id},
    places with a repeated indicator).

    A long table (one source row per place per indicator) is folded to one row
    per place and year, its indicators side by side, numbered by the place's
    first source row. Otherwise each place would look repeated once per
    indicator. Two values for one place, year and indicator (Total and Rural
    rows, say) can't both be kept: the last wins and the place is reported.
    """
    raw = family.raw
    # Plain rows read in batches, never one ORM object per cell: an uploaded table may hold up to
    # PLATFORM_UPLOAD_MAX_CELLS cells, and ORM objects took ~2 KB each (review 2026-12-16).
    raws = db.execute(
        select(raw.id, raw.row_number, raw.column_name, raw.place_text, raw.state_text,
               raw.year_text, raw.value_text)
        .where(family.table_id(raw) == table.id).order_by(raw.row_number, raw.id)
        .execution_options(yield_per=REBUILD_BATCH))
    slot: dict[str, str] = {}  # header -> vK, in the order headers first appear
    rows: dict = {}
    used_rows: set[int] = set()
    raw_ids = {}
    repeated: list[str] = []
    for r in raws:
        if r.column_name not in slot:
            slot[r.column_name] = f"v{len(slot)}"
        key = ((r.place_text, r.state_text, r.year_text) if table.indicator_column
               else (r.row_number, r.year_text))
        row = rows.get(key)
        if row is None:
            number = r.row_number
            while number in used_rows:  # one source row with a value per year: a number each
                number += ROW_SPLIT
            used_rows.add(number)
            row = rows[key] = {ROW: number}
        if table.place_column:
            row[DISTRICT] = r.place_text
        if table.state_column:
            row[STATE] = r.state_text
        if table.year_column:
            row[YEAR] = r.year_text
        if table.indicator_column and slot[r.column_name] in row and r.place_text not in repeated:
            repeated.append(r.place_text)
        row[slot[r.column_name]] = r.value_text
        raw_ids[(row[ROW], r.column_name)] = r.id
    columns = [ROW] + [c for c, on in ((DISTRICT, table.place_column), (STATE, table.state_column),
                                       (YEAR, table.year_column)) if on] + list(slot.values())
    frame = pd.DataFrame(list(rows.values()), columns=columns)
    return frame, {v: h for h, v in slot.items()}, raw_ids, repeated


YEAR_MARK = "year|"


def _clean_frame(frame: pd.DataFrame, operations: list[str]) -> pd.DataFrame:
    rest = [op for op in operations if op not in ROW_OPERATIONS]
    # A year is a label, not a number: marked so number parsing can't turn 2000 into 2000.0
    # (unreadable as a year) or blank a part year like "2024 (till April)". Placeholders ("-",
    # "NA") stay unmarked, so normalize_nulls still empties them.
    marked = YEAR in frame.columns
    if marked:
        frame = frame.assign(**{YEAR: frame[YEAR].map(
            lambda v: v if _blank(v) or str(v).strip().lower() in cleaning.NULL_LIKE
            else f"{YEAR_MARK}{str(v).strip()}")})
    if rest:  # an empty list would make clean_dataframe apply its defaults
        frame, _notes = cleaning.clean_dataframe(frame, rest)
    if marked:
        frame = frame.assign(**{YEAR: frame[YEAR].map(
            lambda v: v[len(YEAR_MARK):] if isinstance(v, str) and v.startswith(YEAR_MARK) else v)})
    content = [c for c in frame.columns if c != ROW]
    if "drop_empty_rows" in operations and content:
        frame = frame.dropna(how="all", subset=content)
    if "drop_duplicates" in operations and content:
        frame = frame.drop_duplicates(subset=content)
    return frame


def _check_operations(operations: list[str]) -> None:
    unknown = [op for op in operations if op not in cleaning.OPERATIONS]
    if unknown:
        raise ValueError(f"Unknown cleaning operation(s): {', '.join(unknown)}. "
                         f"Available: {', '.join(cleaning.OPERATIONS)}")


def _feed_frame(raws: list[WebRaw], value) -> pd.DataFrame:
    """A feed's rows as a frame for the Clean score: the place (a state row's
    place is its state), the figure, the moment and the value."""
    return pd.DataFrame(
        [{"state": r.place_text if r.level == "state" else r.state_text,
          "district": None if r.level == "state" else r.place_text,
          "indicator": r.column_name, "as_of": r.as_of, "value": value(r.value_text)}
         for r in raws], columns=["state", "district", "indicator", "as_of", "value"])


def _feed_places(df: pd.DataFrame) -> dict:
    return quality.district_places(df, "state", "district")


def _clean_feed_table(db: Session, table: WebTable) -> tuple[int, dict | None]:
    """A live feed's raw rows are already one value each, with their level, place,
    state and moment; cleaning matches the place at its level (states by name,
    districts within their state) and parses the value. The Clean pop-up's
    operations don't apply (there is no table shape to tidy).

    Returns (rows written, Clean score of the new rows, None when nothing was new)."""
    # Snapshots only ever get added, so only rows newer than the last cleaned one
    # are read: each refresh costs one snapshot, not the whole history.
    done = (db.query(func.max(WebClean.raw_id))
            .filter(WebClean.web_table_id == table.id).scalar())
    q = db.query(WebRaw).filter(WebRaw.web_table_id == table.id)
    if done is not None:
        q = q.filter(WebRaw.id > done)
    raws = q.order_by(WebRaw.id).all()
    out: list[dict] = []
    places: dict[str, bool] = {}
    for r in raws:
        if r.level == "state":
            hit = district_crosswalk.lookup_state(r.place_text or "")
            geo = {"state_name": hit["state"] if hit else r.place_text,
                   "state_id": hit["state_id"] if hit else None,
                   "district_name": None, "district_id": None, "unique_id": None}
        else:
            hit = (district_crosswalk.lookup_district(r.state_text, r.place_text)
                   if (r.state_text and r.place_text) else None)
            geo = {"state_name": hit["state"] if hit else r.state_text,
                   "state_id": hit["state_id"] if hit else None,
                   "district_name": hit["district"] if hit else r.place_text,
                   "district_id": hit["district_id"] if hit else None,
                   "unique_id": hit["unique_id"] if hit else None}
        places[r.place_text] = places.get(r.place_text, False) or hit is not None
        out.append({"survey_id": table.survey_id, "web_table_id": table.id, "raw_id": r.id,
                    **geo, "matched": hit is not None, "year": r.year_text,
                    "indicator": r.column_name, "value": parse_number(r.value_text),
                    "level": r.level, "as_of": r.as_of})
    if out:
        bulk_insert(db.connection(), WebClean, out)
    table.status = "cleaned"
    if not out and table.match_summary:  # nothing new: keep the last summary (and score)
        db.commit()
        return 0, None
    table.match_summary = {
        "matched": sum(places.values()), "total": len(places),
        "unmatched": [name for name, ok in places.items() if not ok][:LIST_LIMIT],
        "year_unrecognised": [], "duplicate_places": [],
        **unmatched.carried(table)}
    db.commit()
    if not raws:
        return len(out), None
    score = quality.score(quality.measure(_feed_frame(raws, lambda v: v), _feed_places),
                          quality.measure(_feed_frame(raws, parse_number), _feed_places))
    quality.record(db, "web", table.survey_id, score, web_table_id=table.id)
    return len(out), score


def _as_number(value):
    """The value as web_clean stores it when it is a number; other text unchanged."""
    number = parse_number(value)
    return value if number is None else number


def _table_places(table) -> quality.PlaceFinder:
    """A saved table's places for the Clean score: its district column, in the
    state column's state or the table's state; total rows aren't places."""
    return lambda df: quality.district_places(
        df, STATE if table.state_column else None, DISTRICT, default_state=table.state_name,
        state_rows=False, skip=is_total_row)


def _clean_table(db: Session, table, operations: list[str],
                 family: TableFamily = WEB) -> tuple[int, dict | None]:
    """Returns (rows written to the clean layer, Clean score)."""
    if family.is_feed(table):
        return _clean_feed_table(db, table)
    frame, slots, raw_ids, repeated = _rebuild(db, table, family)
    indicators = indicator_names(list(slots.values()))
    find_places = _table_places(table)
    before = quality.measure(frame.drop(columns=[ROW]), find_places)
    frame = _clean_frame(frame, operations)

    # Written in batches as they're made (the old clean rows go first, in the same transaction).
    db.query(family.clean).filter(family.table_id(family.clean) == table.id).delete(
        synchronize_session=False)
    out: list[dict] = []
    written = 0

    def flush():
        nonlocal out, written
        if out:
            bulk_insert(db.connection(), family.clean, out)
            written += len(out)
            out = []

    places: dict[str, bool] = {}  # distinct place name -> matched
    unrecognised: list[str] = []
    seen_rows: Counter = Counter()
    for record in frame.to_dict(orient="records"):
        district = None if _blank(record.get(DISTRICT)) else str(record[DISTRICT]).strip()
        if district and is_total_row(district):
            continue
        state = None if _blank(record.get(STATE)) else str(record[STATE]).strip()
        state = state or table.state_name
        if table.year:
            year = table.year
        else:
            year = read_year(record.get(YEAR))
            text = record.get(YEAR)
            if year is None and not _blank(text) and str(text) not in unrecognised:
                unrecognised.append(str(text))
        hit = district_crosswalk.lookup_district(state, district) if (state and district) else None
        if district:
            places[district] = places.get(district, False) or hit is not None
        if hit:
            seen_rows[(hit["unique_id"], year, hit["district"])] += 1
        row_number = int(record[ROW])
        geo = {
            "state_name": hit["state"] if hit else state,
            "state_id": hit["state_id"] if hit else None,
            "district_name": hit["district"] if hit else district,
            "district_id": hit["district_id"] if hit else None,
            "unique_id": hit["unique_id"] if hit else None,
            "matched": hit is not None,
        }
        for slot, header in slots.items():
            if slot not in frame.columns:  # dropped by drop_empty_columns
                continue
            raw_id = raw_ids.get((row_number, header))
            if raw_id is None:  # a long table's place without this indicator
                continue
            out.append({"survey_id": table.survey_id, family.id_column: table.id,
                        "raw_id": raw_id, **geo, "year": year,
                        "indicator": indicators[header], "value": parse_number(record.get(slot))})
        if len(out) >= CLEAN_BATCH:
            flush()
    flush()

    duplicates = list(dict.fromkeys(
        [name for (_u, _y, name), n in seen_rows.items() if n > 1] + [p for p in repeated if p]))
    # After = what web_clean holds: total rows gone, number values parsed (text stays text,
    # so a column of names isn't scored as emptied).
    stored = frame.drop(columns=[ROW])
    if DISTRICT in stored.columns:
        stored = stored[~stored[DISTRICT].map(lambda d: not _blank(d) and is_total_row(str(d).strip()))]
    stored = stored.assign(**{c: stored[c].map(_as_number) for c in stored.columns if c in slots})
    after = quality.measure(stored, find_places)
    table.status = "cleaned"
    table.match_summary = {
        "matched": sum(places.values()),
        "total": len(places),
        "unmatched": [name for name, ok in places.items() if not ok][:LIST_LIMIT],
        "year_unrecognised": unrecognised[:LIST_LIMIT],
        "duplicate_places": duplicates[:LIST_LIMIT],
        **unmatched.carried(table),
    }
    db.commit()
    score = quality.score(before, after)
    quality.record(db, family.connector, table.survey_id, score, **{family.id_column: table.id})
    return written, score


def build_clean(db: Session, operations: list[str] | None = None, survey_id: int | None = None,
                table: str | None = None, family: TableFamily = WEB) -> dict:
    """raw -> clean for the survey's tables of the family, or just `table`."""
    ops = list(operations or cleaning.WAREHOUSE_OPERATIONS)
    _check_operations(ops)
    results = []
    for saved in select_tables(db, survey_id, table, family):
        rows, score = _clean_table(db, saved, ops, family)
        results.append({family.id_column: saved.key, "name": saved.name, "rows": rows,
                        "match_summary": saved.match_summary, "quality": score})
    return {"table": family.schema.CLEAN, "survey_id": survey_id, "rows": sum(r["rows"] for r in results),
            "tables": results}



# Master ----------------------------------------------------------------------
def _feed_master_rows(db: Session, table: WebTable) -> list[dict]:
    """Per place (state or district) + financial year + indicator, the latest
    snapshot within that year."""
    usable = (WebClean.web_table_id == table.id, WebClean.matched.is_(True),
              WebClean.year.is_not(None), WebClean.value.is_not(None))
    uid, sid = func.coalesce(WebClean.unique_id, -1), func.coalesce(WebClean.state_id, -1)
    newest = (select(WebClean.level.label("level"), uid.label("uid"), sid.label("sid"),
                     WebClean.year.label("year"), WebClean.indicator.label("indicator"),
                     func.max(WebClean.as_of).label("as_of"))
              .where(*usable)
              .group_by(WebClean.level, uid, sid, WebClean.year, WebClean.indicator).subquery())
    rows = (db.query(WebClean, WebRaw.place_text)
            .outerjoin(WebRaw, WebRaw.id == WebClean.raw_id)
            .join(newest, and_(WebClean.level == newest.c.level, uid == newest.c.uid,
                               sid == newest.c.sid, WebClean.year == newest.c.year,
                               WebClean.indicator == newest.c.indicator,
                               WebClean.as_of == newest.c.as_of))
            .filter(*usable).order_by(WebClean.id).all())
    parts: dict[tuple, list] = {}
    for c, place in rows:
        place_key = f"s:{c.state_id}" if c.level == "state" else f"d:{c.unique_id}"
        parts.setdefault((place_key, c.year, c.indicator), []).append((c, place))
    kinds = {str(m.get("name")): m.get("kind") for m in (table.indicator_meta or {}).values()
             if isinstance(m, dict)}
    out = []
    for (place_key, _year, indicator), found in parts.items():
        c, value = found[-1][0], found[-1][0].value
        if len(found) > 1 and c.level == "district":
            value = _parts_value(found, kinds.get(indicator))
            if value is None:
                continue
        out.append({
            "survey_id": table.survey_id, "web_table_id": table.id,
            "state_name": c.state_name, "state_id": c.state_id,
            "district_name": c.district_name, "district_id": c.district_id,
            "unique_id": c.unique_id, "year": c.year, "indicator": c.indicator,
            "value": value, "place_key": place_key, "level": c.level, "as_of": c.as_of})
    return out


def _same_name(a: str | None, b: str | None) -> bool:
    return " ".join((a or "").lower().split()) == " ".join((b or "").lower().split())


def _parts_value(found: list, kind: str | None) -> float | None:
    """One snapshot's places that all match one district: parts of it the source lists
    separately since 2011 (2026-12-09: "Jaipur" 1,408,679 + "Jaipur (Gramin)" 131 cards; the
    master kept whichever came last). A count is their sum; a rate can't be added, so it is
    the place named as the district itself, else none (never guessed)."""
    # A place the snapshot lists twice is one place (the last row wins), not two parts.
    found = list({" ".join(str(place or "").lower().split()): (c, place) for c, place in found}.values())
    if kind == "count":
        return float(sum(c.value for c, _ in found))
    own = [c.value for c, place in found if _same_name(place, c.district_name)]
    return own[0] if len(own) == 1 else None


def _master_rows(db: Session, table, family: TableFamily = WEB) -> list[dict]:
    """Matched rows with a year and a value; per district + year + indicator the
    one from the latest source row wins."""
    if family.is_feed(table):
        return _feed_master_rows(db, table)
    clean_m, raw_m = family.clean, family.raw
    rows = (db.query(clean_m, raw_m.row_number)
            .outerjoin(raw_m, raw_m.id == clean_m.raw_id)
            .filter(family.table_id(clean_m) == table.id, clean_m.matched.is_(True),
                    clean_m.year.is_not(None), clean_m.value.is_not(None))
            .order_by(raw_m.row_number, clean_m.id).all())
    latest: dict[tuple, dict] = {}
    for clean, _row in rows:
        latest[(clean.unique_id, clean.year, clean.indicator)] = {
            "survey_id": table.survey_id, family.id_column: table.id,
            "state_name": clean.state_name, "state_id": clean.state_id,
            "district_name": clean.district_name, "district_id": clean.district_id,
            "unique_id": clean.unique_id, "year": clean.year,
            "indicator": clean.indicator, "value": clean.value,
            "place_key": f"d:{clean.unique_id}", "level": "district"}
    return list(latest.values())


def build_master(db: Session, survey_id: int | None = None, table: str | None = None,
                 family: TableFamily = WEB) -> dict:
    """clean -> master for the family's cleaned tables; tables not cleaned are skipped.
    A live feed saved again since its last clean is cleaned first: its clean step
    has no choices and only reads the new snapshot."""
    results, skipped = [], []
    for saved in select_tables(db, survey_id, table, family):
        if family.is_feed(saved) and saved.status != "cleaned":
            _clean_feed_table(db, saved)  # its score is saved there
        db.query(family.master).filter(family.table_id(family.master) == saved.id).delete(
            synchronize_session=False)
        if saved.status != "cleaned":
            skipped.append(saved.name)
            db.commit()
            continue
        rows = _master_rows(db, saved, family)
        bulk_insert(db.connection(), family.master, rows)
        db.commit()
        results.append({family.id_column: saved.key, "name": saved.name, "rows": len(rows)})
    return {"table": family.schema.MASTER, "survey_id": survey_id, "rows": sum(r["rows"] for r in results),
            "tables": results, "skipped": skipped}


# Reads -----------------------------------------------------------------------
def _counts(db: Session, model, column, ids: list[int], family: TableFamily = WEB) -> dict[int, int]:
    if not ids:
        return {}
    table_id = family.table_id(model)
    query = db.query(table_id, func.count(column)).filter(table_id.in_(ids))
    return dict(query.group_by(table_id).all())


def _matched_counts(db: Session, ids: list[int], with_year: bool,
                    family: TableFamily = WEB) -> dict[int, int]:
    """Clean rows per table that matched a district (and, if asked, have a year)."""
    if not ids:
        return {}
    clean, table_id = family.clean, family.table_id(family.clean)
    query = db.query(table_id, func.count(clean.id)).filter(
        table_id.in_(ids), clean.matched.is_(True))
    if with_year:
        query = query.filter(clean.year.is_not(None))
    return dict(query.group_by(table_id).all())


def _reason(table, matched: int, with_year: int) -> str | None:
    if not table.place_column:
        return "no district column"
    if table.status != "cleaned":
        return "not cleaned"
    if not matched:
        return "no district matched"
    if not with_year:
        return "no year recognised"
    return None


def _feed_levels(db: Session, ids: list[int]) -> dict[int, list[str]]:
    if not ids:
        return {}
    out: dict[int, list[str]] = {}
    for table_id, level in (db.query(WebMaster.web_table_id, WebMaster.level)
                            .filter(WebMaster.web_table_id.in_(ids)).distinct().all()):
        out.setdefault(table_id, []).append(level)
    return {k: sorted(v, key=["state", "district"].index) for k, v in out.items()}


def list_table_rows(db: Session, survey_id: int, family: TableFamily = WEB) -> list[tuple]:
    """A survey's tables of the family, each with what every tables list shows:
    (table, {rows, values, mergeable, reason, quality})."""
    tables = (db.query(family.table).filter(family.table.survey_id == survey_id)
              .order_by(family.table.id).all())
    ids = [t.id for t in tables]
    raw = family.raw
    values = _counts(db, raw, raw.id, ids, family)
    rows = _counts(db, raw, func.distinct(raw.row_number), ids, family)
    matched = _matched_counts(db, ids, False, family)
    with_year = _matched_counts(db, ids, True, family)
    scores = quality.latest_per_table(db, ids, column=family.id_column)
    out = []
    for t in tables:
        reason = _reason(t, matched.get(t.id, 0), with_year.get(t.id, 0))
        if family.is_feed(t):  # state rows go to dashboard_state, district rows to the merge
            reason = ("not cleaned" if t.status != "cleaned"
                      else None if matched.get(t.id) else "no place matched")
        out.append((t, {"rows": rows.get(t.id, 0), "values": values.get(t.id, 0),
                        "mergeable": reason is None, "reason": reason,
                        "quality": scores.get(t.id)}))
    return out


def list_tables(db: Session, survey_id: int) -> list[dict]:
    """A survey's Website tables, for the Fetched Data rows and the Merge tick boxes."""
    listed = list_table_rows(db, survey_id)
    ids = [t.id for t, _ in listed]
    levels = _feed_levels(db, ids)
    latest = dict(db.query(WebRaw.web_table_id, func.max(WebRaw.as_of))
                  .filter(WebRaw.web_table_id.in_(ids)).group_by(WebRaw.web_table_id).all()) if ids else {}
    out = []
    for t, shown in listed:
        out.append({
            "web_table_id": t.key, "name": t.name, "page_url": t.page_url,
            "state_name": t.state_name, "state_column": t.state_column,
            "year": t.year, "year_column": t.year_column,
            "indicator_column": t.indicator_column, "status": t.status,
            "rows": shown["rows"], "values": shown["values"],
            "match_summary": t.match_summary, "mergeable": shown["mergeable"],
            "reason": shown["reason"],
            "kind": t.kind, "levels": levels.get(t.id, []), "indicators": t.indicator_meta,
            "latest_as_of": latest[t.id].isoformat() if latest.get(t.id) else None,
            "quality": shown["quality"],
            "created_at": t.created_at.isoformat() if t.created_at else None,
            "updated_at": t.updated_at.isoformat() if t.updated_at else None,
        })
    return out


class TableNotFound(LookupError):
    pass


class NameTaken(ValueError):
    pass


KINDS = ("count", "rate", "unknown")


def rename_stored_figures(db: Session, table: WebTable, old_meta: dict, new_meta: dict) -> None:
    """Rename a feed table's figures on every stored row (raw, clean, master) from
    their names in `old_meta` to those in `new_meta`. Does not commit."""
    old = {f: (m.get("name") or f) for f, m in old_meta.items()}
    moves = {old[f]: m["name"] for f, m in new_meta.items() if f in old and old[f] != m["name"]}
    # Through placeholder names, so swapping two names never collides. Plain text:
    # Postgres refuses NUL characters in strings.
    tag = uuid.uuid4().hex
    for step in (lambda i, o, n: (o, f"__renaming_{tag}_{i}__"),
                 lambda i, o, n: (f"__renaming_{tag}_{i}__", n)):
        for i, (o, n) in enumerate(moves.items()):
            src, dst = step(i, o, n)
            db.query(WebRaw).filter(WebRaw.web_table_id == table.id, WebRaw.column_name == src) \
                .update({WebRaw.column_name: dst}, synchronize_session=False)
            for model in (WebClean, WebMaster):
                db.query(model).filter(model.web_table_id == table.id, model.indicator == src) \
                    .update({model.indicator: dst}, synchronize_session=False)


def find_table(db: Session, key: str, family: TableFamily = WEB):
    """The family's table whose key is `key` (TableNotFound if none)."""
    model = family.table
    table = db.query(model).filter(model.external_id == parse_key(key)).one_or_none() \
        if parse_key(key) else None
    if table is None:
        raise TableNotFound(key)
    return table


def checked_name(db: Session, table, name: str, family: TableFamily = WEB) -> str:
    """A new table name, trimmed; refused when empty or another table of the survey has it."""
    name = name.strip()
    if not name:
        raise ValueError("The name can't be empty.")
    model = family.table
    taken = db.query(model).filter(model.survey_id == table.survey_id, model.id != table.id,
                                   func.lower(model.name) == name.lower()).first()
    if taken is not None:
        raise NameTaken(f"Another table in this survey is already called '{taken.name}'.")
    return name


def set_name(db: Session, table, name: str) -> None:
    """The table's new name, also on its record card. Does not commit."""
    table.name = name
    card = db.get(Dataset, table.dataset_id) if table.dataset_id else None
    if card is not None:
        card.name = name


def rename_table(db: Session, key: str, *, name: str | None = None,
                 indicators: dict[str, dict] | None = None) -> dict:
    """Rename a Website table and, for a live feed, its figures. A figure's name
    is stored on every snapshot row, so raw, clean and master are renamed with
    it in one commit. The merged dashboard keeps the old column names until the
    next merge."""
    table = find_table(db, key)
    if name is not None:
        name = checked_name(db, table, name)
    meta = {f: dict(m) for f, m in (table.indicator_meta or {}).items()}
    if indicators:
        if table.kind != "feed":
            raise ValueError("Only a live feed's figures can be renamed here.")
        for field, change in indicators.items():
            if field not in meta:
                raise ValueError(f"'{field}' is not one of this table's figures.")
            if change.get("name") is not None:
                if not change["name"].strip():
                    raise ValueError(f"The name of '{field}' can't be empty.")
                meta[field]["name"] = change["name"].strip()
            if change.get("kind") is not None:
                if change["kind"] not in KINDS:
                    raise ValueError(f"Kind must be one of {', '.join(KINDS)}.")
                if change["kind"] != meta[field].get("kind"):
                    # A person changed the kind: their choice beats the indicator dictionary.
                    # (Screens send every figure's kind on each Save, so an unchanged kind
                    # is no choice at all.)
                    meta[field]["set_by"] = "admin"
                meta[field]["kind"] = change["kind"]
        names = [m["name"].lower() for m in meta.values()]
        if len(names) != len(set(names)):
            raise ValueError("Two figures can't have the same name.")
        rename_stored_figures(db, table, table.indicator_meta or {}, meta)
        table.indicator_meta = meta
    if name is not None:
        set_name(db, table, name)
    db.commit()
    return {"web_table_id": table.key, "name": table.name, "indicators": table.indicator_meta,
            "note": "Renamed. Merge again so the dashboard columns use the new names "
                    "(and update any KPI that used the old column)."}


def state_values(db: Session, survey_id: int, *, indicator: str | None = None,
                 history: bool = False) -> list[dict]:
    """State rows of live feed tables: master (latest per year) or clean (every snapshot)."""
    tables = {t.id: t for t in db.query(WebTable).filter(WebTable.survey_id == survey_id,
                                                          WebTable.kind == "feed")}
    if not tables:
        return []
    model = WebClean if history else WebMaster
    q = db.query(model).filter(model.web_table_id.in_(list(tables)), model.level == "state")
    if history:
        q = q.filter(WebClean.matched.is_(True))
    if indicator:
        q = q.filter(model.indicator == indicator)
    out = []
    for r in q.order_by(model.state_name, model.as_of).all():
        table = tables[r.web_table_id]
        kind = next((m.get("kind") for m in (table.indicator_meta or {}).values()
                     if m.get("name") == r.indicator), None)
        out.append({"table": table.name, "web_table_id": table.key, "indicator": r.indicator,
                    "kind": kind or "unknown", "state_id": r.state_id, "state_name": r.state_name,
                    "year": r.year, "value": r.value,
                    "as_of": r.as_of.isoformat() if r.as_of else None})
    return out


def summary(db: Session, survey_id: int | None = None, family: TableFamily = WEB) -> dict:
    """Row counts per layer, plus how many tables of the family there are."""
    out: dict = {}
    for layer, model in family.layers.items():
        query = db.query(func.count(model.id))
        if survey_id is not None:
            query = query.filter(model.survey_id == survey_id)
        out[layer] = {"rows": int(query.scalar() or 0), "survey_id": survey_id}
    tables = db.query(func.count(family.table.id))
    if survey_id is not None:
        tables = tables.filter(family.table.survey_id == survey_id)
    out["tables"] = int(tables.scalar() or 0)
    return out


def layer_ids_for_datasets(db: Session, dataset_ids: list[str],
                           family: TableFamily = WEB) -> list[int]:
    """The saved tables' ids behind these record cards (what a layer row is scoped by)."""
    if not dataset_ids:
        return []
    return [i for (i,) in db.query(family.table.id).filter(family.table.dataset_id.in_(dataset_ids))]


def export_layer(db: Session, layer: str, out_dir: Path | None = None,
                 dataset_ids: list[str] | None = None, survey_id: int | None = None,
                 family: TableFamily = WEB) -> dict:
    """One layer as CSV (UTF-8 with BOM, so Excel shows Indian place names)."""
    if layer not in family.layers:
        raise ValueError(f"Unknown layer '{layer}'. Use one of: {', '.join(family.schema.LAYERS)}")
    model = family.layers[layer]
    query = select(model.__table__)
    if survey_id is not None:
        query = query.where(model.survey_id == survey_id)
    if dataset_ids:
        query = query.where(family.table_id(model).in_(layer_ids_for_datasets(db, dataset_ids, family)))
    frame = pd.read_sql_query(query.order_by(model.id), db.connection())
    out = Path(out_dir) if out_dir else EXPORTS_DIR / family.export_folder / layer
    out.mkdir(parents=True, exist_ok=True)
    path = out / f"{layer}__survey_{survey_id if survey_id is not None else 'all'}.csv"
    path.write_bytes(frame.to_csv(index=False).encode("utf-8-sig"))
    return {"path": str(path), "rows": int(frame.shape[0])}
