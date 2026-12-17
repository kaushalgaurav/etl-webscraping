"""`key_figures` on `GET /kpi/dashboard`: the survey's own key figures (Dashboard cards, then
the other named figures, derived rates and added KPIs), with the Dashboard's numbers."""
import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.modules.dashboard import config
from app.modules.dashboard import context as dashboard_context
from app.modules.dashboard_report import figures as figs
from app.modules.kpi import indicators, survey_figures
from app.modules.merging import survey as merging_survey
from tests.dashboard import helpers as h
from tests.kpi.test_survey_figures import survey  # noqa: F401  (Website-only survey fixture)

client = TestClient(app)
_next = iter(range(980_000, 989_999))


@pytest.fixture
def census_hmis(monkeypatch):
    ctx = h.context()
    monkeypatch.setattr(dashboard_context, "get_context", lambda db, sid: ctx)
    return next(_next), ctx


def test_order_cards_then_other_named(db, census_hmis):
    sid, ctx = census_hmis
    ids = [r["figure_id"] for r in survey_figures.key_figures(db, sid)]
    cards = figs.default_cards(ctx.figures)
    assert ids[:len(cards)] == cards
    assert len(ids) == len(set(ids))
    by_id = {f.id: f for f in ctx.figures}
    assert all(by_id[i].named or by_id[i].derived or by_id[i].added for i in ids[len(cards):])
    named = [f.id for f in ctx.figures if f.named]
    assert set(named) <= set(ids)


def test_configured_cards_come_first(db, census_hmis):
    sid, ctx = census_hmis
    chosen = list(reversed(figs.default_cards(ctx.figures)))[:2]
    config.save(db, sid, {"cards": chosen}, 0, "u", ctx.figures)
    ids = [r["figure_id"] for r in survey_figures.key_figures(db, sid)]
    assert ids[:2] == chosen


def test_website_only_survey_has_key_figures(db, survey):  # noqa: F811
    out = client.get("/kpi/dashboard", params={"survey_id": survey}).json()
    assert out["key_figures"]
    assert all(r["available"] for r in out["key_figures"])
    assert all(r["source"].startswith("Website: ") for r in out["key_figures"])


def test_existing_fields_unchanged(db, survey):  # noqa: F811
    out = client.get("/kpi/dashboard", params={"survey_id": survey}).json()
    expected = indicators.dashboard_snapshot(merging_survey.load_dashboard(db, survey))
    assert out["kpis"] == expected["kpis"] and out["summary"] == expected["summary"]
    assert out["added"] == []
