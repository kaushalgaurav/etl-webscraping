"""Every screen gives the same answers when a survey's frame holds only its own figures (spec §9).

Before the bundle, reading a survey from dashboard_master also brought every other survey's
columns, empty. A reader that leaned on such an empty column by accident would now change its
answer. "Today" mode pads each read with every Census/HMIS name the code mentions (and other
surveys' Website and uploaded-table columns), all empty; "new" mode is the plain store. The
answers must match.
"""
import csv
import importlib
import re
from pathlib import Path

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from app.crud import dataset as dataset_crud
from app.main import app
from app.modules.agent.query import view as query_view
from app.modules.dashboard import context as dashboard_context
from app.modules.dashboard_report import frame as fr
from app.modules.merging import store, survey
from app.modules.workflows.etl.config import KpiSettings
from app.modules.workflows.etl.metrics import compute_metric_rows

from tests.dashboard.helpers import PLACES, merged_frame, state_frame
from tests.web_warehouse.helpers import new_survey

client = TestClient(app)
ROOT = Path(__file__).resolve().parents[2]
_NAME = re.compile(r"\b[a-z][a-z0-9_]*?_(?:census|hmis)\b")


def _names_in(value, found: set, seen: set) -> None:
    if id(value) in seen:
        return
    seen.add(id(value))
    if isinstance(value, str):
        found |= set(_NAME.findall(value))
    elif isinstance(value, dict):
        for k, v in value.items():
            _names_in(k, found, seen)
            _names_in(v, found, seen)
    elif isinstance(value, (list, tuple, set, frozenset)):
        for v in value:
            _names_in(v, found, seen)


def _padding() -> list[str]:
    """Every Census/HMIS column name the code can ask for: the names in the KPI and dictionary
    constants (built at import, e.g. f"total_population_both_sexes{C}"), the literal ones in
    app/, and every HMIS indicator with its _hmis and _prev_hmis columns."""
    found: set[str] = set()
    for module in ("app.constants.kpi_catalog", "app.constants.dashboard_kpis",
                   "app.constants.hmis_pct_formulas", "app.constants.indicator_dictionary"):
        for key, value in vars(importlib.import_module(module)).items():
            if not key.startswith("__"):
                _names_in(value, found, set())
    for path in (ROOT / "app").rglob("*.py"):
        found |= set(_NAME.findall(path.read_text()))
    with (ROOT / "app/constants/hmis_indicators.tsv").open() as f:
        found |= {r["variable"] + end for r in csv.DictReader(f, delimiter="\t")
                  for end in ("_hmis", "_prev_hmis")}
    return (sorted(found) + [f"web_other_table_{n}" for n in range(50)]
            + [f"upload_other_table_{n}" for n in range(50)])


PADDING = _padding()
STATE_PADDING = [f"web_other_state_{n}" for n in range(20)]
WEB = "web_deliveries_home_deliveries"
UPLOAD = "upload_district_data_beds"
VOLATILE = {"generated_at", "created_at", "cached_at"}


def _put(db, s, frame, table):
    dataset_crud.persist_dataframe(db, frame, name=f"same answers {s}", stage="master",
                                   connector="merge", source_ref=None, table_name=table,
                                   survey_id=s)


def _census_hmis_survey(db):
    s = new_survey()
    df = merged_frame()
    df[WEB] = range(len(df))
    _put(db, s, df, store.MASTER)
    return s, "Bihar", {"suffix": "_hmis", "place_key": ["unique_id"],
                        "time": ["report_year_hmis", "period_hmis"]}, "deliveries_hmis", \
        {"report_year_hmis": "2019-2020", "period_hmis": "MonthUpToMarch"}


def _website_survey(db):
    s = new_survey()
    rows = [{"unique_id": float(uid), "year": "2019-2020", WEB: float(i)}
            for i, (_, districts) in enumerate(PLACES) for uid, *_ in districts]
    _put(db, s, pd.DataFrame(rows), store.MASTER)
    _put(db, s, state_frame().drop(columns=[fr.STATE]), store.STATE)
    return s, "Bihar", {"suffix": "", "place_key": ["unique_id"], "time": ["year"]}, WEB, \
        {"year": "2019-2020"}


def _uploads_survey(db):
    """Uploaded tables only, district rows (uploads never reach dashboard_state)."""
    s = new_survey()
    rows = [{"unique_id": float(uid), "year": "2019-2020", UPLOAD: float(i)}
            for i, (_, districts) in enumerate(PLACES) for uid, *_ in districts]
    _put(db, s, pd.DataFrame(rows), store.MASTER)
    return s, "Bihar", {"suffix": "", "place_key": ["unique_id"], "time": ["year"]}, UPLOAD, \
        {"year": "2019-2020"}


SURVEYS = {"census+hmis": _census_hmis_survey, "website only": _website_survey,
           "uploads only": _uploads_survey}


def _without_volatile(value):
    if isinstance(value, dict):
        return {k: _without_volatile(v) for k, v in value.items() if k not in VOLATILE}
    if isinstance(value, list):
        return [_without_volatile(v) for v in value]
    return value


def _http(resp):
    try:
        body = resp.json()
    except ValueError:
        body = resp.text
    return resp.status_code, _without_volatile(body)


def _answers(db, s, place, source, column, time) -> dict:
    dashboard_context.invalidate(s)
    query_view._cache.clear()
    try:
        view_tables = {name: frame.to_json(orient="records")
                       for name, frame in query_view.get_view(db, s).tables.items()}
    except Exception as exc:  # noqa: BLE001 - the error itself is the answer to compare
        view_tables = repr(exc)
    try:
        metrics = {(r.metric_key, r.group_level, r.group_key, r.period): r
                   for r in compute_metric_rows(survey.load_dashboard(db, s), KpiSettings())}
    except Exception as exc:  # noqa: BLE001
        metrics = repr(exc)
    return {
        "summary": _http(client.post("/dashboard-report/summary", json={"survey_id": s, "place": place})),
        "options": _http(client.get("/dashboard-report/options", params={"survey_id": s})),
        "view": _http(client.post(f"/dashboards/{s}/view", json={"filters": {}})),
        "filters": _http(client.get(f"/dashboards/{s}/filters")),
        "aggregate": _http(client.post("/kpi/aggregate", json={
            "survey_id": s, "kpis": [{"id": "k", "aggregation": "sum", "numerator": column}],
            "sources": [source], "time": time})),
        "kpi_dashboard": _http(client.get("/kpi/dashboard", params={"survey_id": s, "by_place": True})),
        "query_view": view_tables,
        "snapshots": metrics,
    }


@pytest.mark.parametrize("kind", SURVEYS)
def test_answers_same_with_and_without_other_surveys_columns(db, monkeypatch, kind):
    s, *request = SURVEYS[kind](db)
    new = _answers(db, s, *request)

    plain_read = store.read

    def padded_read(conn, name, **kwargs):
        df = plain_read(conn, name, **kwargs)
        extra = [c for c in (PADDING if name == store.MASTER else STATE_PADDING) if c not in df.columns]
        return pd.concat([df, pd.DataFrame(None, index=df.index, columns=extra, dtype=float)], axis=1)

    monkeypatch.setattr(store, "read", padded_read)
    today = _answers(db, s, *request)

    assert new["view"][0] == 200 and new["aggregate"][0] == 200, (new["view"], new["aggregate"])
    different = sorted(k for k in new if new[k] != today[k])
    assert set(different) <= {"kpi_dashboard", "snapshots"}, {k: (today[k], new[k]) for k in different}
    _only_false_zeros_gone(today["kpi_dashboard"], new["kpi_dashboard"])
    _only_false_zeros_gone_and_state_rows_added(today["snapshots"], new["snapshots"])


def _was_empty(value) -> bool:
    """What today's fixed cards made of a column that was there but empty: 0, or nothing."""
    return value is None or value == 0


def _only_false_zeros_gone(today, new) -> None:
    """The 28 fixed cards: today they summed another survey's empty column and showed 0 as if
    it were data. Now such a card is "not available". Every real value stays the same."""
    (today_status, today_body), (new_status, new_body) = today, new
    assert today_status == new_status == 200
    for old, now in zip(today_body["kpis"], new_body["kpis"], strict=True):
        if old != now:
            assert _was_empty(old["latest_snapshot"]) and now["latest_snapshot"] is None, (old, now)
            assert now["available"] is False and "not in this survey's data" in now["reason"]
    for old, now in zip(today_body["by_place"], new_body["by_place"], strict=True):
        assert {k: v for k, v in old.items() if k != "kpis" and v is not None} == \
            {k: v for k, v in now.items() if k != "kpis" and v is not None}
        for kpi, value in old["kpis"].items():
            if value != now["kpis"][kpi]:
                assert _was_empty(value) and now["kpis"][kpi] is None, (kpi, value, now["kpis"][kpi])


def _only_false_zeros_gone_and_state_rows_added(today, new) -> None:
    """Auto refresh snapshots: the same, and today's empty `state_name_census` column hid the
    state rows (the state column was picked because it existed); now they are there."""
    assert isinstance(today, dict) and isinstance(new, dict), (today, new)
    assert set(today) <= set(new)
    assert {key[1] for key in set(new) - set(today)} <= {"state"}
    for key, old in today.items():
        now = new[key]
        if old.value != now.value:
            assert _was_empty(old.value) and now.value is None, (key, old, now)


def test_padding_reaches_readers_and_answers_are_real(db, monkeypatch):
    """Guards the test above: the padding is read, and the answers compared aren't just errors."""
    s, *request = _census_hmis_survey(db)
    new = _answers(db, s, *request)
    statuses = {k: v[0] for k, v in new.items() if isinstance(v, tuple)}
    assert statuses == {k: 200 for k in statuses}, statuses
    assert isinstance(new["query_view"], dict) and new["query_view"]   # a view, not an error
    assert len(PADDING) > 400
    plain_read, calls = store.read, []

    def padded_read(conn, name, **kwargs):
        calls.append(name)
        df = plain_read(conn, name, **kwargs)
        extra = [c for c in PADDING if c not in df.columns]
        return pd.concat([df, pd.DataFrame(None, index=df.index, columns=extra, dtype=float)], axis=1)

    monkeypatch.setattr(store, "read", padded_read)
    assert set(PADDING) <= set(survey.load_dashboard(db, s).columns)
    assert calls
