"""Swagger (/docs) text shared by every router: the overview, tag order, error shape.

The frontend guide (docs/frontend-guide.md) is the long form; this keeps /docs
saying the same things next to each endpoint. Documentation only: nothing here
changes what an endpoint does.
"""
from pydantic import BaseModel, Field

APP_DESCRIPTION = """
Backend for the Nimbli portal: fetch Census / HMIS / website data into a survey, clean it,
merge it, refresh it on a schedule, report on it and ask Nima (the assistant) about it.

The long-form guide for the portal screens is `docs/frontend-guide.md` in the backend repo.

### Base URL
Deployed under `/etl`: `POST /scrape/scan` means `POST https://<host>/etl/scrape/scan`.

### Signed note on every call, no partner
- Every call needs `Authorization: Bearer <note>`: a short-lived note signed by the portal
  (Laravel), naming the person, their role, the survey and view/edit access. The backend refuses
  calls without a valid note (401) and anything outside the note's survey (403), with
  `{"detail", "code"}`. Contract, codes and a test note: `docs/service-auth-contract.md`.
- The `user_id` query parameter on `/agent/...` calls is read only while the portal moves to
  notes; the person is taken from the note.
- **Do not send `partner_id`.** White-label is postponed; every request works on Nimbli's data
  and responses don't contain `partner_id`.

### Survey
`survey_id` (integer) is the survey the user is working in. Website saves, tables, merges,
refreshes and chats all belong to one survey.

### Errors
```json
{ "detail": "No such Website table." }
```
For `422` (bad input) `detail` is a **list** of `{loc, msg, type}`: show `loc` (without its
first item) + `msg`.

| Status | Meaning |
|---|---|
| 200 / 201 / 204 | OK (204 = no body) |
| 202 | Accepted: work started in the background; you get a **job** or **run** to poll |
| 404 | Not found (or belongs to someone else) |
| 409 | Conflict: already running, already decided, already saved, name taken |
| 422 | Bad input |
| 503 | Nima (the assistant) is unavailable right now |

### Background jobs
Long work (Website search, Website save, Merge, state reports) never runs inside the request.
The endpoint returns **202** with a job. Poll `GET /jobs/{id}` every ~2 seconds until `status`
is `succeeded` (details in `result`) or `failed` (`error` is human-readable). While `queued` /
`running`, show `progress` (a sentence such as "Reading file 3 of 12"). Stop polling when the
user leaves the screen.

### Dates
ISO 8601, normally with an offset (`2026-11-27T15:28:35+05:30`). One without an offset is
**UTC**. Show them in the user's local time.
"""

# Swagger lists sections in this order: the guide's screens first.
OPENAPI_TAGS = [
    {"name": "jobs", "description": "Background work: poll `GET /jobs/{id}` after any 202."},
    {"name": "website scraping", "description":
        "**Fetch Data → Website.** Paste a page link (`POST /scrape/scan`), review what was found "
        "(`GET /scrape/scans/{scan_id}`), tick tables and save them to the survey "
        "(`POST /scrape/scans/{scan_id}/import`). Nothing is stored in the survey before the save; "
        "unsaved searches expire after 24 hours."},
    {"name": "warehouse", "description":
        "Raw / clean / master layers per source (`census`, `hmis`, `web`). "
        "**Fetched Data → Website tables** uses the `/warehouse/web/...` routes: list saved tables, "
        "clean them (`clean` then `master`), rename them."},
    {"name": "merging", "description":
        "**Merge Data.** Joins a survey's Census, HMIS and Website tables on district "
        "(+ year for HMIS and Website) into `dashboard_master`."},
    {"name": "workflows", "description":
        "**Auto refresh.** One scheduled refresh per survey: fetch → clean/master → merge → KPIs → "
        "compare with the last run → PDF report."},
    {"name": "assistant", "description":
        "**Nima**, the assistant chat. Answers from stored data (every number is checked) and "
        "proposes changes that do nothing until the user presses Approve. Every call needs "
        "`user_id`."},
    {"name": "dashboard-report", "description":
        "Dashboard overview (cards, trend, map, movers, insights) and one PDF per state."},
]


class ErrorOut(BaseModel):
    detail: str = Field(description="Human-readable message; show it as is.",
                        examples=["No such Website table."])


_DEFAULT_TEXT = {
    400: "Bad request.",
    404: "Not found (or belongs to someone else).",
    409: "Conflict: already running, already decided, already saved, or name taken.",
    422: "Bad input. `detail` is a string for a rule the server checks, or a list of "
         "`{loc, msg, type}` for a field that failed validation.",
    503: "Nima is unavailable right now.",
}


def errors(**codes: str) -> dict:
    """`responses=` entries for Swagger, e.g. errors(e404="Scan expired or deleted.")."""
    out = {}
    for key, text in codes.items():
        code = int(key.lstrip("e"))
        entry = {"description": text or _DEFAULT_TEXT.get(code, "")}
        if code != 422:  # FastAPI already documents 422's list shape
            entry["model"] = ErrorOut
        out[code] = entry
    return out


def example(value, description: str = "OK") -> dict:
    """A 200 `responses=` entry carrying an example body, for endpoints returning plain dicts."""
    return {"description": description, "content": {"application/json": {"example": value}}}
