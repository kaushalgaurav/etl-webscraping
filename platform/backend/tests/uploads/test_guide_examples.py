"""The portal guide's Uploads examples match the real API (part 3, Review Focus 4).

Every fenced JSON block in the guide's Uploads section must parse. A block preceded by
`<!-- response: <route> -->` is an example answer: each of its keys (and the keys of the
first entry of its lists of objects) must be in the real answer from a run through the flow.
"""
import json
import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.modules.jobs import service as jobs_service
from app.modules.uploads import reading, saving
from tests.web_warehouse.helpers import new_survey

GUIDE = Path(__file__).resolve().parents[2] / "docs" / "frontend-guide.md"
CSV = b"District,Beds\nPatna,10\nGaya,12\n"
client = TestClient(app)


@pytest.fixture(autouse=True)
def no_workers(monkeypatch):
    """Jobs run inline below, so their answers can be compared too."""
    monkeypatch.setattr(jobs_service._executor, "submit", lambda *a, **k: None)


def uploads_section() -> str:
    text = GUIDE.read_text(encoding="utf-8")
    start = text.index("\n## 1a. Fetch Data → Uploads")
    end = text.index("\n## ", start + 1)
    return text[start:end]


def json_blocks(section: str) -> list[tuple[str | None, str]]:
    """(route named in the comment above it or None, block text) for every ```json block."""
    pattern = re.compile(r"(?:<!-- response: ([^>]+?) -->\s*\n)?```json\n(.*?)\n[ \t]*```", re.S)
    return [(m.group(1), m.group(2)) for m in pattern.finditer(section)]


def real_answers(db) -> dict:
    """One file through the whole flow (stored locally), keeping each answer the guide shows."""
    created = client.post("/uploads", json={"files": [{"name": "district_data.csv",
                                                       "size": len(CSV)}]})
    assert created.status_code == 201, created.text
    made = created.json()
    upload_id, link = made["upload_id"], made["files"][0]["upload"]
    assert client.post(link["url"], files={"file": ("district_data.csv", CSV)}).status_code == 204
    started = client.post(f"/uploads/{upload_id}/start", json={"skip": []})
    assert started.status_code == 202, started.text
    reading.run_read(db, upload_id, lambda _m: None)
    review = client.get(f"/uploads/{upload_id}").json()
    finding = review["tables"][0]["finding_id"]
    rows = client.get(f"/uploads/{upload_id}/findings/{finding}/rows").json()
    survey_id = new_survey()
    items = [{"finding_id": finding, "place_column": "District", "state_name": "Bihar",
              "year": "2019-2020"}]
    saving.claim_for_import(db, upload_id, items)
    saved = saving.run_import(db, upload_id, survey_id, items)
    listed = client.get("/warehouse/upload/tables", params={"survey_id": survey_id}).json()
    return {"POST /uploads": made, "POST /uploads/{upload_id}/start": started.json(),
            "GET /uploads/{upload_id}": review,
            "GET /uploads/{upload_id}/findings/{finding_id}/rows": rows,
            "upload_import result": saved, "GET /warehouse/upload/tables": listed}


def missing_keys(example, real, path="") -> list[str]:
    """Keys the example shows that the real answer lacks (first entries of lists only)."""
    if isinstance(example, list) and isinstance(real, list):
        return missing_keys(example[0], real[0], path + "[0]") if example and real else []
    if not (isinstance(example, dict) and isinstance(real, dict)):
        return []
    out = []
    for key, value in example.items():
        if key not in real:
            out.append(f"{path}.{key}")
        else:
            out += missing_keys(value, real[key], f"{path}.{key}")
    return out


def s3_links() -> dict:
    """`POST /uploads` with a bucket: the answer production gives (S3's form fields)."""
    created = client.post("/uploads", json={"files": [{"name": "district_data.csv",
                                                       "size": len(CSV)}]})
    assert created.status_code == 201, created.text
    return created.json()


def test_guide_examples_match_api(db, monkeypatch, request):
    blocks = json_blocks(uploads_section())
    assert blocks, "the Uploads section has no JSON examples"
    for _, text in blocks:
        json.loads(text)                      # every example is valid JSON
    named = {route: json.loads(text) for route, text in blocks if route}
    real = real_answers(db)
    request.getfixturevalue("bucket")       # now with a bucket, for S3's link fields
    real["POST /uploads"] = s3_links()
    assert {"POST /uploads", "GET /uploads/{upload_id}"} <= set(named)
    assert set(named) <= set(real), set(named) - set(real)
    for route, example in named.items():
        assert not missing_keys(example, real[route]), (route, missing_keys(example, real[route]))


def test_guide_states_what_the_portal_needs():
    """Final review: statements the Laravel team would otherwise get wrong."""
    section = uploads_section()
    assert "Use it as a plain link" not in section
    assert "forwarding prefix" in section          # link / file_link are paths under our API
    assert "<Message>" in section                  # the example shows S3's message, not its XML
    assert "no Download CSV" in section            # uploads have no download route
    assert "| 503 |" in section                    # storage unreachable
    assert "This upload was saved" in section      # rows after Save give 409
    assert "start over with `POST /uploads`" in section  # links expire after 15 minutes
    assert "live feed" in section                  # merge rule's exception
    assert "Errors are 404 and 409" not in section
