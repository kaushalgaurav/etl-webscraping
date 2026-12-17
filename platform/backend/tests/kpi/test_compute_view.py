"""`POST /kpi/compute`: each covered template indicator valued per place with the Dashboard's
numbers, only for the themes this survey's data supports."""
import itertools
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app.constants.kpi_catalog import load_catalog
from app.main import app
from app.modules.dashboard import context as dashboard_context
from app.modules.dashboard import meaning
from app.modules.kpi import compute_view, template_job, template_store
from app.modules.kpi import template_match as tm
from app.modules.kpi.template_store import Match
from tests.dashboard import helpers as h
from tests.kpi.test_template_job import INST5, TB, survey  # noqa: F401
from tests.kpi.test_template_view import POP, YOUNG, census_hmis  # noqa: F401
from tests.web_warehouse.helpers import new_survey

client = TestClient(app)
_ids = itertools.count(940_000)


def _long(db, sid, **kw):
    return compute_view.compute(db, sid, kw.get("themes"), "long")


def _value(out, uid, indicator_id):
    return next(v for v in out["values"] if v["unique_id"] == uid and v["indicator_id"] == indicator_id)


def _match_state_figure(db, sid, ctx) -> str:
    """Match an Infrastructure indicator to the state-only Website rate (PM-JAY % verified)."""
    f = next(f for f in ctx.figures if f.columns == ["web_pmjay_pct_verified"])
    key = meaning.load(db, sid, ctx.figures)[f.id].key
    entry = next(e for e in load_catalog() if e["theme"] == "Infrastructire"
                 and e["formula"] is None and not tm.is_identity(e))
    template_store.replace_auto(db, sid, [Match(entry["id"], key, "rule", "test")])
    return entry["id"]


def test_recipe_values_per_district(db, census_hmis):  # noqa: F811
    sid, _ = census_hmis
    out = _long(db, sid)
    assert out["level"] == "district" and out["places"] == h.N_DISTRICTS
    assert _value(out, 1028, POP)["value"] == pytest.approx(100.0)
    assert _value(out, 1034, YOUNG)["value"] == pytest.approx(10.0)


def test_rolled_up_recipe_per_district(db, census_hmis, monkeypatch):  # noqa: F811
    from app.modules.kpi import template_view
    sid, _ = census_hmis
    monkeypatch.setattr(template_view, "_recipe_figure", lambda ctx, formula: None)
    out = _long(db, sid)
    assert _value(out, 1034, YOUNG)["value"] == pytest.approx(10.0)
    assert _value(out, 1028, POP)["value"] == pytest.approx(100.0)


def test_hmis_periods_give_one_row_per_district(db, census_hmis):  # noqa: F811
    sid, _ = census_hmis
    rows = compute_view.compute(db, sid, None, "wide")["rows"]
    assert len(rows) == h.N_DISTRICTS and len({r["unique_id"] for r in rows}) == h.N_DISTRICTS


def test_over_100_is_kept_and_flagged(db, census_hmis):  # noqa: F811
    sid, _ = census_hmis
    v = _value(_long(db, sid), 1028, INST5)
    assert v["value"] == pytest.approx(h.OVER_100) and v["data_quality_flag"] == compute_view.OVER_100_FLAG


def test_matched_website_figure_per_district(db, survey):  # noqa: F811
    template_job.run(db, survey)
    out = _long(db, survey)
    col = next(c for c in out["columns"] if c["indicator_id"] == INST5)
    assert col["coverage"] == "matched" and col["source"] == "Website: health.example.gov.in"
    by_name = {v["district_name"]: v["value"] for v in out["values"] if v["indicator_id"] == INST5}
    assert by_name["Patna"] == pytest.approx(80) and by_name["Gaya"] == pytest.approx(70)
    tb = next(c for c in out["columns"] if c["indicator_id"] == TB)
    assert tb["year_note"] == "Template asks for 2019-20; this value is for 2023-2024"


def test_unsupported_theme_is_skipped_with_a_note(db, census_hmis):  # noqa: F811
    sid, _ = census_hmis
    out = _long(db, sid, themes=["Demographic", "HRH"])
    assert {c["theme"] for c in out["columns"]} == {"Demographic"}
    assert compute_view.SKIPPED_NOTE.format(names="HRH") in out["notes"]
    none = _long(db, sid, themes=["HRH"])
    assert none["values"] == [] and none["columns"] == []


def test_summary_equals_catalog_counts(db, census_hmis):  # noqa: F811
    sid, _ = census_hmis
    s = _long(db, sid)["summary"]
    by_theme = client.get("/kpi/catalog", params={"survey_id": sid}).json()["by_theme"]
    for key in ("computed", "proxy", "unavailable"):
        assert s[key] == sum(v[key] for v in by_theme.values())


def test_state_figure_spreads_to_its_districts(db, monkeypatch):
    sid, ctx = next(_ids), h.context(state_df=h.state_frame())
    monkeypatch.setattr(dashboard_context, "get_context", lambda db, s: ctx)
    indicator = _match_state_figure(db, sid, ctx)
    out = _long(db, sid)
    patna = _value(out, 1028, indicator)
    assert patna["value"] == pytest.approx(60.0) and patna["state_value"] is True
    assert any(n.startswith("Some columns hold a state's own value") for n in out["notes"])


def test_state_only_survey_gives_rows_per_state(db, monkeypatch):
    sid, ctx = next(_ids), h.state_only_context()
    monkeypatch.setattr(dashboard_context, "get_context", lambda db, s: ctx)
    _match_state_figure(db, sid, ctx)
    out = compute_view.compute(db, sid, None, "wide")
    assert out["level"] == "state" and len(out["rows"]) == len(h.STATES)


def test_duplicate_names_get_their_theme():
    a = SimpleNamespace(row={"id": "a", "name": "Live births", "theme": "RMNCH"})
    b = SimpleNamespace(row={"id": "b", "name": "Live births", "theme": "Demographic"})
    assert compute_view.column_names([a, b]) == {"a": "Live births (RMNCH)", "b": "Live births (Demographic)"}


def test_compute_endpoint_wide(db, census_hmis):  # noqa: F811
    sid, _ = census_hmis
    r = client.post("/kpi/compute", json={"survey_id": sid, "shape": "wide"})
    assert r.status_code == 200 and "rows" in r.json() and "values" not in r.json()


def test_compute_nothing_merged_is_404():
    assert client.post("/kpi/compute", json={"survey_id": new_survey()}).status_code == 404


def test_district_without_census_codes_gives_null_ids(db, monkeypatch):
    import json
    df = h.merged_frame()
    df["state_id_census"] = df["unique_id"] // 100
    df["district_id_census"] = df["unique_id"] % 100
    df.loc[df["unique_id"] == 1028, ["state_id_census", "district_id_census"]] = float("nan")
    sid, ctx = next(_ids), h.context(df)
    monkeypatch.setattr(dashboard_context, "get_context", lambda db, s: ctx)
    out = compute_view.compute(db, sid, ["Demographic"], "wide")
    patna = next(r for r in out["rows"] if r["unique_id"] == 1028)
    assert patna["state_id"] is None and patna["district_id"] is None
    json.dumps(out, allow_nan=False)


def test_wide_with_no_columns_has_no_rows(db, census_hmis):  # noqa: F811
    sid, _ = census_hmis
    assert compute_view.compute(db, sid, ["HRH"], "wide")["rows"] == []
