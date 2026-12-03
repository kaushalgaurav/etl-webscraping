"""The theme filter narrows cards, the indicator list and the default indicator."""
import pytest

from app.modules.dashboard import service
from app.modules.dashboard.scope import FilterError, Filters
from tests.dashboard import helpers as h

MATERNAL = {"KPI-10", "pct_inst_del_hmis"}


@pytest.fixture
def ctx(monkeypatch):
    box = {"ctx": h.context()}
    monkeypatch.setattr(service, "get_context", lambda db, sid: box["ctx"])
    return box


def test_theme_narrows_cards_and_default_indicator(db, ctx):
    out = service.view(db, 1, Filters(theme="Maternal Health"), ["cards"])
    assert out["cards"] and {c["id"] for c in out["cards"]} <= MATERNAL
    assert out["filters"]["indicator"] in MATERNAL


def test_indicator_from_another_theme_is_refused(db, ctx):
    with pytest.raises(FilterError, match="is not in the Education theme"):
        service.view(db, 1, Filters(theme="Education", indicator="KPI-10"))


def test_unknown_theme_is_refused(db, ctx):
    with pytest.raises(FilterError, match="No figures in the Sports theme"):
        service.view(db, 1, Filters(theme="Sports"))


def test_no_theme_unchanged(db, ctx):
    out = service.view(db, 1, Filters(), ["cards"])
    assert out["filters"]["indicator"] == "KPI-10" and len(out["cards"]) > 2


def test_filters_list_only_the_themes_indicators(db, ctx):
    opts = service.filters(db, 1, Filters(theme="Education"))
    assert [i["id"] for i in opts["indicators"]] == ["KPI-03"]


def test_validate_checks_without_computing(db, ctx):
    service.validate(db, 1, Filters(state="Bihar"))
    with pytest.raises(FilterError):
        service.validate(db, 1, Filters(period="1999-2000|Nope"))
    with pytest.raises(FilterError):
        service.validate(db, 1, Filters(theme="Education", indicator="KPI-10"))


def test_theme_list_stays_whole_when_a_theme_is_chosen(db, ctx):
    whole = service.filters(db, 1, Filters())["themes"]
    assert service.filters(db, 1, Filters(theme="Education"))["themes"] == whole
    assert {t["name"] for t in whole} >= {"Education", "Maternal Health"}
