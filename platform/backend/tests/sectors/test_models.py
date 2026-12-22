"""The sector tables (app/models/sectors.py) and their migrations."""
import importlib.util
import json
import uuid
from pathlib import Path

import pytest
from sqlalchemy import create_engine, inspect, text

VERSIONS = Path(__file__).resolve().parents[2] / "alembic" / "versions"
TABLES = ("sec_sectors", "sec_data", "sec_files", "sec_values")
NOW = "2026-12-22 12:00:00"


def test_values_are_indexed_by_build_figure_and_place():
    from app.models.sectors import SecValue

    cols = [tuple(c.name for c in ix.columns) for ix in SecValue.__table__.indexes]
    assert ("job_id", "figure_key", "place") in cols


@pytest.fixture
def migrate(tmp_path):
    """run(file, "upgrade" | "downgrade") on a throwaway SQLite file; `migrate.engine` reads it."""
    from alembic.migration import MigrationContext
    from alembic.operations import Operations

    engine = create_engine(f"sqlite:///{(tmp_path / 'm.db').as_posix()}")

    def run(name, step):
        spec = importlib.util.spec_from_file_location("migration", VERSIONS / name)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        with engine.begin() as conn, Operations.context(MigrationContext.configure(conn)):
            getattr(module, step)()

    run.engine = engine
    run("c5d8e2a7f914_sector_insights_tables.py", "upgrade")
    return run


def test_the_migrations_make_the_tables_the_models_describe(migrate):
    from app.db.base import Base
    import app.models  # noqa: F401

    migrate("e8b3f6a1d942_sector_data.py", "upgrade")
    insp = inspect(migrate.engine)
    for table in TABLES:
        migrated = {c["name"]: (c["nullable"], str(c["type"]).split("(")[0]) for c in insp.get_columns(table)}
        model = {c.name: (c.nullable, str(c.type.compile(migrate.engine.dialect)).split("(")[0])
                 for c in Base.metadata.tables[table].columns}
        assert migrated == model, table
        assert {tuple(i["column_names"]) for i in insp.get_indexes(table)} >= \
            {tuple(c.name for c in i.columns) for i in Base.metadata.tables[table].indexes}


def test_a_sectors_files_and_dashboard_move_to_one_data_and_back(migrate):
    model = {"summary": {"figures": {"count": 12}, "places": {"count": 32}, "years": {"first": "2010", "last": "2023", "count": 14}}}
    add = text("INSERT INTO sec_files (external_id, created_at, updated_at, sector_id, upload_id, position, name, size, storage, status) "
               "VALUES (:k, :n, :n, :s, 'u', 1, :name, 5, 'local', :status)")
    with migrate.engine.begin() as c:
        for i, job, m in ((1, "job1", json.dumps(model)), (2, None, None)):
            c.execute(text("INSERT INTO sec_sectors (id, name, topic, current_job_id, last_job_id, model, assistant_answers, created_at, updated_at) "
                           "VALUES (:i, 'S', 'health', :j, :j, :m, '{}', :n, :n)"), {"i": i, "j": job, "m": m, "n": NOW})
        for name, status in (("ihme_data.xlsx", "replaced"), ("ihme_data.xlsx", "uploaded")):
            c.execute(add, {"k": uuid.uuid4().hex, "n": NOW, "s": 1, "name": name, "status": status})
    migrate("e8b3f6a1d942_sector_data.py", "upgrade")
    with migrate.engine.connect() as c:
        [d] = c.execute(text("SELECT * FROM sec_data")).mappings().all()          # sector 2 had nothing to move
        assert (d["sector_id"], d["name"], d["topic"], d["current_job_id"], d["last_job_id"]) == (1, "ihme data", "health", "job1", "job1")
        assert json.loads(d["model"]) == model
        assert json.loads(d["about"]) == {"figures": 12, "places": 32, "first": "2010", "last": "2023"}
        assert {r[0] for r in c.execute(text("SELECT data_id FROM sec_files"))} == {d["id"]}
    migrate("e8b3f6a1d942_sector_data.py", "downgrade")
    with migrate.engine.connect() as c:
        rows = c.execute(text("SELECT id, current_job_id, model FROM sec_sectors ORDER BY id")).all()
    assert rows[0][:2] == (1, "job1") and json.loads(rows[0][2]) == model and rows[1][1] is None
    assert "sec_data" not in inspect(migrate.engine).get_table_names()
