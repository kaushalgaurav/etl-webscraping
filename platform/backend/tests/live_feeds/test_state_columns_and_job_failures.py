"""Found in the end-to-end test of 2026-11-25: a feed figure named with '%' broke the
merge, and the failed merge job then stayed 'running' for ever."""
import itertools
from datetime import datetime, timezone

from app.helpers.dataframe import snake_case
from app.models import Job, WebMaster, WebTable
from app.modules.jobs import service as jobs
from app.modules.live_feeds import state_dashboard
from app.modules.merging.web_join import web_column

_surveys = itertools.count(3900)
AS_OF = datetime(2026, 11, 25, 3, tzinfo=timezone.utc)
TABLE = "% ABHAs Created Vs Est. Population (census-2022)"
FIGURE = "Pop. — % ABHAs Created Vs Est. Population (census-2022)"


def test_state_columns_are_named_like_the_district_columns(db):
    s = next(_surveys)
    t = WebTable(survey_id=s, name=TABLE, page_url="https://x", source_locator={}, kind="feed",
                 level="state", status="cleaned", indicator_meta={"value": {"name": FIGURE, "kind": "count"}})
    db.add(t); db.commit()
    db.add(WebMaster(survey_id=s, web_table_id=t.id, state_id=10, state_name="Bihar", year="2026-2027",
                     indicator=FIGURE, value=5.0, level="state", place_key="s:10", as_of=AS_OF))
    db.commit()
    expected = snake_case(web_column(TABLE, FIGURE))   # the dashboard_master column for the same figure
    frame = state_dashboard.state_frame(db, s)
    assert expected in frame.columns
    assert all(c == c.lower() and " " not in c and "%" not in c for c in frame.columns)
    assert state_dashboard.column_kinds(db, s) == {expected: "count"}
    assert state_dashboard.build(db, s) == 1


def test_a_job_that_breaks_its_session_is_still_recorded_as_failed(db, monkeypatch):
    job = Job(job_type="merge", status="queued")
    db.add(job); db.commit()

    def broken_merge(session, j, payload):
        session.add(Job(id=j.id, job_type="merge"))  # same primary key: the flush fails
        session.flush()

    monkeypatch.setattr(jobs, "_run_merge_job", broken_merge)
    jobs._run(job.id, {})
    db.expire_all()
    done = db.get(Job, job.id)
    assert done.status == "failed" and done.finished_at is not None and done.error
