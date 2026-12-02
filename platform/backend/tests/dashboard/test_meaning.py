"""What each figure means (label, direction, theme, kind) and where that came from."""
import pytest
from sqlalchemy.exc import ProgrammingError

from app.modules.dashboard import meaning
from app.modules.dashboard_report.figures import Figure
from tests.dashboard import helpers as h


def _web(column, label="Pmjay verified", direction="neutral", kind="count"):
    return Figure(id=column, label=label, group="Website", unit="", kind=kind,
                  direction=direction, spec={"id": column}, columns=[column], domain="Website")


def test_dictionary_beats_assistant_and_person_beats_dictionary():
    figs = {f.id: f for f in h.context().figures}
    kpi10 = figs["KPI-10"]
    stored = {"KPI-10": {"direction": "down", "direction_how": "assistant",
                         "theme": "Births", "theme_how": "assistant"}}
    m = meaning.resolve([kpi10], stored, {})["KPI-10"]
    assert (m.direction, m.how["direction"]) == ("up", "dictionary")
    assert (m.theme, m.how["theme"]) == ("Maternal Health", "dictionary")
    stored["KPI-10"].update(direction="down", direction_how="person")
    m = meaning.resolve([kpi10], stored, {})["KPI-10"]
    assert (m.direction, m.how["direction"]) == ("down", "person")


def test_unknown_figure_defaults_neutral_with_how_default():
    f = _web("web_site_banana_exports", label="Banana exports")
    m = meaning.resolve([f], {}, {})[f.id]
    assert (m.direction, m.how["direction"]) == ("neutral", "default")
    assert (m.label, m.how["label"]) == ("Banana exports", "default")
    assert m.key == f.id and m.base is None and not m.reported_only
    # An assistant guess fills what the dictionary doesn't know.
    stored = {f.id: {"direction": "up", "direction_how": "assistant", "label": "Banana exports (t)",
                     "label_how": "assistant"}}
    m = meaning.resolve([f], stored, {})[f.id]
    assert (m.direction, m.how["direction"], m.label) == ("up", "assistant", "Banana exports (t)")


def test_stable_key_for_web_figure_survives_rename():
    old, new = _web("web_old_name_claims"), _web("web_new_name_claims")
    key = "web:7d1c:claims"
    stored = {key: {"theme": "Insurance", "theme_how": "person"}}
    a = meaning.resolve([old], stored, {old.id: "7d1c:claims"})[old.id]
    b = meaning.resolve([new], stored, {new.id: "7d1c:claims"})[new.id]
    assert a.key == b.key == key
    assert a.theme == b.theme == "Insurance"
    rate = Figure(id="rate_x__3", label="r", group="Website", unit="%", kind="rate", direction="up",
                  spec={"id": "r"}, columns=[old.id, "web_old_name_cards"], derived=True,
                  concept="institutional_delivery_share", table_id=3)
    assert meaning.stable_key(rate, {old.id: "7d1c:claims"}) == "rate:institutional_delivery_share:7d1c"


def test_base_and_reported_only_from_dictionary():
    figs = h.context().figures
    ms = meaning.resolve(figs, {}, {})
    assert ms["KPI-10"].base == "KPI-26"
    deaths = Figure(id="KPI-21", label="Infant Mortality Rate", group="HMIS", unit="per 1,000",
                    kind="rate", direction="down", spec={"id": "KPI-21"}, columns=["infant_deaths_hmis"])
    assert meaning.resolve([deaths], {}, {})["KPI-21"].reported_only


def test_themes_fall_back_to_domain():
    figs = h.context(None, h.state_frame()).figures
    themes = meaning.themes(meaning.resolve(figs, {}, {}))
    assert themes["KPI-10"] == "Maternal Health"
    assert themes["web_pmjay_pct_verified"] == "Website"


def test_load_without_tables_falls_back(db, monkeypatch):
    def boom(*a, **k):
        raise ProgrammingError("SELECT", {}, Exception("no such table: dash_figure_meta"))
    monkeypatch.setattr(meaning, "_stored", boom)
    ms = meaning.load(db, 999_001, h.context().figures)
    assert ms["KPI-10"].direction == "up" and ms["KPI-10"].how["direction"] == "dictionary"


def test_web_fields_never_distincts_over_table_columns(db):
    """Postgres can't SELECT DISTINCT over JSON columns (web_tables.template,
    indicator_meta); SQLite doesn't mind, so check the SQL itself."""
    from sqlalchemy import event

    from app.modules.web_warehouse import service as web_service
    from tests.web_warehouse.helpers import new_survey, saved_table

    s = new_survey()
    t = saved_table(db, s, ["District", "Mango yield"], [["Patna", "5"]], name="Fruit", year="2019-2020")
    web_service.build_clean(db, survey_id=s, table=t.key)
    web_service.build_master(db, survey_id=s, table=t.key)
    seen = []
    engine = db.get_bind()

    def grab(conn, cursor, statement, *a):
        seen.append(statement)

    event.listen(engine, "before_cursor_execute", grab)
    try:
        out = meaning.web_fields(db, s)
    finally:
        event.remove(engine, "before_cursor_execute", grab)
    assert list(out.values()) == [f"{t.key}:mango_yield"]
    distinct = [q for q in seen if "DISTINCT" in q.upper()]
    assert distinct and not any("web_tables.indicator_meta" in q or "web_tables.template" in q for q in distinct)
