"""The safe query engine: one read-only SELECT over the tables it is given, nothing else."""
import time

import pandas as pd
import pytest

from app.modules.agent.query import engine
from app.modules.agent.query.engine import QueryRefused


def _t(**columns):
    return pd.DataFrame(columns)


def test_select_runs_over_registered_tables():
    out = engine.run({"t": _t(a=[1, 2, 3])}, "SELECT SUM(a) AS s FROM t")
    assert out.rows == [{"s": 6}]
    assert out.columns == ["s"] and out.total_rows == 1 and out.truncated is False


@pytest.mark.parametrize("sql", [
    "DROP TABLE t", "SELECT 1; SELECT 2", "COPY t TO 'x.csv'", "ATTACH 'x.db'",
    "PRAGMA version", "INSTALL httpfs", "SET threads=8", "CREATE TABLE u AS SELECT 1",
    "DELETE FROM t", "UPDATE t SET a = 1"])
def test_only_one_select_is_allowed(sql):
    with pytest.raises(QueryRefused):
        engine.run({"t": _t(a=[1])}, sql)


@pytest.mark.parametrize("sql", [
    "SELECT * FROM read_csv('/etc/hosts')",
    "SELECT * FROM 'https://example.org/x.csv'",
    "SELECT * FROM '/etc/hosts'"])
def test_no_files_or_network(sql):
    with pytest.raises(QueryRefused):
        engine.run({"t": _t(a=[1])}, sql)


def test_unknown_table_is_refused():
    with pytest.raises(QueryRefused, match="hmis") as caught:
        engine.run({"hmis": _t(a=[1]), "places": _t(b=[1])}, "SELECT * FROM dashboard_master")
    assert "places" in str(caught.value)


def test_unknown_column_suggests_view_names():
    tables = {"hmis": _t(institutional_deliveries=[5, 6])}
    with pytest.raises(QueryRefused, match="institutional_deliveries"):
        engine.run(tables, "SELECT SUM(inst_del_hmis) FROM hmis")


def test_rows_are_capped():
    out = engine.run({"t": _t(a=list(range(500)))}, "SELECT a FROM t ORDER BY a")
    assert len(out.rows) == 200 and out.total_rows == 500 and out.truncated is True
    assert out.rows[0] == {"a": 0}


def test_slow_query_is_stopped():
    big = _t(a=list(range(10_000)))
    started = time.monotonic()
    with pytest.raises(QueryRefused, match="took too long"):
        engine.run({"x": big, "y": big, "z": big},
                   "SELECT COUNT(*) FROM x, y, z WHERE x.a + y.a = z.a * 2", seconds=0.5)
    assert time.monotonic() - started < 3


def test_values_come_back_as_plain_python():
    out = engine.run({"t": _t(a=[1.5, None], b=["x", None])}, "SELECT a, b FROM t ORDER BY a")
    assert out.rows == [{"a": 1.5, "b": "x"}, {"a": None, "b": None}]


def test_parse_gives_the_select_tree():
    tree = engine.parse("SELECT a FROM t WHERE a > 1")
    assert tree["statements"][0]["node"]["type"] == "SELECT_NODE"


# ---- refusals that tell the model how to find a name (2026-12-08: 4 of 8 steps lost guessing names) ----

def test_an_unknown_column_after_a_table_alias_gets_close_names():
    import pytest as _pytest
    from app.modules.agent.query import engine as _engine
    tables = {"places": pd.DataFrame({"district_id": [1], "scheduled_tribes_persons": [5.0]})}
    with _pytest.raises(_engine.QueryRefused, match="scheduled_tribes_persons"):
        _engine.run(tables, "SELECT p.scheduled_tribe_share FROM places p")


def test_an_unknown_table_says_how_to_find_names():
    import pytest as _pytest
    from app.modules.agent.query import engine as _engine
    tables = {"places": pd.DataFrame({"district_id": [1]})}
    with _pytest.raises(_engine.QueryRefused, match="FROM figures"):
        _engine.run(tables, "SELECT column_name FROM information_schema.columns")
