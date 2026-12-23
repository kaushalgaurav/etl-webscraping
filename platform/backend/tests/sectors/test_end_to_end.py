"""Stage 1 end to end through the API, with real signed notes (spec §8): upload the sample, and the
dashboard and estimates appear with nobody approving anything."""
import re
from pathlib import Path

from tests.auth.notes import KEYS_SETTING, sign

SAMPLE = Path(__file__).with_name("fixtures") / "ihme_data.xlsx"
GUIDE = Path(__file__).resolve().parents[2] / "docs" / "sectors-frontend-guide.md"


def note(sector, access="edit", role="user"):
    return {"Authorization": "Bearer " + sign(survey=None, sector=sector, access=access, role=role)}


def test_upload_to_dashboard_with_no_person_in_between(client, sector_id, monkeypatch):
    from app.core.config import settings

    monkeypatch.setattr(settings, "auth_mode", "enforce")
    monkeypatch.setattr(settings, "auth_public_keys", KEYS_SETTING)
    s, edit, view = sector_id, note(sector_id), note(sector_id, "view")
    assert client.put(f"/sectors/{s}", json={"name": "Maternal health, IHME", "topic": "health"},
                      headers=edit).status_code == 200
    body = client.post(f"/sectors/{s}/uploads", json={"files": [{"name": "ihme_data.xlsx",
                                                                 "size": SAMPLE.stat().st_size}]}, headers=edit).json()
    url = body["files"][0]["upload"]["url"].replace("http://testserver", "").split("/etl", 1)[-1]
    assert client.post(url, files={"file": ("ihme_data.xlsx", SAMPLE.read_bytes())}, headers=edit).status_code == 204
    assert client.post(f"/sectors/{s}/uploads/{body['upload_id']}/start", headers=view).status_code == 403
    assert client.post(f"/sectors/{s}/uploads/{body['upload_id']}/start", headers=edit).status_code == 202

    data = body["data_id"]
    [listed] = client.get(f"/sectors/{s}", headers=view).json()["data"]
    assert (listed["data_id"], listed["name"], listed["status"]) == (data, "ihme data", "ready")
    assert listed["about"] == {"figures": 12, "places": 32, "first": "2010", "last": "2023"}
    status = client.get(f"/sectors/{s}/data/{data}", headers=view).json()
    assert status["status"] == "ready"
    summary = status["summary"]
    assert [t["sheet"] for t in summary["tables"] if t["used"]] == ["Data"]
    assert summary["figures"]["count"] == 12 and summary["places"]["count"] == 32
    assert summary["unusual"]["years"] == ["2020", "2021"]
    assert len(summary["arrows"]) == 10 and all(e["winner"] for e in summary["estimates"])
    assert status["files"][0]["uploaded_by"] == "113"

    shown = client.post(f"/sectors/{s}/data/{data}/view", json={"place": "Bihar"}, headers=view).json()
    value = next(c for c in shown["cards"] if c["key"] == "value")
    assert value["text"] == "0.390%" and shown["figure"]["shown_as"] == "%"
    assert client.post(f"/sectors/{s + 1}/data/{data}/view", json={}, headers=view).status_code == 403
    admin = note(None, access=None, role="admin")
    assert client.get(f"/sectors/{s}/data/{data}/filters", headers=admin).status_code == 200


# No links or files screen in the portal (the user, 23 Dec): these calls are left out of the guide on purpose.
NO_SCREEN = {("DELETE", "/sectors/{sector_id}/data/{data_id}/files/{file_id}"),
             ("POST", "/sectors/{sector_id}/data/{data_id}/rebuild"), ("GET", "/sectors/{sector_id}/data/{data_id}/web")}


def test_the_guide_lists_every_sector_call_with_its_access():
    from app.core.access_rules import RULES

    text = GUIDE.read_text()
    table = {(m, p): a for m, p, a in re.findall(r"^\| (GET|POST|PUT|DELETE|PATCH) \| `([^`]+)` \| (\w+) \|", text, re.M)}
    rules = {k: v.access for k, v in RULES.items() if k[1].startswith("/sectors/") and k not in NO_SCREEN}
    assert rules == table
