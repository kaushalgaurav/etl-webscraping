"""Schema migration and first-boot seeding."""
from pathlib import Path

from alembic import command
from alembic.config import Config

from app.core.config import BACKEND_DIR
from app.db.session import SessionLocal

ALEMBIC_INI = BACKEND_DIR / "alembic.ini"


def _alembic_config() -> Config:
    config = Config(str(ALEMBIC_INI))
    # Paths in alembic.ini are relative to the backend directory, which is not
    # necessarily the working directory the app was started from.
    config.set_main_option("script_location", str(Path(BACKEND_DIR) / "alembic"))
    return config


def run_migrations() -> None:
    """Bring the schema to head.

    Migrations rather than `Base.metadata.create_all()`: create_all builds the
    tables but writes no alembic_version row, so a fresh database would then
    reject `alembic upgrade head` with "table already exists" — the schema
    would exist while Alembic believed nothing had run. Running the migrations
    here means one path to a schema, whether the database is new or old.

    Only the ORM tables are covered. The warehouse layers (census_raw,
    hmis_master, dashboard_master, ds_*) are shaped by whatever the source
    supplies and are created at ingest time.
    """
    command.upgrade(_alembic_config(), "head")


def init_db() -> None:
    #run_migrations()

    # Load the version-controlled source registry (no-op once populated).
    from app.modules.jobs.service import reap_orphaned_jobs
    from app.modules.sources.service import seed_sources

    # A district list where two districts share an id would make every merge join
    # them as one place: stop here instead.
    from app.constants.district_crosswalk import check_unique_ids
    check_unique_ids()

    db = SessionLocal()
    try:
        seed_sources(db)
        orphaned = reap_orphaned_jobs(db)
        if orphaned:
            print(f"[startup] marked {orphaned} interrupted job(s) as failed")
        # Website tab: a restart kills a running Search or Save, and unsaved
        # scans past their hold are deleted (rows and staged files).
        from app.modules.scraping import service as scraping_service

        scraping_service.startup_cleanup(db)
        # File uploads: unsaved batches past their hold are deleted (rows and staging, never S3).
        from app.modules.uploads import service as uploads_service

        uploads_service.startup_cleanup(db)
        _reap_agent_actions(db)
        _reap_forecast_runs(db)
    finally:
        db.close()


def _reap_agent_actions(db) -> None:
    """Nima: a change cut off by a restart is marked failed, never left "applying"."""
    from sqlalchemy.exc import SQLAlchemyError

    from app.modules.agent.actions import reap_interrupted
    try:
        stuck = reap_interrupted(db)
    except SQLAlchemyError:  # the agent tables' migration isn't applied yet
        db.rollback()
        return
    if stuck:
        print(f"[startup] marked {stuck} interrupted assistant change(s) as failed")


def _reap_forecast_runs(db) -> None:
    """Predictive estimates: a run cut off by a restart is marked failed and queued again."""
    from sqlalchemy.exc import SQLAlchemyError

    from app.modules.forecast import job, store
    try:
        stuck = store.reap_interrupted(db)
    except SQLAlchemyError:  # the forecast tables' migration isn't applied yet
        db.rollback()
        print("[startup] warning: forecast tables missing (run alembic upgrade head)")
        return
    if stuck:
        print(f"[startup] marked {len(stuck)} interrupted forecast run(s) as failed; queued them again")
        job.resume_interrupted(db, stuck)
