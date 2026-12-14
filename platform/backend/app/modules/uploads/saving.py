"""Save (upload_import, spec §6.4 and §8): ticked tables become uploaded tables.

Each ticked table becomes one `upload_tables` row (per year) pointing at the file it came
from, its values in `upload_raw` exactly as found (one value per row), and a record card in
`datasets`. The column, state and year rules and the raw rows are the Website Save's own
(`scraping.importer`); only the tables are the uploads' own.

Saving the same survey + file name + place in the file + year again replaces that year's
rows (a corrected file) and moves the table to the newest file; another year is added
beside it. Then the unticked findings and the staged tables are deleted; the batch and its
files stay as provenance. One Save is one claim: `done` → `importing` in one conditional
UPDATE, so a double click gets a 409.
"""
from __future__ import annotations

from collections.abc import Callable

from sqlalchemy import update
from sqlalchemy.orm import Session

from app.core.config import settings
from app.crud import dataset as dataset_crud
from app.models import (UploadBatch, UploadClean, UploadFile, UploadFinding, UploadMaster,
                        UploadRaw, UploadTable)
from app.models.web_base import bulk_insert, parse_key
from app.modules.scraping import feeds, importer, store
from app.modules.scraping.service import ScanRequestError
from app.modules.upload_warehouse import schema as upload_schema
from app.modules.uploads import service
from app.modules.uploads.service import UploadConflict, UploadRequestError

CONNECTOR = "upload_file"
ID_COLUMN = "upload_table_id"


# Claiming ---------------------------------------------------------------------------------

def cells(finding: UploadFinding, item: dict) -> int:
    """What Save and Clean will hold in memory for this table: a value per kept column per
    row, plus the row's place."""
    rows = finding.rows or 0
    return rows * len(importer.value_columns(finding, item)) + rows


def _check(batch: UploadBatch, finding: UploadFinding | None, item: dict) -> None:
    if finding is None or finding.batch_id != batch.id:
        raise UploadRequestError(f"Finding '{item['finding_id']}' is not part of upload '{batch.key}'.")
    if finding.kind == "text":
        raise UploadRequestError(f"Finding '{finding.key}' is not a table; only tables can be saved.")
    if finding.imported_table_id:
        raise UploadConflict(f"Finding '{finding.key}' was already saved.")
    try:
        importer.check_item(finding, item)
    except ScanRequestError as exc:
        raise UploadRequestError(str(exc)) from exc
    count, limit = cells(finding, item), settings.upload_max_cells
    if count > limit:
        raise UploadRequestError(
            f"This table has {count:,} cells; keep fewer columns (the limit is {limit:,}).")


def _finding(db: Session, finding_id: str) -> UploadFinding | None:
    key = parse_key(finding_id)
    return db.query(UploadFinding).filter(UploadFinding.external_id == key).first() if key else None


def claim_for_import(db: Session, upload_id: str, items: list[dict]) -> None:
    """Check every item, then claim the batch for one Save (409 if it isn't `done`)."""
    batch = service.get_batch(db, upload_id)
    if not items:
        raise UploadRequestError("Pick at least one table to save.")
    ids = [item["finding_id"] for item in items]
    if len(set(ids)) != len(ids):
        raise UploadRequestError("The same table was picked twice.")
    if batch.status != "done":
        raise UploadConflict(f"This upload is {batch.status}; it can be saved once it has been read.")
    for item in items:
        _check(batch, _finding(db, item["finding_id"]), item)
    claimed = db.execute(update(UploadBatch)
                         .where(UploadBatch.id == batch.id, UploadBatch.status == "done")
                         .values(status="importing")).rowcount
    db.commit()
    if claimed != 1:
        db.refresh(batch)
        raise UploadConflict(f"This upload is {batch.status}; it can be saved once it has been read.")


# Saving one table ---------------------------------------------------------------------------

def _same_table(db: Session, survey_id: int, file_name: str, locator: dict,
                year: str | None) -> UploadTable | None:
    candidates = db.query(UploadTable).filter(
        UploadTable.survey_id == survey_id, UploadTable.file_name == file_name,
        UploadTable.year.is_(None) if year is None else UploadTable.year == year)
    return next((t for t in candidates if feeds.locator_matches(t.source_locator, locator)), None)


def _clear_rows(db: Session, table: UploadTable) -> None:
    for model in (UploadMaster, UploadClean, UploadRaw):
        db.query(model).filter(model.upload_table_id == table.id).delete(synchronize_session=False)


def _source_ref(file: UploadFile, finding: UploadFinding) -> str:
    extra = ", ".join(f"{k}={v}" for k, v in (finding.locator or {}).items()
                      if k not in ("source", "file_url"))
    return f"upload:{file.name} [{extra}]" if extra else f"upload:{file.name}"


def _record_card(db: Session, batch: UploadBatch, file: UploadFile, finding: UploadFinding,
                 name: str, survey_id: int, shape: tuple[int, int]):
    card = dataset_crud.create_dataset_shell(
        db, name=name, stage="raw", connector=CONNECTOR, source_ref=_source_ref(file, finding),
        table_name=upload_schema.RAW, survey_id=survey_id)
    card.row_count, card.column_count = shape
    card.notes = (f"Upload {batch.key}, file {file.name}, finding {finding.key} ({finding.kind}), "
                  f"{finding.rows} rows x {finding.columns} columns")
    return card


def _save_one(db: Session, batch: UploadBatch, finding: UploadFinding, item: dict,
              survey_id: int) -> dict:
    file = db.get(UploadFile, finding.file_id)
    name = ((item.get("name") or "").strip() or finding.title)[:importer.MAX_NAME]
    year = item.get("year") or None
    place, state = importer.place_column(finding, item), importer.state_column(finding, item)

    table = _same_table(db, survey_id, file.name, finding.locator, year)
    replaced = table is not None
    old_card = table.dataset_id if replaced else None
    if table is None:
        table = UploadTable(survey_id=survey_id, file_name=file.name,
                            source_locator=finding.locator or {}, year=year)
        db.add(table)
    else:
        _clear_rows(db, table)
    table.file_id, table.finding_id, table.name = file.id, finding.id, name
    table.place_column, table.state_column = place, state
    table.state_name = item.get("state_name") or None
    table.year_column = item.get("year_column") or None
    table.indicator_column = item.get("indicator_column") or None
    table.kept_columns = item.get("columns") or None
    table.status, table.match_summary = "saved", None
    db.flush()

    df = service.read_staged_table(batch, finding)
    card = _record_card(db, batch, file, finding, name, survey_id,
                        (int(df.shape[0]), int(df.shape[1])))
    table.dataset_id = card.id
    if old_card:
        importer.retire_card(db, old_card)
    count = bulk_insert(db.connection(), UploadRaw, importer.raw_rows(
        df, table, survey_id, importer.value_columns(finding, item), place, state,
        item.get("year_column"), item.get("indicator_column"), id_column=ID_COLUMN))
    finding.imported_table_id = table.id
    db.commit()
    return {"finding_id": finding.key, "upload_table_id": table.key, "dataset_id": card.id,
            "rows": int(df.shape[0]), "values": count, "replaced": replaced}


# The Save job -------------------------------------------------------------------------------

def _keep_only_saved(db: Session, batch: UploadBatch) -> None:
    """Unticked findings go, with the staged tables; the batch and its files stay."""
    (db.query(UploadFinding)
     .filter(UploadFinding.batch_id == batch.id, UploadFinding.imported_table_id.is_(None))
     .delete(synchronize_session=False))
    batch.status, batch.expires_at = "imported", None
    db.commit()
    store.delete_scan_dir(batch.key, settings.upload_staging_dir)


def run_import(db: Session, upload_id: str, survey_id: int, items: list[dict],
               progress: Callable[[str], None] | None = None) -> dict:
    say = progress or (lambda _message: None)
    batch = service.get_batch(db, upload_id)
    saved = []
    try:
        for number, item in enumerate(items, start=1):
            finding = _finding(db, item["finding_id"])
            saved.append(_save_one(db, batch, finding, item, survey_id))
            say(f"Saved {number}/{len(items)}: {finding.title}")
    except Exception:
        db.rollback()
        batch = service.get_batch(db, upload_id)
        batch.status = "done"  # what was saved stays saved; the rest can be saved again
        if service.has_saved_tables(db, batch):
            batch.expires_at = None  # provenance for the saved tables: never purged
        db.commit()
        raise
    _keep_only_saved(db, batch)
    return {"items": saved}
