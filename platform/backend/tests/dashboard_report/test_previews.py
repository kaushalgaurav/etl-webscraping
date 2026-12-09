"""Design preview pictures: uploaded to S3 once, signed links reused, local route without a bucket."""
import hashlib
from datetime import datetime, timedelta, timezone

import boto3
import pytest
from fastapi.testclient import TestClient
from moto import mock_aws

from app.core.config import settings
from app.main import app
from app.modules.dashboard_report import designs, previews, storage
from app.modules.dashboard_report.storage import StorageError

client = TestClient(app)


def _local(key, which):
    return f"http://local/{key}/{which}.png"


@pytest.fixture
def folder(tmp_path, monkeypatch):
    """A designs folder whose four designs each have both pictures."""
    for key in designs.DESIGNS:
        d = tmp_path / "designs" / key
        d.mkdir(parents=True)
        for which in designs.PREVIEWS:
            (d / f"preview-{which}.png").write_bytes(f"\x89PNG {key} {which}".encode())
    monkeypatch.setattr(designs, "TEMPLATES_DIR", tmp_path)
    previews.reset()
    yield tmp_path
    previews.reset()


@pytest.fixture
def s3(monkeypatch):
    storage._client.cache_clear()
    with mock_aws():
        c = boto3.client("s3", region_name="ap-south-1")
        c.create_bucket(Bucket="test-bucket", CreateBucketConfiguration={"LocationConstraint": "ap-south-1"})
        monkeypatch.setattr(settings, "aws_bucket", "test-bucket")
        yield c
    storage._client.cache_clear()


def _sha8(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()[:8]


def test_s3_links_and_key_names(folder, s3):
    out = previews.links(_local)
    assert set(out) == set(designs.DESIGNS)
    data = (folder / "designs" / "blocks" / "preview-cover.png").read_bytes()
    key = f"nimbli-reports/designs/blocks/cover-{_sha8(data)}.png"
    obj = s3.get_object(Bucket="test-bucket", Key=key)
    assert obj["ContentType"] == "image/png" and obj["CacheControl"] == "public, max-age=31536000, immutable"
    assert key in out["blocks"]["previews"]["cover"] and "X-Amz-Expires=3600" in out["blocks"]["previews"]["cover"]
    assert out["blocks"]["previews"]["page"] is not None
    expires = datetime.fromisoformat(out["blocks"]["expires_at"])
    assert timedelta(minutes=59) < expires - datetime.now(timezone.utc) <= timedelta(hours=1)


def test_second_call_reuses_upload_and_link(folder, s3, monkeypatch):
    puts = []
    real = storage.put_object
    monkeypatch.setattr(storage, "put_object", lambda *a, **k: puts.append(a[0]) or real(*a, **k))
    first = previews.links(_local)
    second = previews.links(_local)
    assert first == second
    assert len(puts) == len(designs.DESIGNS) * len(designs.PREVIEWS)


def test_restart_does_not_upload_again(folder, s3, monkeypatch):
    previews.links(_local)
    previews.reset()   # a new server process
    puts = []
    monkeypatch.setattr(storage, "put_object", lambda *a, **k: puts.append(a[0]))
    previews.links(_local)
    assert puts == []


def test_link_renewed_near_expiry(folder, s3, monkeypatch):
    signs = []
    real = storage.presign
    monkeypatch.setattr(storage, "presign", lambda *a: signs.append(a[0]) or real(*a))
    previews.links(_local)
    previews.links(_local)
    assert len(signs) == len(designs.DESIGNS) * len(designs.PREVIEWS)   # still fresh: reused
    later = datetime.now(timezone.utc) + timedelta(minutes=51)          # 9 minutes left
    monkeypatch.setattr(previews, "_now", lambda: later)
    out = previews.links(_local)["blocks"]
    assert len(signs) == 2 * len(designs.DESIGNS) * len(designs.PREVIEWS)
    assert datetime.fromisoformat(out["expires_at"]) > later + timedelta(minutes=59)


def test_changed_file_gets_new_key(folder, s3):
    previews.links(_local)
    path = folder / "designs" / "blocks" / "preview-cover.png"
    path.write_bytes(b"\x89PNG rebuilt")
    sha = _sha8(b"\x89PNG rebuilt")
    url = previews.links(_local)["blocks"]["previews"]["cover"]
    assert f"cover-{sha}.png" in url
    s3.head_object(Bucket="test-bucket", Key=f"nimbli-reports/designs/blocks/cover-{sha}.png")


def test_missing_file_gives_null(folder, s3):
    (folder / "designs" / "mosaic" / "preview-page.png").unlink()
    out = previews.links(_local)
    assert out["mosaic"]["previews"]["page"] is None
    assert out["mosaic"]["previews"]["cover"] is not None
    assert out["blocks"]["previews"]["page"] is not None


def test_upload_failure_gives_null(folder, s3, monkeypatch, caplog):
    def fail(*a, **k):
        raise StorageError("S3 is down")
    monkeypatch.setattr(storage, "put_object", fail)
    out = previews.links(_local)
    assert all(v["previews"] == {"cover": None, "page": None} for v in out.values())
    assert all(v["expires_at"] is None for v in out.values())
    assert "S3 is down" in caplog.text


def test_s3_failure_pauses_then_retries(folder, s3, monkeypatch):
    """After a failure the picker isn't held up by S3 again for 5 minutes; then it retries."""
    tries = []
    def fail(*a, **k):
        tries.append(a[0])
        raise StorageError("S3 is down")
    monkeypatch.setattr(storage, "put_object", fail)
    previews.links(_local)
    assert len(tries) == 1                      # the first failure pauses the rest
    previews.links(_local)
    assert len(tries) == 1
    monkeypatch.undo()
    monkeypatch.setattr(settings, "aws_bucket", "test-bucket")
    monkeypatch.setattr(designs, "TEMPLATES_DIR", folder)
    later = datetime.now(timezone.utc) + timedelta(minutes=6)
    monkeypatch.setattr(previews, "_now", lambda: later)
    assert previews.links(_local)["blocks"]["previews"]["cover"] is not None


def test_local_links_without_bucket(folder, monkeypatch):
    monkeypatch.setattr(settings, "aws_bucket", "")
    out = previews.links(_local)
    assert out["blocks"] == {"previews": {"cover": "http://local/blocks/cover.png",
                                          "page": "http://local/blocks/page.png"},
                             "expires_at": None}


def test_designs_endpoint_carries_previews(folder, monkeypatch):
    monkeypatch.setattr(settings, "aws_bucket", "")
    body = client.get("/dashboard-report/designs").json()
    assert [d["key"] for d in body] == ["radial_tiles", "triangles", "mosaic", "blocks"]
    blocks = body[-1]
    assert len(blocks["colours"]) == 4 and blocks["expires_at"] is None
    assert blocks["previews"]["cover"].endswith("/dashboard-report/designs/blocks/cover.png")
    got = client.get(blocks["previews"]["cover"])
    assert got.status_code == 200 and got.headers["content-type"] == "image/png"
    assert got.content == (folder / "designs" / "blocks" / "preview-cover.png").read_bytes()


def test_local_route_refuses_other_files(folder):
    assert client.get("/dashboard-report/designs/blocks/tokens.png").status_code == 404
    assert client.get("/dashboard-report/designs/nope/cover.png").status_code == 404
    assert client.get("/dashboard-report/designs/blocks/..%2Ftokens.png").status_code == 404


def test_uploads_when_bucket_check_is_forbidden(folder, s3, monkeypatch):
    """Without s3:ListBucket, S3 answers 403 for a missing object: upload anyway."""
    def forbidden(_key):
        raise StorageError("Could not check: 403 Forbidden")
    monkeypatch.setattr(storage, "has_object", forbidden)
    out = previews.links(_local)
    assert out["blocks"]["previews"]["cover"] is not None
    assert s3.list_objects_v2(Bucket="test-bucket", Prefix="nimbli-reports/designs/")["KeyCount"] == 8
