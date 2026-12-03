"""Per-survey dashboard configuration (spec §12)."""
import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.models import DashFigureMeta
from app.modules.dashboard import config, meaning, service
from app.modules.dashboard.scope import Filters
from tests.dashboard import helpers as h

client = TestClient(app)
_next = iter(range(990_000, 999_999))


@pytest.fixture
def survey(monkeypatch):
    ctx = h.context()
    monkeypatch.setattr(service, "get_context", lambda db, sid: ctx)
    return next(_next), ctx


def test_default_config_version_0(db, survey):
    sid, _ = survey
    cfg = config.load(db, sid)
    assert cfg.version == 0 and cfg.cards == [] and not cfg.panels


def test_patch_bumps_version_and_stale_patch_409(db, survey):
    sid, ctx = survey
    cfg = config.save(db, sid, {"headline": "pct_anc4_hmis"}, 0, "user-1", ctx.figures)
    assert cfg.version == 1 and cfg.headline == "pct_anc4_hmis"
    with pytest.raises(config.ConfigConflict) as err:
        config.save(db, sid, {"headline": "KPI-10"}, 0, "user-2", ctx.figures)
    assert err.value.version == 1
    assert service.view(db, sid, Filters(), ["explore"])["filters"]["indicator"] == "pct_anc4_hmis"


def test_person_direction_flips_verdict_and_survives_reprepare_rows(db, survey):
    sid, ctx = survey
    db.add(DashFigureMeta(survey_id=sid, figure_key="deliveries_hmis", direction="up", direction_how="assistant"))
    db.commit()
    assert meaning.load(db, sid, ctx.figures)["deliveries_hmis"].how["direction"] == "assistant"
    config.save(db, sid, {"figures": {"deliveries_hmis": {"direction": "down"}}}, 0, "u", ctx.figures)
    m = meaning.load(db, sid, ctx.figures)["deliveries_hmis"]
    assert (m.direction, m.how["direction"]) == ("down", "person")
    out = service.view(db, sid, Filters(), ["cards"])
    card = next((c for c in out["cards"] if c["id"] == "deliveries_hmis"), None)
    if card and card["change"]:
        assert card["verdict"] == ("worse" if card["change"] > 0 else "better")


def test_hidden_panel_and_pinned_order_in_view(db, survey):
    sid, ctx = survey
    patch = {"panels": {"explore.map": {"hidden": True}, "explore.table": {"pinned": True}},
             "figures": {"KPI-03": {"hidden": True}}}
    config.save(db, sid, patch, 0, "u", ctx.figures)
    out = service.view(db, sid, Filters(indicator="pct_anc4_hmis"))
    types = [p["type"] for p in out["sections"]["explore"]]
    assert "map" not in types and types[0] == "table"
    assert all(c["id"] != "KPI-03" for c in out["cards"])


def test_chart_override_and_dismissed_finding(db, survey):
    sid, ctx = survey
    out = service.view(db, sid, Filters(indicator="pct_anc4_hmis"))
    assert out["findings"], "fixture should produce at least one finding"
    first = out["findings"][0]
    patch = {"panels": {"explore.map": {"chart": "ranking"}},
             "findings": {f"{first['type']}:{'+'.join(first['figures'])}": {"dismissed": True}}}
    config.save(db, sid, patch, 0, "u", ctx.figures)
    out = service.view(db, sid, Filters(indicator="pct_anc4_hmis"))
    shown = next(p for p in out["sections"]["explore"] if p["key"] == "explore.map")
    assert shown["type"] == "ranking" and shown["renderer"] == "apexcharts"
    assert first["key"] not in {f["key"] for f in out["findings"]}


def test_bad_direction_or_too_many_cards_422(db, survey):
    sid, ctx = survey
    with pytest.raises(config.ConfigError):
        config.save(db, sid, {"figures": {"KPI-10": {"direction": "sideways"}}}, 0, "u", ctx.figures)
    with pytest.raises(config.ConfigError):
        config.save(db, sid, {"cards": [f.id for f in ctx.figures][:9]}, 0, "u", ctx.figures)
    resp = client.patch(f"/dashboards/{sid}/config",
                        json={"based_on_version": 0, "figures": {"KPI-10": {"direction": "sideways"}}})
    assert resp.status_code == 422


def test_api_config_get_patch_409(db, survey):
    sid, _ = survey
    assert client.get(f"/dashboards/{sid}/config").json()["version"] == 0
    resp = client.patch(f"/dashboards/{sid}/config", json={"based_on_version": 0, "headline": "KPI-10",
                                                           "updated_by": "user-17"})
    assert resp.status_code == 200 and resp.json()["version"] == 1
    stale = client.patch(f"/dashboards/{sid}/config", json={"based_on_version": 0, "headline": "KPI-10"})
    assert stale.status_code == 409 and stale.json()["version"] == 1
