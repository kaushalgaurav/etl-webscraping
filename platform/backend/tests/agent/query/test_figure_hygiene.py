"""Figures that would mislead Nima: the same values under two names (one kept, the plainer),
and a name that doesn't fit its values (a "%" holding millions). 2026-12-08: "Ayushman cards
per 1,000" used ABHA accounts, stored twice, once under "% ABHAs Created Vs Est. Population"."""
import pandas as pd

from app.modules.agent.capabilities.etl import query_tools
from app.modules.agent.query.view import build_view
from app.modules.agent.scope import AgentScope
from app.modules.dashboard_report import frame as fr
from tests.agent.query.helpers import context, merged

SCOPE = AgentScope(partner_id=3, user_id="u", survey_id=9501)
LABELS = {"web_abha_pct_copy": "% ABHAs Created Vs Est. Population · ABHA",
          "web_abha_est_pop": "Pop. — % ABHAs Created Vs Est. Population"}


def _states() -> pd.DataFrame:
    df = pd.DataFrame({"state_id": [10, 18, 32], "state_name": ["Bihar", "Assam", "Kerala"],
                       "year": "2026-2027", "survey_id": 9501,
                       "web_abha_abha_created": [12345.0, 22000.0, 31000.0],
                       "web_abha_pct_copy": [12345.0, 22000.0, 31000.0],
                       "web_abha_est_pop": [124919034.0, 35378000.0, 35633010.0]})
    df[fr.STATE] = df["state_name"]
    return df


def _view(df=None):
    return build_view(context(df, state_df=_states(), labels=LABELS))


def _labels(view):
    return {f.label for f in view.figures}


def test_a_state_figure_stored_twice_is_shown_once():
    view = _view()
    same = [f for f in view.figures if f.column in ("web_abha_abha_created", "web_abha_pct_copy")]
    assert len(same) == 1
    names = {f.name for f in view.figures}
    assert set(view.tables["state_figures"]["figure"]) <= names


def test_a_district_column_stored_twice_is_shown_once():
    df = merged()
    df["inst_del_copy_hmis"] = df["inst_del_hmis"]
    df["inst_del_copy_prev_hmis"] = df["inst_del_prev_hmis"]
    view = _view(df)
    columns = [f.column for f in view.figures]
    assert ("inst_del_hmis" in columns) != ("inst_del_copy_hmis" in columns)
    kept = {f.name for f in view.figures}
    assert all(c in kept or not c.startswith("inst_del") for c in view.tables["hmis"].columns
               if not c.endswith(("_num", "_den", "_flag")))


def test_a_percentage_holding_millions_gets_a_caution():
    view = _view()
    pop = next(f for f in view.figures if f.label == LABELS["web_abha_est_pop"])
    assert pop.caution and "name" in pop.caution
    assert next(f for f in view.figures if f.column in ("web_abha_abha_created", "web_abha_pct_copy")).caution is None


def test_a_query_on_a_state_figure_reports_what_it_read(monkeypatch):
    view = _view()
    monkeypatch.setattr(query_tools, "get_view", lambda db, sid: view)
    pop = next(f for f in view.figures if f.label == LABELS["web_abha_est_pop"])
    out = query_tools.run_query(None, SCOPE, {"sql": f"SELECT state, value FROM state_figures WHERE figure = "
                                                     f"'{pop.name}'", "explain": "estimated population"})
    assert out["figures_used"] == [pop.label]
    assert any("name" in c for c in out["cautions"])


def test_figures_used_for_a_district_query(monkeypatch):
    view = build_view(context())
    monkeypatch.setattr(query_tools, "get_view", lambda db, sid: view)
    home = next(f for f in view.figures if f.column == "home_del_hmis")
    out = query_tools.run_query(None, SCOPE, {"sql": f"SELECT SUM({home.name}) FROM hmis WHERE year = '2019-2020' "
                                                     "AND period = 'Full year (Apr–Mar)'", "explain": "home"})
    assert out["figures_used"] == [home.label]


def test_the_plainer_name_is_kept():
    from app.modules.agent.query import hygiene
    from app.modules.agent.query.view import ViewFigure

    def fig(name, label):
        return ViewFigure(name=name, table="state_figures", column=name, label=label, unit="", kind="count",
                          combine="", source="Website", years=["2026-2027"], definition="")
    rows = pd.DataFrame([{"state": s, "year": "2026-2027", "figure": n, "value": v}
                         for n in ("a", "b") for s, v in (("Bihar", 1.0), ("Assam", 2.0), ("Kerala", 3.0))])
    figures = [fig("a", "% ABHAs Created Vs Est. Population · ABHA"), fig("b", "Ayushman Bharat Health Accounts")]
    assert hygiene.duplicates(figures, {"state_figures": rows}) == {0}


def _fig(name, label, table="state_figures"):
    from app.modules.agent.query.view import ViewFigure
    return ViewFigure(name=name, table=table, column=name, label=label, unit="", kind="count",
                      combine="", source="Website", years=["2026-2027"], definition="")


def _state_rows(*names):
    return pd.DataFrame([{"state": s, "year": "2026-2027", "figure": n, "value": v}
                         for n in names for s, v in (("Bihar", 1.0), ("Assam", 2.0), ("Kerala", 3.0))])


def test_two_entries_for_the_same_column_are_both_kept():
    from app.modules.agent.query import hygiene
    hmis = pd.DataFrame({"x": [1.0, 2.0, 3.0]})
    figures = [_fig("x", "Measles Coverage", "hmis"), _fig("x", "% Infants given Measles + MR", "hmis")]
    assert hygiene.duplicates(figures, {"hmis": hmis}) == set()


def test_a_state_only_copy_of_a_live_figures_state_values_is_dropped():
    from app.modules.agent.query import hygiene
    web = pd.DataFrame({"abha": [5.0, 6.0, 7.0]})  # the live figure's districts
    figures = [_fig("abha", "Ayushman Bharat Health Accounts", "web"),
               _fig("pct_abhas", "% ABHAs Created Vs Est. Population · ABHA")]
    assert hygiene.duplicates(figures, {"web": web, "state_figures": _state_rows("abha", "pct_abhas")}) == {1}
