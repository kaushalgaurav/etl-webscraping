"""The `ahead` ("Looking ahead") section of dashboard.service.view()."""
from sqlalchemy.exc import OperationalError

from app.modules.dashboard import service
from app.modules.dashboard.scope import Filters
from app.modules.forecast import display, estimate, store


def test_ahead_in_default_sections(db, ctx_with_run):
    out = service.view(db, 1, Filters(state="Bihar"))
    assert out["ahead"]["status"] == "ready" and out["sections"]["ahead"]
    p = out["sections"]["ahead"][0]
    assert p["type"] == "estimate" and p["renderer"] == "apexcharts" and p["sentence"].startswith("Estimate for")
    assert p["key"] == f"ahead.{p['figure']}" and p["numbers"] and p["option"]["series"]
    assert [s["name"] for s in p["option"]["series"]] == ["Actual", "Estimate", "Likely low", "Likely high"]
    assert out["ahead"]["footnote"] == estimate.FOOTNOTE and out["ahead"]["notes"] == []


def test_stale_run_shows_updating(db, ctx_with_run, monkeypatch):
    monkeypatch.setattr(display, "latest_merge", lambda db_, sid: "newer")
    out = service.view(db, 1, Filters())
    assert out["ahead"]["status"] == "updating" and out["sections"]["ahead"] == []


def test_older_year_note(db, ctx_with_run):
    out = service.view(db, 1, Filters(period="2018-2019|MonthUpToMarch"))
    assert out["ahead"]["notes"] == [estimate.OLDER_YEAR_NOTE] and out["sections"]["ahead"] == []
    assert out["ahead"]["status"] == "older_period"


def test_part_year_period_still_shows(db, ctx_with_run):
    out = service.view(db, 1, Filters(state="Bihar", period="2019-2020|MonthUpToJune"))
    assert out["ahead"]["status"] == "ready" and out["sections"]["ahead"]


def test_at_most_six_panels_indicator_first(db, ctx_with_run):
    out = service.view(db, 1, Filters(state="Bihar", indicator="pct_anc4_hmis"))
    panels = out["sections"]["ahead"]
    assert 1 <= len(panels) <= 6 and panels[0]["figure"] == "pct_anc4_hmis"
    assert len({p["figure"] for p in panels}) == len(panels)


def test_missing_tables_no_section(db, ctx_with_run, monkeypatch):
    def boom(*a):
        raise OperationalError("select", {}, Exception("no such table"))
    monkeypatch.setattr(store, "current", boom)
    out = service.view(db, 1, Filters(state="Bihar"))
    assert out["ahead"]["status"] == "none" and out["sections"]["ahead"] == [] and out["cards"]


def test_sections_param_can_leave_it_out(db, ctx_with_run):
    out = service.view(db, 1, Filters(), ["cards"])
    assert "ahead" not in out["sections"] and "ahead" not in out


def test_a_crash_in_estimates_never_breaks_the_view(db, ctx_with_run, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("x")
    monkeypatch.setattr(display, "for_scope", boom)
    out = service.view(db, 1, Filters(state="Bihar"))
    assert out["ahead"]["status"] == "none" and out["sections"]["ahead"] == [] and out["cards"]
