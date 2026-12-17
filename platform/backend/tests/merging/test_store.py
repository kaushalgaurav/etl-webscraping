"""The figures bundle store: dashboard_master / dashboard_state as address columns + one JSON column.

Each test gets its own SQLite file: until every writer goes through the store, other tests in the
shared test database still create the old wide tables.
"""
import json
import math

import pandas as pd
import pytest
from sqlalchemy import create_engine, inspect, text

from app.crud import dataset as dataset_crud
from app.models.common import utcnow
from app.modules.merging import store

MASTER, STATE = "dashboard_master", "dashboard_state"
LONG = "marginal_agricultural_labourers_population_0_3_months_both_sexes_census"  # > 63 bytes
CUT = LONG.encode()[:63].decode()


@pytest.fixture
def conn(tmp_path):
    engine = create_engine(f"sqlite:///{(tmp_path / 'store.db').as_posix()}")
    with engine.begin() as connection:
        yield connection
    engine.dispose()


def frame(survey_id, dataset_id="abc123"):
    df = pd.DataFrame({
        "unique_id": [1028.0, 1034.0], "year": ["2019-2020", None],
        "district_name_census": ["Patna", "Gaya"],
        "deliveries_hmis": [10, 20],
        "pct_x_hmis": [55.5, float("nan")],
        "inf_hmis": [float("inf"), 1.0],
        "flag_web": [True, None],
        "ingested_at_hmis": pd.to_datetime(["2026-12-01 10:00", "2026-12-02 11:00"]),
        LONG: [1.0, 2.0],
    })
    df = dataset_crud.safe_column_names(df)
    df["_dataset_id"], df["_ingested_at"], df["survey_id"] = dataset_id, utcnow(), survey_id
    return df


def test_round_trip_same_figures(conn):
    assert store.write(conn, MASTER, frame(5)) == 2
    got = store.read(conn, MASTER, survey_id=5)
    figures = ["deliveries_hmis", "district_name_census", "flag_web", "inf_hmis",
               "ingested_at_hmis", "pct_x_hmis", CUT]
    assert list(got.columns) == list(store.ADDRESS[MASTER]) + store.figure_order(figures)
    assert "id" not in got.columns
    assert got["deliveries_hmis"].dtype == "float64"
    assert list(got["deliveries_hmis"]) == [10.0, 20.0]
    assert list(got["district_name_census"]) == ["Patna", "Gaya"]
    assert got["pct_x_hmis"][0] == 55.5 and math.isnan(got["pct_x_hmis"][1])
    assert math.isnan(got["inf_hmis"][0]) and got["inf_hmis"][1] == 1.0
    assert list(got["year"]) == ["2019-2020", None]
    assert list(got["ingested_at_hmis"]) == ["2026-12-01T10:00:00", "2026-12-02T11:00:00"]
    assert got["flag_web"][0] is True or got["flag_web"][0] == True  # noqa: E712
    assert list(got[CUT]) == [1.0, 2.0]
    assert list(got["unique_id"]) == [1028.0, 1034.0] and list(got["survey_id"]) == [5, 5]


def test_empty_values_not_stored(conn):
    store.write(conn, MASTER, frame(6))
    raw = [r[0] for r in conn.execute(text("SELECT figures FROM dashboard_master ORDER BY id"))]
    second = json.loads(raw[1]) if isinstance(raw[1], str) else raw[1]
    assert "pct_x_hmis" not in second and "flag_web" not in second
    first = json.loads(raw[0]) if isinstance(raw[0], str) else raw[0]
    assert "inf_hmis" not in first and first["deliveries_hmis"] == 10.0


def test_read_only_own_figures(conn):
    a = pd.DataFrame({"unique_id": [1.0], "a_hmis": [1.0], "survey_id": [7], "_dataset_id": ["d"]})
    b = pd.DataFrame({"unique_id": [1.0], "b_hmis": [2.0], "survey_id": [8], "_dataset_id": ["e"]})
    store.write(conn, MASTER, a)
    store.write(conn, MASTER, b)
    got = store.read(conn, MASTER, survey_id=7)
    assert "a_hmis" in got.columns and "b_hmis" not in got.columns


def test_read_by_dataset_ids(conn):
    store.write(conn, MASTER, frame(9, "d1"))
    store.write(conn, MASTER, frame(9, "d2").head(1))
    got = store.read(conn, MASTER, dataset_ids=["d2"])
    assert len(got) == 1 and set(got["_dataset_id"]) == {"d2"}


def test_no_alter_table(conn):
    wide = pd.DataFrame({f"f{i}_hmis": [float(i)] for i in range(2000)})
    wide["survey_id"], wide["_dataset_id"] = 10, "w"
    store.write(conn, MASTER, wide)
    names = {c["name"] for c in inspect(conn).get_columns(MASTER)}
    assert names == {"id", *store.ADDRESS[MASTER], "figures"}
    assert store.read(conn, MASTER, survey_id=10).shape[1] == len(store.ADDRESS[MASTER]) + 2000


def test_row_without_survey_refused(conn):
    df = frame(11).drop(columns=["survey_id"])
    with pytest.raises(store.StoreError):
        store.write(conn, MASTER, df)
    assert store.read(conn, MASTER).empty


def test_state_table_round_trip(conn):
    df = pd.DataFrame({"state_id": [10, 18], "state_name": ["Bihar", "Assam"],
                       "year": ["2026-2027"] * 2, "web_nha_cards_cards": [100.0, 50.0],
                       "survey_id": [12, 12], "_dataset_id": ["s", "s"]})
    store.write(conn, STATE, df)
    got = store.read(conn, STATE, survey_id=12)
    assert list(got.columns) == list(store.ADDRESS[STATE]) + ["web_nha_cards_cards"]
    assert list(got["state_id"]) == [10.0, 18.0]
    assert list(got["web_nha_cards_cards"]) == [100.0, 50.0]


def test_old_shape_refused(tmp_path):
    engine = create_engine(f"sqlite:///{(tmp_path / 'old.db').as_posix()}")
    pd.DataFrame({"survey_id": [1], "unique_id": [1.0], "x_hmis": [2.0]}).to_sql(MASTER, engine, index=False)
    with engine.begin() as conn:
        for call in (lambda: store.check_shape(conn, MASTER),
                     lambda: store.read(conn, MASTER),
                     lambda: store.write(conn, MASTER, frame(1))):
            with pytest.raises(store.StoreShapeError) as e:
                call()
            assert "d7a3c51e9f20" in str(e.value) and "alembic upgrade head" in str(e.value)
        assert conn.execute(text("SELECT x_hmis FROM dashboard_master")).scalar() == 2.0
        assert "figures" not in {c["name"] for c in inspect(conn).get_columns(MASTER)}
    engine.dispose()


def test_missing_table_reads_empty(conn):
    assert store.check_shape(conn, MASTER) is False
    got = store.read(conn, MASTER)
    assert got.empty and list(got.columns) == list(store.ADDRESS[MASTER])
    store.write(conn, MASTER, frame(13))
    assert store.check_shape(conn, MASTER) is True


def test_json_text_accepted(conn):
    store.write(conn, MASTER, frame(14).head(1))
    conn.execute(text("UPDATE dashboard_master SET figures = :f WHERE survey_id = 14"),
                 {"f": json.dumps(json.dumps({"a_hmis": 3.0}))})
    got = store.read(conn, MASTER, survey_id=14)
    assert list(got["a_hmis"]) == [3.0]


def test_unknown_table_refused(conn):
    with pytest.raises(store.StoreError):
        store.write(conn, "census_master", frame(15))


def test_figure_order():
    assert store.figure_order(["web_b", "z", "b_hmis", "a_census", "a_hmis", "web_a"]) == \
        ["a_census", "a_hmis", "b_hmis", "web_a", "web_b", "z"]


def _old():
    return pd.DataFrame({
        "unique_id": ["101.0", "1028"], "year": ["2019-2020", "2019-2020"], "survey_id": [1, 1],
        "x_hmis": [1.5, float("nan")], "name_census": ["Patna", "Gaya"],
        "at_hmis": pd.to_datetime(["2026-12-01 10:00", "2026-12-02 11:00"]),
        "empty_web": [None, None],
    })


def _new():
    return pd.DataFrame({
        "unique_id": [101.0, 1028.0], "year": ["2019-2020", "2019-2020"], "survey_id": [1, 1],
        "x_hmis": [1.5, float("nan")], "name_census": ["Patna", "Gaya"],
        "at_hmis": ["2026-12-01T10:00:00", "2026-12-02T11:00:00"],
    })


def test_compare_same():
    assert store.compare(_old(), _new()) == []


def test_compare_finds_changed_value():
    new = _new()
    new.loc[0, "x_hmis"] = 2.5
    assert store.compare(_old(), new)


def test_compare_finds_missing_column():
    assert store.compare(_old(), _new().drop(columns=["name_census"]))


def test_compare_finds_missing_row():
    assert store.compare(_old(), _new().head(1))


def test_compare_empty_text_equal():
    old = pd.DataFrame({"survey_id": [1, 1], "year": ["2019-2020", None], "flag_web": [True, None]})
    assert store.compare(old, old.copy()) == []


def test_aware_ingested_at_kept_as_utc_clock_time(conn):
    df = frame(16).head(1)
    df["_ingested_at"] = pd.Timestamp("2026-12-01 10:00", tz="Asia/Kolkata").to_pydatetime()
    store.write(conn, MASTER, df)
    got = store.read(conn, MASTER, survey_id=16)
    assert got["_ingested_at"][0] == pd.Timestamp("2026-12-01 04:30")


def test_aware_date_figure_round_trips_as_utc_clock(conn):
    df = frame(17).head(1)
    df["ingested_at_hmis"] = pd.Series(pd.to_datetime(["2026-12-01 10:00"]).tz_localize("UTC"))
    store.write(conn, MASTER, df)
    got = store.read(conn, MASTER, survey_id=17)
    assert list(got["ingested_at_hmis"]) == ["2026-12-01T10:00:00"]
    assert store.compare(df, got) == []


def test_infinite_values_count_as_empty():
    old = pd.DataFrame({"survey_id": [1, 1], "x_hmis": [float("inf"), 2.0]})
    new = pd.DataFrame({"survey_id": [1, 1], "x_hmis": [float("nan"), 2.0]})
    assert store.compare(old, new) == []


def test_a_year_held_as_a_number_is_stored_as_written(tmp_path):
    # a float year column ("2019.0") would never match "2019" in previous_year (review 2026-12-16)
    from sqlalchemy import create_engine
    engine = create_engine(f"sqlite:///{(tmp_path / 'y.db').as_posix()}")
    with engine.begin() as conn:
        store.write(conn, "dashboard_master", pd.DataFrame({
            "unique_id": [1.0, 2.0], "year": [2019.0, 2020.0], "x_web": [1.0, 2.0],
            "survey_id": [1, 1], "_dataset_id": ["d", "d"]}))
        assert list(store.read(conn, "dashboard_master", survey_id=1)["year"]) == ["2019", "2020"]
    engine.dispose()
