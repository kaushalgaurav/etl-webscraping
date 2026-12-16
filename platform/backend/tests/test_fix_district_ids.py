"""scripts/fix_district_ids.py: data saved while two districts shared an id (2026-12-08)."""
import importlib.util
from pathlib import Path

from app.models import Job, WebClean, WebMaster, WebTable

_SPEC = importlib.util.spec_from_file_location(
    "fix_district_ids", Path(__file__).resolve().parents[1] / "scripts" / "fix_district_ids.py")
fix = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(fix)

SURVEY = 9301


def _cleaned_table(db):
    """A cleaned Website table holding Ganderbal (J&K) and North District (Sikkim), both
    saved with the old shared id 111."""
    table = WebTable(survey_id=SURVEY, name="Pair", page_url="https://x.example/p",
                     source_locator={"n": "pair"}, status="cleaned")
    db.add(table); db.flush()
    for state, state_id, district, value in (("Jammu & Kashmir", 1, "Ganderbal", 5.0),
                                             ("Sikkim", 11, "North District", 7.0)):
        db.add(WebClean(survey_id=SURVEY, web_table_id=table.id, state_name=state,
                        state_id=state_id, district_name=district, unique_id=111, matched=True,
                        year="2026-2027", indicator="Cards", value=value))
    db.commit()
    return table


def test_moved_ids_are_the_eleven_two_digit_state_districts():
    moves = {(m["district"], m["old"], m["new"]) for m in fix.moved_ids()}
    assert len(moves) == 11
    assert ("North District", 111, 11001) in moves and ("Kannur", 322, 32002) in moves


def test_report_then_fix_only_the_moved_states_rows_then_rebuild(db):
    table = _cleaned_table(db)
    todo = fix.plan(db)
    assert todo["rows"]["web_clean"] >= 1 and table.id in todo["web_tables"]
    assert SURVEY in todo["remerge"]
    before = {r.district_name: r.unique_id for r in db.query(WebClean).filter_by(web_table_id=table.id)}
    assert before == {"Ganderbal": 111, "North District": 111}  # the report changed nothing

    fix.fix_ids(db)
    after = {r.district_name: r.unique_id for r in db.query(WebClean).filter_by(web_table_id=table.id)}
    assert after == {"Ganderbal": 111, "North District": 11001}

    done = fix.rebuild_masters(db, {"surveys": {"census_clean": set(), "hmis_clean": set(),
                                                "web_clean": {SURVEY}}, "web_tables": [table.id]})
    assert any("Pair" in line for line in done)
    keys = {r.place_key: r.value for r in db.query(WebMaster).filter_by(web_table_id=table.id)}
    assert keys == {"d:111": 5.0, "d:11001": 7.0}  # two places again, not one


def test_a_table_not_cleaned_is_skipped_not_emptied(db):
    table = _cleaned_table(db)
    table.status = "saved"
    db.commit()
    done = fix.rebuild_masters(db, {"surveys": {"census_clean": set(), "hmis_clean": set(),
                                                "web_clean": set()}, "web_tables": [table.id]})
    assert done and done[0].startswith("SKIPPED")


def test_last_successful_merge_request_per_survey(db):
    db.add_all([Job(job_type="merge", status="succeeded",
                    result={"request": {"survey_id": SURVEY, "connectors": ["census"]}}),
                Job(job_type="merge", status="failed",
                    result={"request": {"survey_id": SURVEY, "connectors": ["broken"]}})])
    db.commit()
    assert fix.last_merge_requests(db, [SURVEY])[SURVEY]["connectors"] == ["census"]


def test_remerge_runs_in_process(db, monkeypatch):
    """The merges run inside the script (no HTTP), so the server's login check doesn't apply."""
    from app.db.session import SessionLocal
    from app.modules.jobs import service as jobs_service

    ran = []

    def fake_run(job_id, payload=None):
        ran.append(job_id)
        session = SessionLocal()
        try:
            session.get(Job, job_id).status = "succeeded"
            session.commit()
        finally:
            session.close()

    monkeypatch.setattr(jobs_service, "_run", fake_run)
    request = {"survey_id": 5, "connectors": ["census", "hmis"]}
    assert fix.remerge({5: request}) == ["survey 5: succeeded"]
    job = db.get(Job, ran[0])
    assert job.job_type == "merge" and job.survey_id == 5
    assert job.result["request"] == request
