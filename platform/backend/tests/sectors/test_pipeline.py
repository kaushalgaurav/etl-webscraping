"""A build end to end (spec §5.3): read every file, unusual years, sums, estimates, then switch the
sector to the new build in one step. Nothing waits for a person."""
from pathlib import Path

from app.models import Job
from app.models.sectors import SecValue
from tests.sectors.conftest import at, saved, upload

SAMPLE = Path(__file__).with_name("fixtures") / "ihme_data.xlsx"
CSV = b"State,Year,Coverage %\nBihar,2020,50\nKerala,2020,90\n"


def test_the_sample_builds_by_itself(client, sector_id, db):
    status = upload(client, sector_id, [("ihme_data.xlsx", SAMPLE.read_bytes())])
    assert status["status"] == "ready", status
    s = status["summary"]
    used = {t["sheet"]: t for t in s["tables"]}
    assert used["Data"]["used"] and not used["Trend by Year"]["used"] and not used["State x Cause"]["used"]
    assert s["figures"]["count"] == 12
    assert s["places"]["count"] == 32 and sorted(s["places"]["not_matched"]) == \
        ["Jammu & Kashmir and Ladakh", "Other Union Territories"]
    assert s["years"] == {"first": "2010", "last": "2023", "count": 14}
    assert s["unusual"]["years"] == ["2020", "2021"]
    assert [a["kind"] for a in s["arrows"]] == ["sum"] * 10
    assert len(s["estimates"]) == 12 and all(e["method"] for e in s["estimates"])
    job_id = status["current_build"]["build_id"]
    assert db.get(Job, job_id).job_type == "sector_build"
    count = lambda kind: db.query(SecValue).filter_by(job_id=job_id, kind=kind).count()  # noqa: E731
    assert count("actual") == 5376 and count("estimate") > 0
    assert db.query(SecValue).filter_by(job_id=job_id, kind="actual", unusual=True).count() == 2 * 384


def test_a_new_build_replaces_the_old_ones_numbers(client, sector_id, db):
    first = upload(client, sector_id, [("a.csv", CSV)])["current_build"]["build_id"]
    status = upload(client, sector_id, [("b.csv", b"State,Year,Literacy %\nBihar,2020,60\nKerala,2020,94\n")])
    assert status["current_build"]["build_id"] != first
    assert db.query(SecValue).filter_by(job_id=first).count() == 0
    assert status["summary"]["figures"]["count"] == 2


def test_a_file_that_cannot_be_read_is_skipped_and_the_rest_build(client, sector_id):
    status = upload(client, sector_id, [("broken.xlsx", b"not a spreadsheet"), ("a.csv", CSV)])
    assert status["status"] == "ready"
    files = {f["name"]: f for f in status["files"]}
    assert files["broken.xlsx"]["read"]["used"] == 0 and files["broken.xlsx"]["read"]["reason"]
    assert files["a.csv"]["read"]["used"] == 1


def test_a_failed_build_keeps_the_previous_dashboard_only_while_its_files_are_there(client, sector_id, monkeypatch):
    from app.modules.uploads import storage

    upload(client, sector_id, [("a.csv", CSV)])
    real = storage.read_bytes

    def down(f):
        raise storage.UploadStorageError("S3 down")

    monkeypatch.setattr(storage, "read_bytes", down)
    client.post(f"{at(sector_id)}/rebuild")
    status = client.get(at(sector_id)).json()
    assert status["has_dashboard"] is True and status["latest_build"]["status"] == "failed"
    assert "could be read" in status["latest_build"]["error"]
    monkeypatch.setattr(storage, "read_bytes", real)
    status = upload(client, sector_id, [("a.csv", b"\x00\x01 not a table")])        # replaces the good file
    assert status["has_dashboard"] is False and status["status"] == "failed"


def test_a_failing_step_leaves_its_part_empty_and_the_build_partial(client, sector_id, monkeypatch):
    from app.modules.sectors import estimates

    def broken(*a, **k):
        raise RuntimeError("boom")

    monkeypatch.setattr(estimates, "run", broken)
    status = upload(client, sector_id, [("ihme_data.xlsx", SAMPLE.read_bytes())])
    assert status["status"] == "ready" and status["current_build"]["status"] == "partial"
    assert any("estimates" in n for n in status["summary"]["notes"])


def test_deleting_the_last_file_empties_the_sector(client, sector_id, db):
    upload(client, sector_id, [("a.csv", CSV)])
    file_id = client.get(at(sector_id)).json()["files"][0]["file_id"]
    assert client.delete(f"{at(sector_id)}/files/{file_id}").status_code == 202
    status = client.get(at(sector_id)).json()
    assert status["status"] == "empty" and status["has_dashboard"] is False
    assert saved(db, sector_id).model is None


def test_a_build_cut_off_by_a_restart_shows_as_failed(client, sector_id, db):
    from app.modules.jobs.service import reap_orphaned_jobs

    upload(client, sector_id, [("a.csv", CSV)])
    sector = saved(db, sector_id)
    cut = Job(job_type="sector_build", status="running", result={"request": {"sector_id": sector_id}})
    db.add(cut)
    db.commit()
    sector.last_job_id = cut.id
    db.commit()
    reap_orphaned_jobs(db)
    status = client.get(at(sector_id)).json()
    assert status["latest_build"]["status"] == "failed" and status["has_dashboard"] is True
    assert "restarted" in status["latest_build"]["error"]
