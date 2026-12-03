"""Chart builders: ApexCharts options (plain JSON) and the Leaflet map payload.

The portal draws every option in one generic ApexCharts box. Points carry `tip`
(tooltip text), `text` (data-label text), `filter` (click) and `label_color`; the
`nimbli` block says which of the box's generic helpers to switch on."""
import json

from app.modules.dashboard.charts import (bars, boxplot, funnel, heatmap, histogram, line, map as cmap,
                                          palette, scatter, treemap)

F = {"state": "Bihar"}


def _walk(node):
    yield node
    if isinstance(node, dict):
        for v in node.values():
            yield from _walk(v)
    elif isinstance(node, list):
        for v in node:
            yield from _walk(v)


def _points(opt):
    return [d for s in opt["series"] for d in s["data"]]


def _check(opt, clickable=True, kind=None):
    json.dumps(opt, allow_nan=False)
    assert not any(callable(n) for n in _walk(opt))
    assert opt["chart"]["toolbar"] == {"show": False}
    if kind:
        assert opt["chart"]["type"] == kind
    assert set(opt["nimbli"]) == {"tips", "labels", "label_colors", "axes"}
    if clickable:
        assert any(isinstance(n, dict) and n.get("filter") == F for n in _walk(opt))
    # Text colours belong to the portal's theme (chart.foreColor, axis label colours).
    assert "foreColor" not in opt["chart"]
    for axis in ("xaxis", "yaxis"):
        for a in (opt.get(axis) if isinstance(opt.get(axis), list) else [opt.get(axis) or {}]):
            assert "colors" not in (a.get("labels") or {}).get("style", {})
    return opt


def _items(n=3):
    return [{"name": f"P{i}", "value": 10.0 * i, "text": f"{10 * i}%", "tip": f"P{i}: {10 * i}%",
             "filter": F, "verdict": "better" if i % 2 else "worse"} for i in range(1, n + 1)]


def test_label_on():
    assert palette.label_on("#0e3d7e") == "#ffffff"
    assert palette.label_on("#cce3fd") == "#191919"


def test_ranked_bars_horizontal_with_reference_and_highlight():
    opt = _check(bars.ranked_bars(_items(), "%", ("India", 93.8), highlight="P2"), kind="bar")
    assert opt["plotOptions"]["bar"]["horizontal"] is True
    first = opt["series"][0]["data"][0]
    assert first == {"x": "P1", "y": 10.0, "fillColor": palette.ACCENT, "tip": "P1: 10%", "text": "10%",
                     "filter": F}
    assert opt["series"][0]["data"][1]["fillColor"] == palette.HIGHLIGHT
    assert opt["annotations"]["xaxis"][0]["x"] == 93.8
    assert opt["annotations"]["xaxis"][0]["label"]["text"] == "India"
    assert opt["nimbli"] == {"tips": True, "labels": True, "label_colors": True, "axes": {"x": "%"}}
    # Labels sit just past the bar end (never clipped inside a short bar), in the theme's text colour:
    # no label_color on the points, so the box falls back to the theme.
    assert opt["dataLabels"]["textAnchor"] == "start" and opt["dataLabels"]["offsetX"] > 0
    assert all("label_color" not in d for d in opt["series"][0]["data"])
    assert opt["plotOptions"]["bar"]["dataLabels"]["position"] == "top"


def test_diverging_bar_colours():
    items = [{"name": "a", "value": 2.0, "verdict": "better", "filter": F},
             {"name": "b", "value": -1.0, "verdict": "worse", "filter": F},
             {"name": "c", "value": 0.5, "verdict": "neutral", "filter": F}]
    opt = _check(bars.diverging_bars(items, "pts"), kind="bar")
    assert [d["fillColor"] for d in _points(opt)] == [palette.GOOD, palette.BAD, palette.NEUTRAL]
    assert opt["nimbli"]["axes"] == {"x": " pts"}


def test_grouped_and_breakdown_bars():
    opt = _check(bars.grouped_bars(["a", "b"], [{"name": "2019-20", "values": [1, 2], "filters": [F, F]},
                                               {"name": "2018-19", "values": [1, None]}]), kind="bar")
    assert opt["plotOptions"]["bar"]["horizontal"] is False and opt["legend"]["show"] is True
    assert [d["y"] for d in opt["series"][1]["data"]] == [1, None]
    _check(bars.breakdown_bars(_items(), "", stacked=False), kind="bar")
    stacked = bars.breakdown_bars([{"name": "A", "parts": [{"name": "x", "value": 1}, {"name": "y", "value": 2}]}],
                                  "", stacked=True)
    _check(stacked, clickable=False)
    assert stacked["chart"]["stacked"] is True and [s["name"] for s in stacked["series"]] == ["x", "y"]


def test_choropleth_is_a_leaflet_payload():
    out = cmap.choropleth("in-states", _items(), [10.0, 20.0, 30.0], lambda v: f"{v:.0f}%")
    json.dumps(out, allow_nan=False)
    assert out["name"] == "in-states"
    assert out["borders"] == "none"         # state map: district lines drawn in the fill colour
    assert cmap.choropleth("in-10-districts", _items(), [10.0, 30.0], str)["borders"] == "areas"
    areas = {a["name"]: a for a in out["areas"]}
    assert areas["P1"]["color"] == palette.SEQUENTIAL[0] and areas["P3"]["color"] == palette.SEQUENTIAL[-1]
    assert areas["P2"]["tip"] == "P2: 20%" and areas["P2"]["filter"] == F and areas["P2"]["value"] == 20.0
    assert out["legend"][0]["color"] == palette.SEQUENTIAL[0] and out["legend"][-1]["color"] == palette.SEQUENTIAL[-1]
    assert out["legend"][0]["label"].startswith("10%") and out["legend"][-1]["label"].endswith("30%")


def test_choropleth_steps_hold_equal_numbers_of_places():
    """Most states at 93-100% must not all get the darkest colour (quantile steps)."""
    values = [50.0, 93.0, 94.0, 95.0, 96.0, 97.0, 98.0, 99.0, 100.0, 99.5, 98.5, 97.5, 96.5, 95.5]
    items = [{"name": f"S{i}", "value": v, "tip": "t"} for i, v in enumerate(values)]
    out = cmap.choropleth("in-states", items, values, lambda v: f"{v:.1f}%")
    colours = {a["color"] for a in out["areas"] if a["value"] >= 93}
    assert len(colours) >= 5
    assert len(out["legend"]) == len(palette.SEQUENTIAL)
    assert cmap.choropleth("in-states", items[:2], [7.0, 7.0], str)["areas"][0]["color"] in palette.SEQUENTIAL


def test_place_indicator_heatmap_rows_top_down_with_band_ranges():
    cells = [{"x": 0, "y": 0, "score": 90, "text": "112%", "tip": "t · not ranked (flagged)", "filter": F,
              "flagged": True},
             {"x": 0, "y": 1, "score": 10, "text": "40%", "tip": "t", "filter": F}]
    opt = _check(heatmap.place_indicator_heatmap(["A", "B"], [{"label": "X"}], cells), kind="heatmap")
    assert [s["name"] for s in opt["series"]] == ["B", "A"]         # ApexCharts draws the first series at the bottom
    a = opt["series"][1]["data"][0]
    assert (a["x"], a["y"], a["text"], a["label_color"]) == ("X", 90, "112%", "#ffffff")
    assert opt["series"][0]["data"][0]["label_color"] == "#191919"
    ranges = opt["plotOptions"]["heatmap"]["colorScale"]["ranges"]
    assert [r["color"] for r in ranges] == heatmap.BAND_COLOURS
    assert opt["nimbli"]["labels"] and opt["nimbli"]["label_colors"]
    assert opt["xaxis"]["labels"]["hideOverlappingLabels"] is False      # every indicator named


def test_relationship_and_period_heatmaps():
    opt = _check(heatmap.relationship_heatmap(["a", "b"], [(0, 1, 0.8), (1, 0, 0.8), (0, 0, 1.0)]),
                 clickable=False, kind="heatmap")
    ranges = opt["plotOptions"]["heatmap"]["colorScale"]["ranges"]
    assert ranges[0]["from"] == -1 and ranges[-1]["to"] == 1
    assert [r["color"] for r in ranges] == palette.DIVERGING
    _check(heatmap.place_period_heatmap(["A"], ["Q1", "Q2"],
                                        [{"x": 0, "y": 0, "score": 50, "text": "5", "tip": "t", "filter": F}]),
           kind="heatmap")


def test_treemap_one_level_click_to_drill():
    nodes = [{"name": "Bihar", "value": 10, "tip": "Bihar: 10", "filter": F,
              "children": [{"name": "Patna", "value": 6, "filter": {"state": "Bihar", "district": "Patna"}}]}]
    opt = _check(treemap.treemap(nodes), kind="treemap")
    assert _points(opt) == [{"x": "Bihar", "y": 10, "tip": "Bihar: 10", "filter": F}]


def test_scatter_bubbles_medians_and_named_points():
    pts = [{"name": "A", "x": 1, "y": 2, "size": 100, "tip": "t", "filter": F, "label": True},
           {"name": "B", "x": 2, "y": 3, "size": 25, "tip": "t", "filter": F, "label": False}]
    opt = _check(scatter.scatter(pts, "x name", "y name", (1.5, 2.5)), kind="bubble")
    sizes = [d["z"] for d in _points(opt)]
    assert sizes[0] > sizes[1]
    assert opt["yaxis"]["max"] > 3 and opt["xaxis"]["max"] > 2      # room so edge bubbles aren't clipped
    assert opt["xaxis"]["min"] >= 0 and opt["yaxis"]["min"] >= 0     # no negative room for positive values
    assert opt["annotations"]["xaxis"][0]["x"] == 1.5 and opt["annotations"]["yaxis"][0]["y"] == 2.5
    assert [p["label"]["text"] for p in opt["annotations"]["points"]] == ["A"]
    assert opt["xaxis"]["title"]["text"] == "x name"
    assert opt["nimbli"]["axes"] == {"x": "", "y": ""}           # both axes formatted, not "8000000.0000"
    plain = _check(scatter.scatter([{**p, "size": None} for p in pts], "x", "y", None), kind="scatter")
    assert "z" not in _points(plain)[0]


def test_boxplot_horizontal():
    opt = _check(boxplot.boxplot([("Bihar", [1, 2, 3, 4, 5])]), kind="boxPlot")
    assert _points(opt)[0]["y"] == [1, 2, 3, 4, 5] and opt["plotOptions"]["bar"]["horizontal"] is True


def test_funnel_keeps_order():
    opt = _check(funnel.funnel([{"name": "a · 10 · 100%", "value": 10}, {"name": "b · 8 · 80%", "value": 8}]),
                 clickable=False, kind="bar")
    assert opt["plotOptions"]["bar"]["isFunnel"] is True
    assert [(d["x"], d["y"]) for d in _points(opt)] == [("a · 10 · 100%", 10), ("b · 8 · 80%", 8)]


def test_trend_and_bump():
    opt = _check(line.trend(["Q1", "Q2"], [{"name": "X", "values": [1.0, None], "filter_by_index": [F, F]}],
                            "%", "Year to date"), kind="line")
    assert [d["y"] for d in _points(opt)] == [1.0, None]
    assert opt["subtitle"]["text"] == "Year to date" and opt["nimbli"]["axes"] == {"y": "%"}
    opt = _check(line.bump(["2018", "2019"], [{"name": "Bihar", "ranks": [3, 1], "filter": F}]), kind="line")
    assert opt["yaxis"]["reversed"] is True and opt["yaxis"]["min"] == 1
    assert _points(opt)[1]["tip"] == "Bihar: rank 1 in 2019"


def test_projection_option_has_dashed_projection():
    opt = _check(line.projection(["2016", "2017", "2018"], [70.0, 72.0, 74.0],
                                 ["2019", "2020"], [76.0, 78.0], [75.0, 76.5], [77.0, 79.5], "%"),
                 clickable=False, kind="line")
    assert [s["name"] for s in opt["series"]] == ["Actual", "Projection", "Likely low", "Likely high"]
    assert opt["stroke"]["dashArray"] == [0, 6, 2, 2]
    assert opt["nimbli"]["axes"] == {"y": "%"}


def test_heatmap_missing_cells_have_empty_text():
    opt = heatmap.place_indicator_heatmap(["A", "B"], [{"label": "x"}, {"label": "y"}],
                                          [{"x": 0, "y": 0, "score": 50, "text": "5", "tip": "A: 5"}])
    cells = [d for s in opt["series"] for d in s["data"]]
    assert all(d.get("text") is not None for d in cells)
    assert [d["text"] for d in cells if d["y"] is None] == ["", "", ""]


def test_histogram():
    opt = _check(histogram.histogram([(70.0, 75.0, 3), (75.0, 80.0, 5)], "%", "districts"),
                 clickable=False, kind="bar")
    assert [d["x"] for d in _points(opt)] == ["70–75%", "75–80%"]
    assert _points(opt)[0]["tip"] == "70–75%: 3 districts"
