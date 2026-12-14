"""The old POST /ingest/upload (spec §12): files stay in their folder, size capped while reading."""
import io
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.core.config import settings
from app.crud import dataset as dataset_crud
from app.main import app
from app.models import Dataset
from app.modules.ingestion import service as ingestion_service

client = TestClient(app)
CSV = b"District,Beds\nPatna,10\nGaya,12\n"


@pytest.mark.parametrize("sent,kept", [("../../evil.csv", "evil.csv"), ("/tmp/evil2.csv", "evil2.csv")])
def test_traversal_name_stays_inside(db, tmp_path, monkeypatch, sent, kept):
    monkeypatch.setattr(settings, "delete_source_files_after_ingest", False)
    monkeypatch.setattr(dataset_crud, "RAW_DIR", tmp_path)
    answer = client.post("/ingest/upload", files={"file": (sent, CSV, "text/csv")})
    assert answer.status_code == 200, answer.text
    saved = Path(db.get(Dataset, answer.json()["id"]).raw_file_path)
    assert saved.name == kept and saved.parent.parent == tmp_path
    assert saved.read_bytes() == CSV
    assert not (tmp_path.parent / kept).exists() and not Path("/tmp/evil2.csv").exists()


def test_save_raw_file_cleans_the_name(tmp_path, monkeypatch):
    monkeypatch.setattr(dataset_crud, "RAW_DIR", tmp_path)
    path = Path(dataset_crud.save_raw_file("ds1", b"x", "../../../x.csv"))
    assert path == tmp_path / "ds1" / "x.csv"


class CountingStream(io.BytesIO):
    def __init__(self, data: bytes):
        super().__init__(data)
        self.reads = 0

    def read(self, size=-1):
        self.reads += 1
        return super().read(size)


def test_size_cap_while_reading():
    stream = CountingStream(b"x" * (3 * 1024 * 1024))
    with pytest.raises(ValueError):
        ingestion_service.read_capped(stream, 1024 * 1024)
    assert stream.reads <= 2   # stopped after ~1 MB, never read the rest
    assert ingestion_service.read_capped(CountingStream(b"abc"), 10) == b"abc"


def test_too_big_upload_413(monkeypatch):
    monkeypatch.setattr(settings, "max_upload_mb", 1)
    answer = client.post("/ingest/upload",
                         files={"file": ("big.csv", b"x" * (3 * 1024 * 1024), "text/csv")})
    assert answer.status_code == 413


def test_route_marked_deprecated():
    assert app.openapi()["paths"]["/ingest/upload"]["post"]["deprecated"] is True
