"""One-time fix for data saved while 11 pairs of districts shared an id (2026-12-08).

The district list used to make a district's id by gluing the state and district
codes together as text, so J&K (1) + Ganderbal (11) and Sikkim (11) + North
District (1) were both 111, and every merge joined them as one place. The list
now gives the district of the 2-digit state code `state_id * 1000 + district_id`
(North District = 11001). Data saved before still carries the old ids.

What this does, in order (nothing without --apply):
  1. In census_clean, hmis_clean and web_clean: rows with an old shared id whose
     own state is the moved one get the new id. Rows of the other state keep theirs.
  2. Rebuilds the master layers of the surveys touched, from the corrected clean
     data, with the same code as the Master button (no custom Clean steps involved).
     Website tables one by one, only those already cleaned.
  3. Merges each survey whose data held a shared id again, with the settings of its
     last successful merge, as a merge job run inside this script (the same job the Merge
     button queues; no HTTP, so the server's login check doesn't apply). Surveys merged only by Auto refresh are listed:
     run their refresh, or merge them from the Merge page.

    venv/bin/python scripts/fix_district_ids.py                  # report only
    venv/bin/python scripts/fix_district_ids.py --apply          # fix + rebuild + merge

Auto refresh history (metric_snapshots) is not changed: its district rows hold no
state, so those 11 districts' history starts again from the next refresh.
"""
import argparse
import sys
from pathlib import Path

from sqlalchemy import inspect, text
from sqlalchemy.orm import Session

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.constants import district_crosswalk  # noqa: E402

CLEAN_TABLES = ("census_clean", "hmis_clean", "web_clean")


def moved_ids() -> list[dict]:
    """[{old, new, state_id, district, state}] for the districts that got a new id."""
    out = []
    for _, e in district_crosswalk._all_entries():
        if e["unique_id"] == e["state_id"] * 1000 + e["district_id"]:
            out.append({"old": int(f"{e['state_id']}{e['district_id']}"), "new": e["unique_id"],
                        "state_id": e["state_id"], "district": e["district"], "state": e["state"]})
    return out


def _as_id(value) -> int | None:
    """111, 111.0, "111" or "111.0" -> 111; anything else -> None."""
    try:
        number = float(str(value).strip())
    except (TypeError, ValueError):
        return None
    return int(number) if number.is_integer() else None


def _has(db: Session, table: str) -> bool:
    return inspect(db.connection()).has_table(table)


def plan(db: Session) -> dict:
    """What --apply would change; reads only."""
    moves = moved_ids()
    old_ids = sorted({m["old"] for m in moves})
    rows: dict[str, int] = {}
    surveys: dict[str, set[int]] = {t: set() for t in CLEAN_TABLES}
    web_tables: set[int] = set()
    for table in CLEAN_TABLES:
        if not _has(db, table):
            continue
        total = 0
        for m in moves:
            hits = db.execute(text(
                f"SELECT survey_id{', web_table_id' if table == 'web_clean' else ''} FROM {table} "
                "WHERE unique_id = :old AND state_id = :state"),
                {"old": m["old"], "state": m["state_id"]}).all()
            total += len(hits)
            for hit in hits:
                surveys[table].add(int(hit[0]))
                if table == "web_clean":
                    web_tables.add(int(hit[1]))
        rows[table] = total
    remerge: set[int] = set()
    if _has(db, "dashboard_master") and old_ids:
        # Compared here, not in SQL: dashboard_master's columns follow the first merge's data,
        # so unique_id is a number on one database and text ("111" or "111.0") on another,
        # and Postgres refuses text = integer.
        wanted = set(old_ids)
        for sid, uid in db.execute(text(
                "SELECT DISTINCT survey_id, unique_id FROM dashboard_master "
                "WHERE survey_id IS NOT NULL AND unique_id IS NOT NULL")):
            if _as_id(uid) in wanted and _as_id(sid) is not None:
                remerge.add(_as_id(sid))
    remerge |= set().union(*surveys.values())
    return {"moves": moves, "rows": rows, "surveys": surveys, "web_tables": sorted(web_tables),
            "remerge": sorted(remerge), "merge_requests": last_merge_requests(db, sorted(remerge))}


def last_merge_requests(db: Session, survey_ids: list[int]) -> dict[int, dict]:
    """Each survey's last successful merge request (saved by the merge job)."""
    from app.models import Job
    found: dict[int, dict] = {}
    jobs = (db.query(Job).filter(Job.job_type == "merge", Job.status == "succeeded")
            .order_by(Job.created_at.desc()).all())
    for job in jobs:
        request = (job.result or {}).get("request") or {}
        sid = request.get("survey_id")
        if sid in survey_ids and sid not in found:
            found[sid] = request
    return found


def fix_ids(db: Session) -> dict[str, int]:
    """Step 1, in one transaction: the moved state's rows get the new id."""
    changed: dict[str, int] = {}
    for table in CLEAN_TABLES:
        if not _has(db, table):
            continue
        changed[table] = sum(db.execute(text(
            f"UPDATE {table} SET unique_id = :new WHERE unique_id = :old AND state_id = :state"),
            {"new": m["new"], "old": m["old"], "state": m["state_id"]}).rowcount
            for m in moved_ids())
    db.commit()
    return changed


def rebuild_masters(db: Session, todo: dict) -> list[str]:
    """Step 2: the same code as the Master button, for what step 1 touched."""
    from app.models import WebTable
    from app.modules.census_warehouse import service as census
    from app.modules.hmis_warehouse import service as hmis
    from app.modules.web_warehouse import service as web
    done = []
    for sid in sorted(todo["surveys"]["census_clean"]):
        census.build_master(db, survey_id=sid)
        done.append(f"census master of survey {sid}")
    for sid in sorted(todo["surveys"]["hmis_clean"]):
        hmis.build_master(db, survey_id=sid)
        done.append(f"hmis master of survey {sid}")
    for table in db.query(WebTable).filter(WebTable.id.in_(todo["web_tables"])).all():
        if table.status != "cleaned":  # rebuilding it would empty its master rows
            done.append(f"SKIPPED Website table '{table.name}' (survey {table.survey_id}): not "
                        "cleaned; clean it from the Website warehouse screen")
            continue
        web.build_master(db, survey_id=table.survey_id, table=str(table.external_id))
        done.append(f"Website master of '{table.name}' (survey {table.survey_id})")
    return done


def remerge(requests: dict[int, dict]) -> list[str]:
    """Step 3: run each survey's saved merge request as a merge job, here in this process.

    Not through the server's API: that needs the portal's signed note (spec 2026-12-16 §10),
    and whoever can run this script on the server can already read every database."""
    from app.db.session import SessionLocal
    from app.models import Job
    from app.modules.jobs import service as jobs_service

    out = []
    for sid, request in sorted(requests.items()):
        session = SessionLocal()
        try:
            job = Job(job_type="merge", status="queued", survey_id=sid, result={"request": request})
            session.add(job)
            session.commit()
            job_id = job.id
        finally:
            session.close()
        jobs_service._run(job_id, request)  # owns its own session, never raises
        session = SessionLocal()
        try:
            status = session.get(Job, job_id).status
        finally:
            session.close()
        out.append(f"survey {sid}: {status}")
    return out


def report(todo: dict) -> None:
    print("Districts that got a new id:")
    for m in todo["moves"]:
        print(f"  {m['district']} ({m['state']}): {m['old']} -> {m['new']}")
    print("\nCleaned rows to correct:", todo["rows"] or "none")
    for table, sids in todo["surveys"].items():
        if sids:
            print(f"  {table}: surveys {sorted(sids)}")
    print("Website tables to rebuild:", todo["web_tables"] or "none")
    print("Surveys to merge again:", todo["remerge"] or "none")
    missing = [s for s in todo["remerge"] if s not in todo["merge_requests"]]
    if missing:
        print(f"  no saved merge request (merged by Auto refresh?): {missing}: merge these from "
              "the Merge page or run their refresh")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--apply", action="store_true", help="make the changes (default: report only)")
    args = parser.parse_args()
    district_crosswalk.check_unique_ids()

    from app.db.session import SessionLocal
    db = SessionLocal()
    try:
        todo = plan(db)
        report(todo)
        if not args.apply:
            print("\nReport only. Run again with --apply to make these changes.")
            return 0
        print("\n1. Correcting ids:", fix_ids(db))
        print("2. Rebuilding masters:")
        for line in rebuild_masters(db, todo):
            print("  ", line)
        print("3. Merging again (in this process):")
        for line in remerge(todo["merge_requests"]):
            print("  ", line)
        print("\nDone. The merges ran above; each is also listed on the Jobs screen.")
        return 0
    finally:
        db.close()


if __name__ == "__main__":
    sys.exit(main())
