"""Panel rulebook for the Explore section (spec §7)."""
import json

import pandas as pd

from app.modules.dashboard import meaning, rules, scope as sc, trust
from app.modules.dashboard_report.figures import Figure
from app.modules.dashboard_report.summary import ScopeValues
from tests.dashboard import helpers as h


def _inputs(ctx, fid, **filters):
    s = sc.resolve(ctx, sc.Filters(**filters))
    fig = ctx.by_id[fid]
    m = meaning.resolve([fig], {}, {})[fid]
    return rules.inputs_for(ctx, s, fig, m)


def _types(panels):
    return [p.type for p in panels]


def _in_order(types, wanted):
    positions = [types.index(t) for t in wanted]
    return positions == sorted(positions)


def _json_safe(panels):
    for p in panels:
        json.dumps(p.public(), allow_nan=False)


def test_rate_india_scope_gets_map_ranking_movers_table():
    panels = rules.explore_panels(_inputs(h.context(), "pct_anc4_hmis"), {})
    types = _types(panels)
    assert {"map", "ranking", "movers", "table"} <= set(types)
    assert _in_order(types, ["map", "ranking", "movers", "table"])
    assert "share" not in types and "trend" not in types      # a rate; only 2 distinct periods
    _json_safe(panels)
    m = next(p for p in panels if p.type == "map")
    assert m.maps == ["in-states"] and m.renderer == "leaflet" and m.map["name"] == "in-states"
    assert m.option is None and m.public()["renderer"] == "leaflet"
    assert m.why.startswith("Rate, 6 states with values")


def test_one_period_no_trend_no_movers():
    df = h.merged_frame()
    df = df[(df["year"] == h.YEARS[1]) & (df["period_hmis"] == h.FY)].drop(columns=["pct_inst_del_prev_hmis"])
    types = _types(rules.explore_panels(_inputs(h.context(df), "pct_anc4_hmis"), {}))
    assert not {"trend", "ytd_trend", "movers", "current_vs_previous"} & set(types)
    assert "ranking" in types


def _windows_frame():
    df = h.merged_frame()
    extra = []
    for period, scale in (("MonthUpToSeptember", 0.5), ("MonthUpToDecember", 0.75)):
        rows = df[df["period_hmis"] == h.FY].copy()
        rows["period_hmis"] = period
        rows["deliveries_hmis"] = rows["deliveries_hmis"] * scale
        extra.append(rows)
    return pd.concat([df] + extra, ignore_index=True)


def test_ytd_windows_give_ytd_trend_not_rank_over_time():
    inp = _inputs(h.context(_windows_frame()), "deliveries_hmis")
    assert len(inp.ytd_windows) == 2 and len(inp.ytd_windows[-1][1]) == 4
    panels = rules.explore_panels(inp, {})
    types = _types(panels)
    assert "ytd_trend" in types and "trend" not in types and "rank_over_time" not in types
    ytd = next(p for p in panels if p.type == "ytd_trend")
    assert [s["name"] for s in ytd.option["series"]] == list(h.YEARS)
    assert "Year to date" in ytd.option["subtitle"]["text"]


def test_count_gets_ranking_and_treemap_never_map():
    panels = rules.explore_panels(_inputs(h.context(), "deliveries_hmis"), {})
    types = _types(panels)
    assert "ranking" in types and "share" in types and "map" not in types
    share = next(p for p in panels if p.type == "share")
    bihar = next(n for n in share.option["series"][0]["data"] if n["x"] == "Bihar")
    assert bihar["filter"] == {"state": "Bihar"}           # one level; a click drills into Bihar
    _json_safe(panels)


def test_over_100_place_not_in_ranking_or_movers_but_in_table():
    panels = rules.explore_panels(_inputs(h.context(), "pct_inst_del_hmis", state="Bihar"), {})
    by = {p.type: p for p in panels}
    ranked = [d["x"] for d in by["ranking"].option["series"][0]["data"]]
    assert "Patna" not in ranked and len(ranked) == 5
    assert "Patna" not in [d["x"] for d in by["movers"].option["series"][0]["data"]]
    row = next(r for r in by["table"].rows if r["place"] == "Patna")
    assert row["flags"] == ["over_100"] and row["rank"] is None and row["value"] == h.OVER_100
    assert any(f["type"] == "over_100" for f in by["ranking"].flags)


def test_state_scope_map_is_district_map_name():
    panels = rules.explore_panels(_inputs(h.context(), "pct_anc4_hmis", state="Bihar"), {})
    m = next(p for p in panels if p.type == "map")
    assert m.maps == ["in-10-districts"]
    assert {a["name"] for a in m.map["areas"]} == {
        "Patna", "Gaya", "Nalanda", "Muzaffarpur", "Bhagalpur", "Darbhanga"}
    assert m.map["areas"][0]["filter"] == {"state": "Bihar", "district": "Bhagalpur"}


def test_fewer_than_5_places_no_map_no_ranking():
    types = _types(rules.explore_panels(_inputs(h.context(), "pct_anc4_hmis", state="Kerala"), {}))
    assert "map" not in types and "ranking" not in types and "table" in types


def _synthetic(n=60):
    ctx = h.context()
    s = sc.resolve(ctx, sc.Filters())
    figs = []
    for i, fid in enumerate(("r1", "r2", "r3")):
        figs.append(Figure(id=fid, label=f"Rate {i}", group="HMIS", unit="%", kind="rate", direction="up",
                           spec={"id": fid}, columns=[f"{fid}_hmis"]))
    places = {f.id: {f"P{j:02d}": float(j + k) for j in range(n)} for k, f in enumerate(figs)}
    sv = ScopeValues(level="state", overall={f.id: 50.0 for f in figs}, previous={},
                     places=places, previous_places={}, parent={}, reporting={}, prev_mode={},
                     sub_places=sorted(places["r1"]))
    ms = meaning.resolve(figs, {}, {})
    others = [rules.Other(f, ms[f.id], places[f.id], 50.0, {}) for f in figs[1:]]
    return rules.Inputs(ctx=ctx, scope=s, figure=figs[0], meaning=ms["r1"], values=sv, trend=[],
                        ytd_windows=[], district_values=None, place_flags={}, figure_flags=[],
                        others=others)


def test_ranking_trims_to_top_and_bottom_10_over_25_places():
    panels = rules.explore_panels(_synthetic(), {})
    ranking = next(p for p in panels if p.type == "ranking")
    names = [d["x"] for d in ranking.option["series"][0]["data"]]
    assert len(names) == 20 and names[0] == "P59" and names[-1] == "P00"    # best at the top
    assert "top and bottom 10" in ranking.why
    assert "map" not in _types(panels)                       # no outline knows "P00"


def test_place_indicator_heatmap_capped_at_40_places():
    panels = rules.explore_panels(_synthetic(), {})
    heat = next(p for p in panels if p.type == "place_indicator")
    assert len(heat.option["series"]) == 40
    assert len(heat.option["series"][0]["data"]) == 3
    _json_safe(panels)


def test_chart_override_map_as_ranking_and_unknown_ignored():
    inp = _inputs(h.context(), "pct_anc4_hmis")
    panels = rules.explore_panels(inp, {"explore.map": "ranking"})
    shown = next(p for p in panels if p.key == "explore.map")
    assert shown.type == "ranking" and shown.renderer == "apexcharts"
    assert "explore.ranking" not in {p.key for p in panels}
    ranking = next(p for p in rules.explore_panels(inp, {"explore.ranking": "pie"}) if p.type == "ranking")
    assert ranking.option["chart"]["type"] == "bar"


def test_neutral_movers_are_grey():
    panels = rules.explore_panels(_inputs(h.context(), "deliveries_hmis"), {})
    movers = next(p for p in panels if p.type == "movers")
    from app.modules.dashboard.charts.palette import NEUTRAL
    assert {d["fillColor"] for d in movers.option["series"][0]["data"]} == {NEUTRAL}


def test_funnel_falls_back_to_bars_when_a_step_grows():
    ctx = h.context()
    s = sc.resolve(ctx, sc.Filters())
    figs = [Figure(id=i, label=i, group="HMIS", unit="", kind="count", direction="up", spec={"id": i},
                   columns=[f"{i}_x"]) for i in ("a", "b", "c")]
    ms = meaning.resolve(figs, {}, {})
    ms["a"].steps = ("a", "b", "c")
    sv = ScopeValues(level="state", overall={"a": 100.0}, previous={}, places={"a": {}},
                     previous_places={}, parent={}, reporting={}, prev_mode={})

    def run(b_value):
        others = [rules.Other(figs[1], ms["b"], {}, b_value), rules.Other(figs[2], ms["c"], {}, 50.0)]
        inp = rules.Inputs(ctx=ctx, scope=s, figure=figs[0], meaning=ms["a"], values=sv, trend=[],
                           ytd_windows=[], district_values=None, place_flags={}, figure_flags=[],
                           others=others)
        return next(p for p in rules.explore_panels(inp, {}) if p.type == "funnel")
    assert run(80.0).option["plotOptions"]["bar"]["isFunnel"] is True
    grown = run(120.0)
    assert not grown.option["plotOptions"]["bar"].get("isFunnel") and "larger" in grown.why


def test_flags_from_trust_on_ranking():
    inp = _inputs(h.context(), "pct_inst_del_hmis", state="Bihar")
    assert inp.place_flags == {"Patna": ["over_100"]}
    assert trust.rankable(inp.places, inp.place_flags).keys() == {
        "Gaya", "Nalanda", "Muzaffarpur", "Bhagalpur", "Darbhanga"}
