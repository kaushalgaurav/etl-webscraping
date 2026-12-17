"""The upload_* tables: one fixed set for every upload (spec 2026-12-14-file-uploads §5)."""
import itertools

import pytest
from sqlalchemy.exc import IntegrityError

from app.core.config import settings
from app.models import (CleanScore, UploadBatch, UploadClean, UploadFile, UploadFinding,
                        UploadMaster, UploadRaw, UploadTable)

_surveys = itertools.count(9100)


def _chain(db):
    survey = next(_surveys)
    batch = UploadBatch()
    db.add(batch)
    db.flush()
    file = UploadFile(batch_id=batch.id, position=1, name="a.csv", size=10, storage="s3",
                      bucket="b", s3_key=f"nimbli-uploads/{batch.key}/1-a.csv")
    db.add(file)
    db.flush()
    finding = UploadFinding(batch_id=batch.id, file_id=file.id, position=2, kind="file_table",
                            title="a.csv", locator={"source": "file", "file_url": "upload:a.csv"})
    db.add(finding)
    db.flush()
    table = UploadTable(survey_id=survey, file_id=file.id, finding_id=finding.id, name="a.csv",
                        file_name="a.csv", source_locator=finding.locator)
    db.add(table)
    db.flush()
    return survey, batch, file, finding, table


def test_upload_chain_round_trips(db):
    survey, batch, file, finding, table = _chain(db)
    raw = UploadRaw(survey_id=survey, upload_table_id=table.id, row_number=1, place_text="Patna",
                    column_name="Beds", value_text="5")
    clean = UploadClean(survey_id=survey, upload_table_id=table.id, unique_id=1028, matched=True,
                        year="2023-2024", indicator="beds", value=5.0)
    master = UploadMaster(survey_id=survey, upload_table_id=table.id, unique_id=1028,
                          year="2023-2024", indicator="beds", value=5.0)
    db.add_all([raw, clean, master])
    db.commit()
    db.refresh(table)
    assert table.file_id == file.id and table.status == "saved"
    assert batch.status == "uploading" and file.status == "waiting"
    assert master.place_key == "d:1028" and master.level == "district"
    for row in (batch, file, finding, table, raw, clean, master):
        assert row.external_id and row.created_at


def test_master_unique_per_place_year_indicator(db):
    survey, *_, table = _chain(db)
    for _ in range(2):
        db.add(UploadMaster(survey_id=survey, upload_table_id=table.id, unique_id=1028,
                            year="2023-2024", indicator="beds", value=5.0))
    with pytest.raises(IntegrityError):
        db.commit()
    db.rollback()


def test_clean_score_takes_an_upload_table(db):
    survey, *_, table = _chain(db)
    score = CleanScore(survey_id=survey, connector="upload", upload_table_id=table.id)
    db.add(score)
    db.commit()
    db.refresh(score)
    assert score.upload_table_id == table.id and score.web_table_id is None


def test_settings_defaults():
    assert settings.upload_max_files == 20 and settings.upload_max_pending == 50
    assert settings.upload_max_seconds == 1800 and settings.upload_max_cells == 2_000_000
    assert settings.uploads_s3_prefix == "nimbli-uploads/" and settings.upload_link_seconds == 900
    assert settings.upload_staging_dir.name == "upload_staging"
    assert settings.uploads_local_dir.name == "uploads"
