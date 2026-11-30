"""Threshold checks between two runs' snapshots (Task 11, engine part)."""
import pandas as pd

from app.modules.workflows.checks import compare_runs, count_drops

P1, P2 = "2024-2025 UpToSeptember", "2024-2025 UpToDecember"


def snap(rows):
    return pd.DataFrame([{"metric_key": k, "metric_name": k, "group_level": lvl,
                          "group_key": g, "group_label": g, "period": p, "value": v}
                         for k, lvl, g, p, v in rows])


def test_jump_flagged_over_threshold():
    prev = snap([("KPI-10", "india", None, P1, 100.0)])
    cur = snap([("KPI-10", "india", None, P1, 130.0)])
    found = compare_runs(cur, prev, jump_pct=25)
    assert [f["kind"] for f in found] == ["jump"]
    assert found[0]["previous"] == 100.0 and found[0]["current"] == 130.0
    assert round(found[0]["change_pct"], 1) == 30.0


def test_small_change_not_flagged():
    prev = snap([("KPI-10", "india", None, P1, 100.0), ("KPI-11", "state", "Bihar", P1, 50.0)])
    cur = snap([("KPI-10", "india", None, P1, 110.0), ("KPI-11", "state", "Bihar", P1, 45.0)])
    assert compare_runs(cur, prev, jump_pct=25) == []


def test_district_jumps_ignored_by_default():
    prev = snap([("KPI-10", "district", "101", P1, 10.0)])
    cur = snap([("KPI-10", "district", "101", P1, 90.0)])
    assert compare_runs(cur, prev, jump_pct=25) == []


def test_became_unavailable():
    prev = snap([("KPI-12", "india", None, P1, 40.0)])
    cur = snap([("KPI-12", "india", None, P1, None)])
    found = compare_runs(cur, prev, jump_pct=25)
    assert [f["kind"] for f in found] == ["became_unavailable"]
    assert found[0]["current"] is None


def test_new_period_reported_once():
    prev = snap([("KPI-10", "india", None, P1, 1.0)])
    cur = snap([("KPI-10", "india", None, P1, 1.0), ("KPI-10", "india", None, P2, 2.0),
                ("KPI-11", "india", None, P2, 3.0), ("KPI-11", "state", "Bihar", P2, 3.0)])
    found = compare_runs(cur, prev, jump_pct=25)
    assert [(f["kind"], f["period"]) for f in found] == [("new_period", P2)]


def test_fewer_districts():
    prev = snap([("KPI-10", "district", g, P1, 1.0) for g in ("101", "102", "103")])
    cur = snap([("KPI-10", "district", g, P1, 1.0) for g in ("101",)])
    found = compare_runs(cur, prev, jump_pct=25)
    assert [(f["kind"], f["previous"], f["current"]) for f in found] == [("fewer_groups", 3, 1)]


def test_compare_first_run():
    cur = snap([("KPI-10", "india", None, P1, 1.0)])
    assert compare_runs(cur, None, jump_pct=25) == []


def test_row_drop():
    found = count_drops({"census": 640, "hmis": 1000, "gone": 10},
                        {"census": 640, "hmis": 700, "new": 5}, drop_pct=20)
    assert [(f["kind"], f["metric_key"], f["previous"], f["current"]) for f in found] == \
        [("row_drop", "hmis", 1000, 700)]
