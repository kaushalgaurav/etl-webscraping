"""The uploaded-files warehouse: upload_raw -> upload_clean -> upload_master (spec §7).

Exposes the connector interface every warehouse has (summary, build_clean, build_master,
export_layer), so the generic /warehouse/{connector} router serves it as connector `upload`.
The table logic is the Website tables' own (web_warehouse/service.py), run on the upload
family of tables: one code path, the uploads' own tables.
"""
from __future__ import annotations

from pathlib import Path

from sqlalchemy.orm import Session

from app.models import UploadBatch, UploadFile, UploadTable
from app.modules.uploads.service import file_link
from app.modules.web_warehouse import service as tables
from app.modules.web_warehouse.family import UPLOAD
from app.modules.web_warehouse.service import NameTaken, TableNotFound  # noqa: F401 (router)


def summary(db: Session, survey_id: int | None = None) -> dict:
    return tables.summary(db, survey_id, family=UPLOAD)


def build_clean(db: Session, operations: list[str] | None = None, survey_id: int | None = None,
                table: str | None = None) -> dict:
    return tables.build_clean(db, operations, survey_id, table, family=UPLOAD)


def build_master(db: Session, survey_id: int | None = None, table: str | None = None) -> dict:
    return tables.build_master(db, survey_id, table, family=UPLOAD)


def export_layer(db: Session, layer: str, out_dir: Path | None = None,
                 dataset_ids: list[str] | None = None, survey_id: int | None = None) -> dict:
    return tables.export_layer(db, layer, out_dir, dataset_ids, survey_id, family=UPLOAD)


def layer_ids_for_datasets(db: Session, dataset_ids: list[str]) -> list[int]:
    return tables.layer_ids_for_datasets(db, dataset_ids, family=UPLOAD)


def select_tables_or_none(db: Session, survey_id: int | None, table: str) -> UploadTable | None:
    return tables.select_tables_or_none(db, survey_id, table, family=UPLOAD)


def _files(db: Session, file_ids: set[int]) -> dict[int, tuple[UploadFile, UploadBatch]]:
    """Each file with its batch, for the links to the original files."""
    if not file_ids:
        return {}
    rows = (db.query(UploadFile, UploadBatch).join(UploadBatch, UploadBatch.id == UploadFile.batch_id)
            .filter(UploadFile.id.in_(file_ids)).all())
    return {file.id: (file, batch) for file, batch in rows}


def _iso(value) -> str | None:
    return value.isoformat() if value else None


def list_tables(db: Session, survey_id: int) -> list[dict]:
    """A survey's uploaded tables, for the Fetched Data rows and the Merge tick boxes."""
    listed = tables.list_table_rows(db, survey_id, family=UPLOAD)
    files = _files(db, {t.file_id for t, _ in listed})
    out = []
    for t, shown in listed:
        file, batch = files[t.file_id]
        out.append({
            "upload_table_id": t.key, "name": t.name, "file_name": t.file_name,
            "file_id": file.key, "file_link": file_link(batch, file),
            "state_name": t.state_name, "state_column": t.state_column,
            "year": t.year, "year_column": t.year_column,
            "indicator_column": t.indicator_column, "status": t.status,
            "rows": shown["rows"], "values": shown["values"], "match_summary": t.match_summary,
            "mergeable": shown["mergeable"], "reason": shown["reason"], "quality": shown["quality"],
            "created_at": _iso(t.created_at), "updated_at": _iso(t.updated_at),
        })
    return out


def rename_table(db: Session, key: str, name: str) -> dict:
    """Rename an uploaded table (unique within its survey); its record card follows."""
    table = tables.find_table(db, key, family=UPLOAD)
    tables.set_name(db, table, tables.checked_name(db, table, name, family=UPLOAD))
    db.commit()
    return {"upload_table_id": table.key, "name": table.name}
