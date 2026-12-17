"""Migration d7a3c51e9f20 moves the old wide tables into the figures bundle, checked per survey.

Each test runs the migration against its own SQLite file. SQLite is told to put its DDL inside the
transaction (Postgres always does), so a refused move can be shown to change nothing. SQLite has no
date type (a date column comes back as text), so date figures are covered by the store's tests.
"""
import importlib.util
from pathlib import Path

import pandas as pd
import pytest
from alembic.operations import Operations
from alembic.runtime.migration import MigrationContext
from sqlalchemy import create_engine, event, inspect, text

from app.modules.merging import store

ROOT = Path(__file__).resolve().parents[2]
MASTER, STATE = "dashboard_master", "dashboard_state"


def _migration():
    path = ROOT / "alembic/versions/d7a3c51e9f20_dashboard_figures_bundle.py"
    spec = importlib.util.spec_from_file_location("bundle_migration", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def engine(tmp_path):
    engine = create_engine(f"sqlite:///{(tmp_path / 'migrate.db').as_posix()}")

    @event.listens_for(engine, "connect")
    def _no_implicit_transactions(dbapi_connection, _record):
        dbapi_connection.isolation_level = None

    @event.listens_for(engine, "begin")
    def _begin(connection):
        connection.exec_driver_sql("BEGIN")

    yield engine
    engine.dispose()


def run(engine, step: str) -> None:
    module = _migration()
    with engine.begin() as conn:
        with Operations.context(MigrationContext.configure(conn)):
            getattr(module, step)()


def old_master() -> pd.DataFrame:
    return pd.DataFrame({
        "unique_id": [1028.0, 1034.0, 1028.0], "year": ["2019-2020", None, "2019-2020"],
        "survey_id": [5, 5, 7], "_dataset_id": ["a", "a", "b"],
        "_ingested_at": pd.to_datetime(["2026-12-01 10:00"] * 3),
        "deliveries_hmis": [10.0, None, 3.0], "district_name_census": ["Patna", "Gaya", None],
        "only7_web": [None, None, 9.5],
    })


def old_state() -> pd.DataFrame:
    return pd.DataFrame({"state_id": [10.0, 18.0], "state_name": ["Bihar", "Assam"],
                         "year": ["2026-2027"] * 2, "survey_id": [5, 5], "_dataset_id": ["s", "s"],
                         "_ingested_at": pd.to_datetime(["2026-12-01"] * 2),
                         "web_nha_cards_cards": [100.0, 50.0]})


def put_old(engine, master=None, state=None):
    for name, frame in ((MASTER, master), (STATE, state)):
        if frame is not None:
            frame.to_sql(name, engine, index=False)


def tables(engine) -> set[str]:
    with engine.connect() as conn:
        return set(inspect(conn).get_table_names())


def test_upgrade_moves_every_survey(engine):
    put_old(engine, old_master(), old_state())
    run(engine, "upgrade")
    assert tables(engine) == {MASTER, STATE}
    with engine.connect() as conn:
        assert {c["name"] for c in inspect(conn).get_columns(MASTER)} == \
            {"id", *store.ADDRESS[MASTER], "figures"}
        old = old_master()
        for s in (5, 7):
            assert store.compare(old[old.survey_id == s], store.read(conn, MASTER, survey_id=s)) == []
        assert "only7_web" not in store.read(conn, MASTER, survey_id=5).columns
        assert store.compare(old_state(), store.read(conn, STATE, survey_id=5)) == []


def test_text_unique_ids_become_numbers(engine):
    frame = old_master()
    frame["unique_id"] = ["1028.0", "1034", "1028"]
    put_old(engine, frame)
    run(engine, "upgrade")
    with engine.connect() as conn:
        assert list(store.read(conn, MASTER, survey_id=5)["unique_id"]) == [1028.0, 1034.0]


def test_bad_id_stops_and_changes_nothing(engine):
    frame = old_master()
    frame["unique_id"] = ["1028", "abc", "1028"]
    put_old(engine, frame, old_state())
    with pytest.raises(RuntimeError) as e:
        run(engine, "upgrade")
    assert "abc" in str(e.value) and "Nothing was changed" in str(e.value)
    assert tables(engine) == {MASTER, STATE}
    with engine.connect() as conn:
        assert "figures" not in {c["name"] for c in inspect(conn).get_columns(MASTER)}
        assert conn.execute(text("SELECT count(*) FROM dashboard_master")).scalar() == 3


def test_mismatch_stops_and_changes_nothing(engine, monkeypatch):
    put_old(engine, old_master())
    module = _migration()
    monkeypatch.setattr(module, "_compare", lambda old, new: ["deliveries_hmis: 1 value(s) differ"])
    with pytest.raises(RuntimeError, match="deliveries_hmis: 1 value"), engine.begin() as conn:
        with Operations.context(MigrationContext.configure(conn)):
            module.upgrade()
    assert tables(engine) == {MASTER}
    with engine.connect() as conn:
        assert "figures" not in {c["name"] for c in inspect(conn).get_columns(MASTER)}


def test_rows_without_survey_skipped(engine, capsys):
    frame = old_master()
    frame["survey_id"] = [5, 5, None]
    put_old(engine, frame)
    run(engine, "upgrade")
    with engine.connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM dashboard_master")).scalar() == 2
    assert "1 row(s) with no survey_id" in capsys.readouterr().out
    # kept aside, never dropped for good (review 2026-12-16)
    with engine.connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM dashboard_master_unsurveyed")).scalar() == 1
        assert conn.execute(text("SELECT survey_id FROM dashboard_master_unsurveyed")).scalar() is None


def test_each_survey_reads_only_the_columns_it_fills(engine):
    """The old tables are shared and wide (up to ~1,500 columns): reading every column for every
    survey took GBs on a real database (review 2026-12-16)."""
    put_old(engine, old_master())
    seen = []
    event.listen(engine, "before_cursor_execute", lambda *a: seen.append(a[2]))
    run(engine, "upgrade")
    reads = [q for q in seen if "dashboard_master_wide_old" in q and "survey_id =" in q and "count(" not in q]
    survey_5 = [q for q in reads if "only7_web" not in q]
    assert survey_5 and any("deliveries_hmis" in q for q in survey_5)
    with engine.connect() as conn:
        assert store.compare(old_master()[lambda f: f.survey_id == 7], store.read(conn, MASTER, survey_id=7)) == []


def test_upgrade_on_empty_database(engine):
    run(engine, "upgrade")
    assert tables(engine) == {MASTER, STATE}
    with engine.connect() as conn:
        assert store.check_shape(conn, MASTER) and store.check_shape(conn, STATE)


def test_upgrade_twice_is_harmless(engine):
    put_old(engine, old_master())
    run(engine, "upgrade")
    run(engine, "upgrade")
    with engine.connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM dashboard_master")).scalar() == 3


def test_downgrade_rebuilds_wide_tables(engine):
    put_old(engine, old_master(), old_state())
    run(engine, "upgrade")
    run(engine, "downgrade")
    assert tables(engine) == {MASTER, STATE}
    with engine.connect() as conn:
        columns = {c["name"]: str(c["type"]) for c in inspect(conn).get_columns(MASTER)}
        assert "figures" not in columns and "id" not in columns
        assert columns["deliveries_hmis"] in ("FLOAT", "DOUBLE PRECISION")
        assert columns["district_name_census"] == "TEXT"
        back = pd.read_sql_query(text("SELECT * FROM dashboard_master ORDER BY survey_id, unique_id DESC"), conn)
        old = old_master().sort_values(["survey_id", "unique_id"], ascending=[True, False])
        assert store.compare(old, back) == []
        state = pd.read_sql_query(text("SELECT * FROM dashboard_state"), conn)
        assert store.compare(old_state(), state) == []


def test_downgrade_refuses_too_many_figures(engine):
    wide = pd.DataFrame({f"f{i}_hmis": [1.0] for i in range(1591)})
    wide["survey_id"], wide["_dataset_id"] = 5, "w"
    run(engine, "upgrade")
    with engine.begin() as conn:
        store.write(conn, MASTER, wide)
    with pytest.raises(RuntimeError, match="too many figures"):
        run(engine, "downgrade")
    assert tables(engine) == {MASTER, STATE}


def test_infinity_becomes_empty_and_does_not_block(engine):
    frame = old_master()
    frame.loc[0, "deliveries_hmis"] = float("inf")
    frame.loc[1, "deliveries_hmis"] = 4.0
    put_old(engine, frame)
    run(engine, "upgrade")
    with engine.connect() as conn:
        got = store.read(conn, MASTER, survey_id=5)["deliveries_hmis"]
        assert pd.isna(got[0]) and got[1] == 4.0


def test_a_year_column_held_as_numbers_moves_as_written(engine):
    frame = old_master()
    frame["year"] = [2019.0, None, 2020.0]
    put_old(engine, frame)
    run(engine, "upgrade")
    with engine.connect() as conn:
        assert list(store.read(conn, MASTER, survey_id=5)["year"]) == ["2019", None]
