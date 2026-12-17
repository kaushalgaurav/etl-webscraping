"""Save: put the admin's ticked tables into the Website warehouse.

Each ticked table becomes one `web_tables` row (per year) plus its values in
`web_raw`, exactly as found, one value per row. Cleaning is the admin's next
step (the Clean button), as for Census and HMIS. Each Save also gets a record
card in `datasets` (stage raw, table web_raw), the unit of provenance.

Saving the same table again (same survey, page, place on the page and year)
replaces that year's rows; another year is added beside it. Then everything
not ticked is deleted: the staging folder and the unpicked finding rows. The
scan row and the picked findings stay as provenance.

One Save is one claim: claim_for_import flips the scan from done to
importing in a single conditional UPDATE, so a double click gets a 409
instead of a second set of rows. Spec: 2026-11-05-website-warehouse-design §5.1.
"""
from collections.abc import Callable

import pandas as pd
from sqlalchemy import update
from sqlalchemy.orm import Session

from app.modules.web_warehouse import unmatched
from app.constants import district_crosswalk
from app.crud import dataset as dataset_crud
from app.models import Dataset, Profile, ScrapeFinding, ScrapeScan, WebRaw, WebTable
from app.core.config import settings
from app.models.common import utcnow
from app.models.web_base import bulk_insert
from app.modules.live_feeds import replay as live_replay, snapshot as live_snapshot
from app.modules.live_feeds.replay import FetchAll
from app.modules.live_feeds import naming as live_naming
from app.modules.live_feeds.template import FeedTemplate
from app.modules.scraping import feeds, fill, store, understand
from app.modules.scraping.fetcher import Deadline, Fetcher
from app.modules.scraping.service import (
    TABLE_KINDS,
    ScanConflict,
    ScanRequestError,
    default_name,
    find_finding,
    get_scan,
    has_saved_tables,
)
from app.modules.web_warehouse import schema as web_schema
from app.modules.web_warehouse import service as web_service
from app.modules.web_warehouse.family import WEB, TableFamily
from app.modules.web_warehouse.years import base_year as years_base, known_years, read_year

# datasets.name is VARCHAR(255).
MAX_NAME = 240

CONNECTOR_FOR_KIND = {
    "html_table": "web_table",
    "rendered_table": "web_table",
    "feed": "web_feed",
    "embedded": "web_table",
    "file_table": "web_file",
    "pdf_table": "web_file",
    "docx_table": "web_file",
}

YEAR_MESSAGE = "Choose a year, or the column that holds the year."
INDICATOR_MESSAGE = "The indicator column can't also be the district, state or year column."


def _guess(finding: ScrapeFinding) -> dict:
    """The review screen's district guess, only when it found districts."""
    joinable = (finding.signals or {}).get("joinable") or {}
    return joinable if joinable.get("level") == "district" else {}


def place_column(finding: ScrapeFinding, item: dict) -> str | None:
    return item.get("place_column") or _guess(finding).get("place_column")


def state_column(finding: ScrapeFinding, item: dict) -> str | None:
    if item.get("state_name"):
        return None
    return item.get("state_column") or _guess(finding).get("state_column")


def value_columns(finding: ScrapeFinding, item: dict) -> list[str]:
    """The kept columns (all when none are ticked) minus place, state, year and indicator."""
    own = {place_column(finding, item), state_column(finding, item), item.get("year_column"),
           item.get("indicator_column")}
    kept = item.get("columns") or list(finding.column_names or [])
    return [c for c in kept if c not in own]


def live_info(finding: ScrapeFinding) -> dict | None:
    """The detection a feed finding got during the Search, when it is confident
    enough to save with no column choices (a place level was found)."""
    live = (finding.signals or {}).get("live") if finding.kind == "feed" else None
    return live if live and live.get("level") else None


def feed_fetcher() -> Fetcher:
    """The Fetcher a feed Save replays the state loop with (tests swap it)."""
    return Fetcher(deadline=Deadline(settings.scrape_scan_seconds))


def _check_fill_and_headings(finding: ScrapeFinding, item: dict) -> None:
    which = item.get("fill_merged") or []
    if which:
        missing = [name for name, ok in (
            ("district", place_column(finding, item)),
            ("state", state_column(finding, item) if "state" in which else True),
            ("year", item.get("year_column") if "year" in which and not item.get("years_in_headings")
             else (True if "year" not in which else None))) if not ok]
        if missing:
            raise ScanRequestError(f"Filling merged cells needs the {missing[0]} column.")
    if item.get("years_in_headings"):
        for column in value_columns(finding, item):
            if read_year(column) is None:
                raise ScanRequestError(f"Column '{column}' is not a year, so it can't be a year heading.")


def proposal_note(finding) -> str | None:
    """The title's part note ("till April") the proposal found."""
    return ((finding.signals or {}).get("proposal") or {}).get("part_note")


def filled_frame(finding, item: dict, df: pd.DataFrame) -> pd.DataFrame:
    """The staged table with its merged state / year cells filled, when the item asks, and the
    title's part note ("till April") on the latest year of its year column, as the proposal showed."""
    which = item.get("fill_merged") or []
    part_note = proposal_note(finding)
    year_column = None if item.get("years_in_headings") else item.get("year_column")
    if which:
        df, _report = fill.fill_merged(df, place_column(finding, item), state_column(finding, item),
                                       year_column, which, part_note=part_note)
    if part_note and year_column in df.columns and "year" not in which:
        df = df.copy()
        df[year_column] = fill.note_latest(df[year_column].tolist(), part_note)
    return df


def fill_note(item: dict) -> str:
    which = item.get("fill_merged") or []
    return f", merged cells filled: {', '.join(which)}" if which else ""


def check_item(finding: ScrapeFinding, item: dict) -> None:
    """The item's column, state and year choices fit this table (ScanRequestError if not)."""
    if live_info(finding):
        return  # place, state and time come from the feed itself
    if item.get("years_in_headings"):
        if item.get("year") or item.get("year_column") not in (None, "", understand.YEAR_HEADINGS):
            raise ScanRequestError("Years in the headings means no year and no year column.")
    elif bool(item.get("year")) == bool(item.get("year_column")):
        raise ScanRequestError(YEAR_MESSAGE)
    if item.get("year") and (read_year(item["year"]) != item["year"]
                             or years_base(item["year"]) not in known_years()):
        raise ScanRequestError("Year must look like 2019 or 2019-2020.")
    named = [item.get("place_column"), item.get("state_column"),
             None if item.get("years_in_headings") else item.get("year_column"),
             item.get("indicator_column"), *(item.get("columns") or [])]
    known = set(finding.column_names or [])
    for column in named:
        if column and column not in known:
            raise ScanRequestError(f"Column '{column}' is not in this table.")
    if place_column(finding, item) and not item.get("state_name") \
            and not state_column(finding, item):
        raise ScanRequestError("Choose the state, or the column that holds it.")
    if item.get("state_name") and district_crosswalk.lookup_state(item["state_name"]) is None:
        raise ScanRequestError(f"Unknown state '{item['state_name']}'.")
    _check_fill_and_headings(finding, item)
    indicator = item.get("indicator_column")
    if indicator and indicator in {place_column(finding, item), state_column(finding, item),
                                   item.get("year_column")}:
        raise ScanRequestError(INDICATOR_MESSAGE)


def claim_for_import(db: Session, scan_id: str, items: list[dict]) -> None:
    scan = get_scan(db, scan_id)
    if not items:
        raise ScanRequestError("Pick at least one table to save.")
    ids = [item["finding_id"] for item in items]
    if len(set(ids)) != len(ids):
        raise ScanRequestError("The same table was picked twice.")
    for item in items:
        finding_id = item["finding_id"]
        finding = find_finding(db, finding_id)
        if finding is None or finding.scan_id != scan.id:
            raise ScanRequestError(f"Finding '{finding_id}' is not part of scan '{scan.key}'.")
        if finding.kind not in TABLE_KINDS:
            raise ScanRequestError(f"Finding '{finding_id}' is not a table; only tables can be saved.")
        if finding.imported_dataset_id:
            raise ScanConflict(
                f"Finding '{finding_id}' was already saved as dataset '{finding.imported_dataset_id}'.")
        check_item(finding, item)
    claimed = db.execute(
        update(ScrapeScan)
        .where(ScrapeScan.id == scan.id, ScrapeScan.status == "done")
        .values(status="importing")
    ).rowcount
    db.commit()
    if claimed != 1:
        db.refresh(scan)
        raise ScanConflict(f"This search is {scan.status}; it can be saved only once it is done.")


def _source_ref(scan: ScrapeScan, finding: ScrapeFinding) -> str:
    locator = finding.locator or {}
    base = locator.get("file_url") or locator.get("feed_url") or scan.final_url or scan.url
    extra = ", ".join(f"{k}={v}" for k, v in locator.items()
                      if k not in ("source", "file_url", "feed_url", "request"))
    return f"{base} [{extra}]" if extra else base


def _text(value) -> str | None:
    if value is None:
        return None
    try:
        if pd.isna(value):
            return None
    except (TypeError, ValueError):
        pass
    return str(value)


def _canonical_states(names) -> set[str]:
    out = set()
    for name in names:
        hit = district_crosswalk.lookup_state(str(name)) if name else None
        if hit:
            out.add(hit["state"])
    return out


def item_states(df: pd.DataFrame, item: dict, state: str | None) -> set[str]:
    """The states a Save's rows are for: its one state, or those in its state column."""
    if item.get("state_name"):
        return _canonical_states([item["state_name"]])
    if state and state in df.columns:
        return _canonical_states(dict.fromkeys(v for v in df[state].tolist() if _text(v)))
    return set()


def _table_states(db: Session, family: TableFamily, table) -> set[str]:
    if table.state_name:
        return _canonical_states([table.state_name])
    raw = family.raw
    return _canonical_states(r[0] for r in db.query(raw.state_text).filter(
        family.table_id(raw) == table.id).distinct())


def same_table(db: Session, family: TableFamily, survey_id: int, year: str | None,
               locator: dict, states: set[str] | None = None, **where):
    """The family's saved table a new Save replaces: same survey, year, place in the source
    (`locator`) and source (`where`: page_url=… for Website tables, file_name=… for uploads).
    With `states`, a table holding none of them is another table: two states' files under a
    generic name ("data.xlsx", same sheet and year) don't replace each other (review 2026-12-16)."""
    model = family.table
    candidates = db.query(model).filter_by(survey_id=survey_id, **where).filter(
        model.year.is_(None) if year is None else model.year == year)
    for t in candidates:
        if not feeds.locator_matches(t.source_locator, locator):
            continue
        if states:
            held = _table_states(db, family, t)
            if held and not (held & states):
                continue
        return t
    return None


def clear_rows(db: Session, table, family: TableFamily) -> None:
    """Delete a saved table's rows from every layer (before its re-Save)."""
    for model in (family.master, family.clean, family.raw):
        db.query(model).filter(family.table_id(model) == table.id).delete(synchronize_session=False)


def _base(text) -> str | None:
    year = read_year(text)
    return years_base(year) if year else None


def replace_years(db: Session, table, family: TableFamily, new_rows: list[dict]) -> list[str]:
    """Re-Save of a table whose years come from the data (a Year column or years as headings):
    only the years the new rows hold are replaced; earlier years the new file or page doesn't
    have stay. Without this, next year's file under the usual name deleted every earlier year.
    A year matches by its base year ("2019-20" = "2019-2020"; a full 2024 replaces a part 2024).
    Old rows with no readable year go. Clean and master are emptied (the next Clean rebuilds
    them from raw), and the new rows are numbered after the kept ones, in place.
    Returns the years kept, in order."""
    raw, id_col = family.raw, family.table_id(family.raw)
    new = {_base(r.get("year_text")) for r in new_rows}
    old = db.query(raw.id, raw.year_text, raw.row_number).filter(id_col == table.id).all()
    drop = [r.id for r in old if _base(r.year_text) is None or _base(r.year_text) in new]
    for model in (family.master, family.clean):
        db.query(model).filter(family.table_id(model) == table.id).delete(synchronize_session=False)
    for start in range(0, len(drop), 500):
        db.query(raw).filter(raw.id.in_(drop[start:start + 500])).delete(synchronize_session=False)
    gone = set(drop)
    kept = [r for r in old if r.id not in gone]
    offset = max((r.row_number for r in kept), default=0)
    for r in new_rows:
        r["row_number"] += offset
    found = {read_year(r.year_text) for r in kept}
    return sorted(found, key=lambda y: (years_base(y), y))


def years_note(kept: list[str]) -> str:
    return f"; kept earlier years not in this save: {', '.join(kept)}" if kept else ""


def _value_name(indicator: str | None, column: str, several: bool) -> str:
    """What a value is filed under: its heading, or in a long table its row's
    indicator (plus the heading when several value columns are kept)."""
    if indicator is None:
        return column
    return f"{indicator} · {column}" if several else indicator


def raw_rows(df: pd.DataFrame, table, survey_id: int, values: list[str],
             place: str | None, state: str | None, year_col: str | None,
             indicator_col: str | None = None, id_column: str = "web_table_id",
             years_in_headings: bool = False, part_note: str | None = None) -> list[dict]:
    """One raw row per value, as found. `table` is a saved table of either family
    (`web_tables` or `upload_tables`); `id_column` is its id column in the raw layer.
    With years as headings, the title's part note goes on the latest heading year, as the
    proposal showed, and a long table's values are filed under each row's indicator."""
    heading_year = ({c: read_year(y) for c, y in zip(values, fill.note_latest(values, part_note))}
                    if years_in_headings else {})
    rows = []
    for number, record in enumerate(df.to_dict(orient="records"), start=1):
        indicator = (_text(record.get(indicator_col)) or "").strip() if indicator_col else None
        if indicator_col and not indicator:
            continue  # nothing to file this row's values under
        common = {
            "survey_id": survey_id, id_column: table.id, "row_number": number,
            "place_text": _text(record.get(place)) if place else None,
            # One state / year picked for the whole table is written on every
            # row too, so a raw row reads complete on its own.
            "state_text": _text(record.get(state)) if state else table.state_name,
            "year_text": _text(record.get(year_col)) if year_col else table.year,
        }
        for column in values:
            if years_in_headings:  # each heading is a year; the figure is the row's indicator or the table
                rows.append({**common, "year_text": heading_year[column],
                             "column_name": indicator or table.name,
                             "value_text": _text(record.get(column))})
                continue
            rows.append({**common, "column_name": _value_name(indicator, column, len(values) > 1),
                         "value_text": _text(record.get(column))})
    return rows


def _figure_default(field: str, table_name: str, detected: dict) -> str:
    """An unnamed figure's name: the table's own name when it is the feed's only
    figure, else the field in words ('AVG_ANC_1ST_TRI' -> 'Average ANC 1st trimester')."""
    return table_name if len(detected) == 1 else live_naming.readable_field(field)


def _save_feed(db: Session, scan: ScrapeScan, finding: ScrapeFinding, item: dict,
               survey_id: int, live: dict) -> dict:
    """A live feed: one web_tables row per survey + feed, a dated snapshot per Save.
    The default view comes from the Search; the state loop is replayed now."""
    name = ((item.get("name") or "").strip() or live.get("suggested_name") or live.get("name")
            or default_name(scan, finding))[:MAX_NAME]
    page_url = scan.final_url or scan.url
    detected = live.get("indicators") or {}
    found = live.get("labels") or {}
    wanted = item.get("indicators") or {
        f: {"name": (found.get(f) or {}).get("name") or _figure_default(f, name, detected), "kind": k}
        for f, k in detected.items()}
    meta = {f: {"name": (m.get("name") or f).strip() or f, "kind": m.get("kind") or detected.get(f)}
            for f, m in wanted.items() if f in detected and m.get("keep", True)}

    table = same_table(db, WEB, survey_id, None, finding.locator, page_url=page_url)
    replaced = table is not None
    if table is None:
        table = WebTable(survey_id=survey_id, page_url=page_url,
                         source_locator=finding.locator or {}, year=None)
        db.add(table)
    table.name = name
    table.finding_id = finding.id
    table.kind = "feed"
    table.template = live["template"]
    table.level = live["level"]
    table.place_column = live.get("place_field")
    if replaced:  # figures renamed at this Save: earlier snapshots take the new names too
        web_service.rename_stored_figures(db, table, table.indicator_meta or {}, meta)
    table.indicator_meta = meta
    table.status = "saved"
    table.match_summary = None
    db.flush()

    template = FeedTemplate(**live["template"])
    fetched = FetchAll(default=store.read_table(scan.key, finding.storage_path).to_dict("records"))
    if template.state_param and template.replay == "http":
        loop = live_replay.fetch_all(template, feed_fetcher(), default=False)
        fetched.by_state, fetched.failed = loop.by_state, loop.failed
    snap = live_snapshot.write(db, table, fetched, utcnow(), default_path="$")
    unmatched.remember_dropped(table, snap.dropped)  # names the district list doesn't know

    card = db.get(Dataset, table.dataset_id) if table.dataset_id else None
    if card is None:
        card = dataset_crud.create_dataset_shell(
            db, name=name, stage="raw", connector=CONNECTOR_FOR_KIND[finding.kind],
            source_ref=_source_ref(scan, finding), table_name=web_schema.RAW, survey_id=survey_id)
        table.dataset_id = card.id
    card.row_count = (card.row_count or 0) + snap.values
    card.column_count = len(meta)
    card.notes = (f"Live feed from {page_url}; latest snapshot {snap.rows} places, "
                  f"{len(snap.states_failed)} state(s) not read")
    finding.imported_dataset_id = card.id
    db.commit()
    return {"finding_id": finding.key, "web_table_id": table.key, "dataset_id": card.id,
            "rows": snap.rows, "values": snap.values, "replaced": replaced,
            "states_failed": snap.states_failed, "dropped": sorted(set(snap.dropped))}


def retire_card(db: Session, dataset_id: str) -> None:
    """Delete the record card of rows a re-Save replaced: a card with no rows would
    double-count in row totals and lineage."""
    db.query(Profile).filter(Profile.dataset_id == dataset_id).delete(synchronize_session=False)
    db.query(Dataset).filter(Dataset.id == dataset_id).delete(synchronize_session=False)


def _save_one(db: Session, scan: ScrapeScan, finding: ScrapeFinding, item: dict,
              survey_id: int) -> dict:
    live = live_info(finding)
    if live:
        return _save_feed(db, scan, finding, item, survey_id, live)
    name = ((item.get("name") or "").strip() or default_name(scan, finding))[:MAX_NAME]
    page_url = scan.final_url or scan.url
    year = item.get("year") or None
    place, state = place_column(finding, item), state_column(finding, item)
    values = value_columns(finding, item)

    table = same_table(db, WEB, survey_id, year, finding.locator, page_url=page_url)
    replaced = table is not None
    old_card = table.dataset_id if replaced else None
    if table is None:
        table = WebTable(survey_id=survey_id, page_url=page_url,
                         source_locator=finding.locator or {}, year=year)
        db.add(table)
    elif year:              # one year for the whole table: that year is replaced whole
        clear_rows(db, table, WEB)
    table.name = name
    table.finding_id = finding.id
    table.place_column = place
    table.state_name = item.get("state_name") or None
    table.state_column = state
    table.year_column = (understand.YEAR_HEADINGS if item.get("years_in_headings")
                         else item.get("year_column") or None)
    table.kept_columns = item.get("columns") or None
    table.indicator_column = item.get("indicator_column") or None
    table.status = "saved"
    table.match_summary = None
    db.flush()

    df = filled_frame(finding, item, store.read_table(scan.key, finding.storage_path))
    rows = raw_rows(df, table, survey_id, values, place, state,
                    None if item.get("years_in_headings") else item.get("year_column"),
                    item.get("indicator_column"),
                    years_in_headings=bool(item.get("years_in_headings")),
                    part_note=proposal_note(finding))
    kept = replace_years(db, table, WEB, rows) if replaced and not year else []
    # One commit for the whole table (at the end): a failure on the way leaves the table it
    # replaces whole, rows and card (review 2026-12-16; uploads already did this).
    card = dataset_crud.create_dataset_shell(
        db, name=name, stage="raw", connector=CONNECTOR_FOR_KIND[finding.kind],
        source_ref=_source_ref(scan, finding), table_name=web_schema.RAW, survey_id=survey_id,
        commit=False)
    card.row_count, card.column_count = int(df.shape[0]), int(df.shape[1])
    card.notes = (f"Website scan {scan.key}, finding {finding.key} ({finding.kind}), "
                  f"{finding.rows} rows x {finding.columns} columns, "
                  f"table hash {finding.content_hash}{fill_note(item)}{years_note(kept)}")
    table.dataset_id = card.id
    if old_card:
        retire_card(db, old_card)

    count = bulk_insert(db.connection(), WebRaw, rows)
    finding.imported_dataset_id = card.id
    db.commit()
    return {"finding_id": finding.key, "web_table_id": table.key, "dataset_id": card.id,
            "rows": int(df.shape[0]), "values": count, "replaced": replaced, "kept_years": kept}


def run_import(db: Session, scan_id: str, survey_id: int, items: list[dict],
               progress: Callable[[str], None] | None = None) -> dict:
    say = progress or (lambda _message: None)
    scan = get_scan(db, scan_id)
    saved = []
    try:
        for i, item in enumerate(items, 1):
            finding = find_finding(db, item["finding_id"])
            saved.append(_save_one(db, scan, finding, item, survey_id))
            say(f"Saved {i}/{len(items)}: {finding.title}")
    except Exception:
        db.rollback()
        scan = get_scan(db, scan_id)
        scan.status = "done"  # what was saved stays saved; the rest can be retried
        if has_saved_tables(db, scan):
            scan.expires_at = None  # provenance for the saved tables: never purged
        db.commit()
        raise

    # Only what the admin picked is kept. A kept table's parent (its file) is
    # not, so the link is cleared first: the foreign key would refuse the
    # delete on Postgres. The table's locator still names the file.
    (db.query(ScrapeFinding)
     .filter(ScrapeFinding.scan_id == scan.id, ScrapeFinding.imported_dataset_id.is_not(None))
     .update({ScrapeFinding.parent_id: None}, synchronize_session=False))
    (db.query(ScrapeFinding)
     .filter(ScrapeFinding.scan_id == scan.id, ScrapeFinding.imported_dataset_id.is_(None))
     .delete(synchronize_session=False))
    scan.status = "imported"
    scan.expires_at = None
    db.commit()
    store.delete_scan_dir(scan.key)
    return {"items": saved}
