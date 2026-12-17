"""The steps a person takes in the portal, as calls to our API (used by the end-to-end tests)."""
from app.modules.dashboard import context as dashboard_context
from app.modules.scraping import understand


def job(client, started) -> dict:
    """The finished job behind a 202 answer (jobs run on the spot in these tests)."""
    assert started.status_code == 202, started.text
    done = client.get(f"/jobs/{started.json()['id']}").json()
    assert done["status"] in ("succeeded", "failed"), done
    return done


def upload(client, files: dict[str, bytes]) -> dict:
    """Links → send each file → start → the reading job. Returns the review screen's answer."""
    made = client.post("/uploads", json={"files": [{"name": n, "size": len(b)} for n, b in files.items()]})
    assert made.status_code == 201, made.text
    upload_id = made.json()["upload_id"]
    for link in made.json()["files"]:
        sent = client.post(link["upload"]["url"], files={"file": (link["name"], files[link["name"]])})
        assert sent.status_code == 204, sent.text
    done = job(client, client.post(f"/uploads/{upload_id}/start"))
    assert done["status"] == "succeeded", done
    review = client.get(f"/uploads/{upload_id}")
    assert review.status_code == 200, review.text
    return review.json()


def proposal_items(review: dict, **overrides) -> list[dict]:
    """The Save items the portal sends with no form: each table's proposal, nothing typed
    (named after the table's title). `overrides` = what an admin changed by hand."""
    return [{"finding_id": t["finding_id"], "name": t["title"] or "Table",
             **understand.item_from(t["signals"]["proposal"]), **overrides}
            for t in review["tables"]]


def save(client, upload_id: str, survey_id: int, items: list[dict]) -> dict:
    """Save → the import job. Returns the finished job."""
    return job(client, client.post(f"/uploads/{upload_id}/import",
                                   json={"survey_id": survey_id, "items": items}))


def make_ready(client, survey_id: int, connector: str, table_key: str) -> None:
    """Clean then master for one saved table, as the portal does after Save."""
    for step in ("clean", "master"):
        answer = client.post(f"/warehouse/{connector}/{step}", params={"survey_id": survey_id, "table": table_key})
        assert answer.status_code == 200, answer.text


def merge(client, survey_id: int, **sources) -> dict:
    body = {"survey_id": survey_id, "connectors": sources.pop("connectors", []), **sources}
    done = job(client, client.post("/datasets/merge", json=body))
    dashboard_context.invalidate(survey_id)
    return done


def upload_to_merge(client, files: dict[str, bytes], survey_id: int, *, connectors=("census",),
                    **overrides) -> tuple[dict, dict]:
    """The whole upload path in one call: upload → Save (proposals) → Clean → master → Merge."""
    review = upload(client, files)
    saved = save(client, review["upload_id"], survey_id, proposal_items(review, **overrides))
    assert saved["status"] == "succeeded", saved
    keys = [i["upload_table_id"] for i in saved["result"]["items"]]
    for key in keys:
        make_ready(client, survey_id, "upload", key)
    merged = merge(client, survey_id, connectors=list(connectors), upload_tables=keys)
    return saved, merged
