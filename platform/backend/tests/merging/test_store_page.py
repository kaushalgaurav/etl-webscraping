"""store.page / store.figure_names: the Merged Data view and layer exports over the bundle."""
import pandas as pd
import pytest
from sqlalchemy import create_engine, event, text

from app.modules.merging import store

MASTER = "dashboard_master"
S, OTHER, ODD = 1, 2, 3
LONG = ("x" * 58 + "_hmis")  # 63 bytes
ODD_NAMES = ['quote"d_hmis', "pct_50%_hmis", "web_tजिला_beds", LONG]


@pytest.fixture
def conn(tmp_path):
    engine = create_engine(f"sqlite:///{(tmp_path / 'page.db').as_posix()}")
    with engine.begin() as connection:
        store.write(connection, MASTER, pd.DataFrame({
            "unique_id": [1028.0, 1034.0, 1027.0, 1014.0, 1022.0],
            "year": ["2019-2020"] * 5,
            "level_census": ["district"] * 4 + ["state"],
            "population_census": [5.0, 7.0, 3.0, 9.0, 1.0],
            "survey_id": [S] * 5, "_dataset_id": ["m1"] * 5,
        }))
        store.write(connection, MASTER, pd.DataFrame({
            "unique_id": [1028.0], "other_only_hmis": [1.0], "survey_id": [OTHER], "_dataset_id": ["m2"],
        }))
        store.write(connection, MASTER, pd.DataFrame({
            "unique_id": [1.0, 2.0], **{n: [2.0, 1.0] for n in ODD_NAMES},
            "survey_id": [ODD, ODD], "_dataset_id": ["m3", "m3"],
        }))
        yield connection
    engine.dispose()


def page(conn, **kw):
    return store.page(conn, MASTER, **kw)


def test_answer_has_read_rows_keys(conn):
    got = page(conn, filters={"survey_id": S})
    assert set(got) == {"layer", "total", "limit", "offset", "returned", "columns", "rows"}
    assert got["layer"] == MASTER and got["total"] == 5 and got["returned"] == 5


def test_paging_covers_every_row_once(conn):
    seen = []
    for offset in (0, 2, 4):
        got = page(conn, filters={"survey_id": S}, limit=2, offset=offset)
        assert got["total"] == 5
        seen += [r["unique_id"] for r in got["rows"]]
    assert sorted(seen) == [1014.0, 1022.0, 1027.0, 1028.0, 1034.0]


def test_limit_clamped(conn):
    assert page(conn, limit=5000)["limit"] == 1000
    assert page(conn, limit=0)["limit"] == 1


def test_filter_on_address_column(conn):
    got = page(conn, filters={"survey_id": S, "unique_id": "1028"})
    assert [r["unique_id"] for r in got["rows"]] == [1028.0]


def test_filter_on_figure_text(conn):
    got = page(conn, filters={"survey_id": S, "level_census": "state"})
    assert [r["unique_id"] for r in got["rows"]] == [1022.0]


def test_filter_number_matches_float(conn):
    got = page(conn, filters={"survey_id": S, "population_census": "5"})
    assert [r["unique_id"] for r in got["rows"]] == [1028.0]


def test_order_by_figure_is_numeric(conn):
    got = page(conn, filters={"survey_id": S}, order_by=["population_census"])
    assert [r["population_census"] for r in got["rows"]] == [1.0, 3.0, 5.0, 7.0, 9.0]


def test_order_by_address(conn):
    got = page(conn, filters={"survey_id": S}, order_by=["unique_id"])
    assert [r["unique_id"] for r in got["rows"]] == [1014.0, 1022.0, 1027.0, 1028.0, 1034.0]


def test_other_surveys_figure_gives_no_rows(conn):
    got = page(conn, filters={"survey_id": S, "other_only_hmis": "1"})
    assert got["total"] == 0 and got["rows"] == []


def test_unknown_filter_refused(conn):
    with pytest.raises(store.StoreReadError, match="Unknown column 'nope_hmis'"):
        page(conn, filters={"nope_hmis": "1"})


def test_unknown_order_refused(conn):
    with pytest.raises(store.StoreReadError, match=r"Cannot order by unknown column\(s\): nope_hmis\."):
        page(conn, order_by=["nope_hmis"])


def test_columns_same_on_every_page(conn):
    first = page(conn, filters={"survey_id": S}, limit=2)
    last = page(conn, filters={"survey_id": S}, limit=2, offset=4)
    assert first["columns"] == last["columns"]
    assert "population_census" in first["columns"] and "other_only_hmis" not in first["columns"]
    assert "id" not in first["columns"]
    assert all(set(r) == set(first["columns"]) for r in first["rows"] + last["rows"])


def test_count_false(conn):
    assert page(conn, filters={"survey_id": S}, count=False)["total"] is None


def test_dataset_ids_scope(conn):
    got = page(conn, dataset_ids=["m2"])
    assert got["total"] == 1 and got["rows"][0]["other_only_hmis"] == 1.0


@pytest.mark.parametrize("name", ODD_NAMES)
def test_odd_names_are_bound(conn, name):
    got = page(conn, filters={"survey_id": ODD, name: "2"})
    assert [r["unique_id"] for r in got["rows"]] == [1.0]
    got = page(conn, filters={"survey_id": ODD}, order_by=[name])
    assert [r["unique_id"] for r in got["rows"]] == [2.0, 1.0]


def test_not_a_number_for_numeric_address(conn):
    with pytest.raises(store.StoreReadError, match="needs a number"):
        page(conn, filters={"unique_id": "abc"})


def test_figure_names_scoped(conn):
    assert store.figure_names(conn, MASTER, survey_id=S) == ["level_census", "population_census"]
    assert "other_only_hmis" in store.figure_names(conn, MASTER)
    assert store.figure_names(conn, MASTER, dataset_ids=["m2"]) == ["other_only_hmis"]
    assert store.figure_names(conn, MASTER, filters={"survey_id": S, "level_census": "state"}) == \
        ["level_census", "population_census"]


def test_missing_table_refused(tmp_path):
    engine = create_engine(f"sqlite:///{(tmp_path / 'none.db').as_posix()}")
    with engine.begin() as conn, pytest.raises(store.StoreReadError, match="does not exist yet"):
        store.page(conn, MASTER)
    engine.dispose()


def _statements(conn, action):
    seen = []

    def listener(_conn, _cursor, statement, *_):
        seen.append(statement)

    event.listen(conn.engine, "before_cursor_execute", listener)
    try:
        action()
    finally:
        event.remove(conn.engine, "before_cursor_execute", listener)
    return seen


def test_paging_lists_figures_once(conn):
    def pages():
        for offset in (0, 2, 4):
            page(conn, filters={"survey_id": S, "level_census": "district"}, limit=2, offset=offset)

    seen = _statements(conn, pages)
    # the survey's figure list ("is level_census a figure?") and the filtered rows' list, once
    # each for all pages; no look-up over every survey's rows (2026-12-16)
    assert sum("DISTINCT j.key" in q for q in seen) == 2
    assert sum("IS NOT NULL LIMIT 1" in q for q in seen) == 0


def test_figure_list_follows_new_rows(conn):
    assert "new_hmis" not in page(conn, filters={"survey_id": S})["columns"]
    store.write(conn, MASTER, pd.DataFrame({"unique_id": [9.0], "new_hmis": [1.0],
                                            "survey_id": [S], "_dataset_id": ["m9"]}))
    assert "new_hmis" in page(conn, filters={"survey_id": S})["columns"]


def test_rewritten_survey_gets_fresh_figure_list(conn):
    """Delete a survey's rows and write the same number back with other figures: the list changes
    (ids are never reused, so the table's newest id moves on)."""
    first = page(conn, filters={"survey_id": OTHER})["columns"]
    conn.execute(text("DELETE FROM dashboard_master WHERE survey_id = :s"), {"s": OTHER})
    store.write(conn, MASTER, pd.DataFrame({"unique_id": [1028.0], "swapped_hmis": [2.0],
                                            "survey_id": [OTHER], "_dataset_id": ["m2b"]}))
    second = page(conn, filters={"survey_id": OTHER})["columns"]
    assert "other_only_hmis" in first and "other_only_hmis" not in second and "swapped_hmis" in second


def test_a_rewrite_committed_below_another_surveys_rows_refreshes_the_list(conn):
    """Postgres hands out ids at insert, not at commit: a re-merge that started first commits ids
    below another survey's newer rows, so the table's newest id doesn't move (review 2026-12-16)."""
    store.write(conn, MASTER, pd.DataFrame({"unique_id": [5.0], "x_hmis": [1.0],
                                            "survey_id": [OTHER], "_dataset_id": ["m7"]}))
    conn.execute(text("UPDATE dashboard_master SET id = 100000 WHERE _dataset_id = 'm7'"))
    assert "population_census" in page(conn, filters={"survey_id": S})["columns"]   # remembered
    conn.execute(text("DELETE FROM dashboard_master WHERE survey_id = :s"), {"s": S})
    store.write(conn, MASTER, pd.DataFrame({"unique_id": [1028.0], "fresh_hmis": [3.0],
                                            "survey_id": [S], "_dataset_id": ["m1b"]}))
    conn.execute(text("UPDATE dashboard_master SET id = 50000 WHERE _dataset_id = 'm1b'"))  # below 100000
    got = page(conn, filters={"survey_id": S})
    assert "fresh_hmis" in got["columns"] and "population_census" not in got["columns"]
    assert got["rows"][0]["fresh_hmis"] == 3.0


def test_a_survey_emptied_without_new_rows_lists_no_figures(conn):
    assert store.figure_names(conn, MASTER, survey_id=OTHER) == ["other_only_hmis"]
    conn.execute(text("DELETE FROM dashboard_master WHERE survey_id = :s"), {"s": OTHER})
    assert store.figure_names(conn, MASTER, survey_id=OTHER) == []
