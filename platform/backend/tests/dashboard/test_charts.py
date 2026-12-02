"""ECharts option builders: plain JSON, click filters, one property each."""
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


def _check(opt, clickable=True):
    json.dumps(opt, allow_nan=False)
    assert not any(callable(n) for n in _walk(opt))
    if clickable:
        assert any(isinstance(n, dict) and n.get("filter") == F for n in _walk(opt))
    # Text colours are the theme's: no textStyle colour, no axis label colour.
    for n in _walk(opt):
        if isinstance(n, dict):
            assert "textStyle" not in n or "color" not in n["textStyle"]
            for axis in ("xAxis", "yAxis"):
                if isinstance(n.get(axis), dict):
                    assert "color" not in n[axis].get("axisLabel", {})
    return opt


def _items(n=3):
    return [{"name": f"P{i}", "value": 10.0 * i, "text": f"{10 * i}%", "tip": f"P{i}: {10 * i}%",
             "filter": F, "verdict": "better" if i % 2 else "worse"} for i in range(1, n + 1)]


def test_label_on():
    assert palette.label_on("#0e3d7e") == "#ffffff"
    assert palette.label_on("#cce3fd") == "#191919"


def test_ranked_bars_reference_line():
    opt = _check(bars.ranked_bars(_items(), "%", ("India", 93.8), highlight="P2"))
    assert opt["series"][0]["markLine"]["data"] == [{"xAxis": 93.8}]
    assert opt["series"][0]["data"][1]["itemStyle"]["color"] == palette.HIGHLIGHT
    assert opt["grid"]["left"] >= 150


def test_dot_plot():
    opt = _check(bars.dot_plot(_items(), "%", ("Bihar", 20.0)))
    assert opt["series"][0]["type"] == "scatter"


def test_diverging_bar_colours():
    items = [{"name": "a", "value": 2.0, "verdict": "better", "filter": F},
             {"name": "b", "value": -1.0, "verdict": "worse", "filter": F},
             {"name": "c", "value": 0.5, "verdict": "neutral", "filter": F}]
    data = _check(bars.diverging_bars(items, "pts"))["series"][0]["data"]
    assert [d["itemStyle"]["color"] for d in data] == [palette.GOOD, palette.BAD, palette.NEUTRAL]


def test_grouped_and_breakdown_bars():
    _check(bars.grouped_bars(["a", "b"], [{"name": "2019-20", "values": [1, 2], "filters": [F, F]},
                                         {"name": "2018-19", "values": [1, None]}]))
    _check(bars.breakdown_bars(_items(), "", stacked=False))
    stacked = bars.breakdown_bars([{"name": "A", "parts": [{"name": "x", "value": 1}, {"name": "y", "value": 2}]}],
                                  "", stacked=True)
    _check(stacked, clickable=False)
    assert {s["stack"] for s in stacked["series"]} == {"total"}


def test_choropleth_map_name():
    opt = _check(cmap.choropleth("in-states", _items(), 10, 30, "10%", "30%"))
    assert opt["series"][0]["map"] == "in-states"
    assert opt["visualMap"]["inRange"]["color"] == palette.SEQUENTIAL


def test_place_indicator_heatmap_flagged_border():
    cells = [{"x": 0, "y": 0, "score": 90, "text": "112%", "tip": "t", "filter": F, "flagged": True},
             {"x": 0, "y": 1, "score": 10, "text": "40%", "tip": "t", "filter": F}]
    opt = _check(heatmap.place_indicator_heatmap(["A", "B"], [{"label": "X"}], cells))
    data = opt["series"][0]["data"]
    assert data[0]["itemStyle"]["borderColor"] == palette.BAD
    assert data[0]["label"]["color"] == "#ffffff" and data[1]["label"]["color"] == "#191919"


def test_relationship_and_period_heatmaps():
    opt = _check(heatmap.relationship_heatmap(["a", "b"], [(0, 1, 0.8), (1, 0, 0.8), (0, 0, 1.0)]),
                 clickable=False)
    assert opt["visualMap"]["min"] == -1 and opt["visualMap"]["inRange"]["color"] == palette.DIVERGING
    _check(heatmap.place_period_heatmap(["A"], ["Q1", "Q2"],
                                        [{"x": 0, "y": 0, "score": 50, "text": "5", "tip": "t", "filter": F}]))


def test_treemap_zooms():
    nodes = [{"name": "Bihar", "value": 10, "filter": F,
              "children": [{"name": "Patna", "value": 6, "filter": {"state": "Bihar", "district": "Patna"}}]}]
    opt = _check(treemap.treemap(nodes))
    assert opt["series"][0]["leafDepth"] == 1 and opt["series"][0]["nodeClick"] == "zoomToNode"


def test_scatter_bubbles_and_medians():
    pts = [{"name": "A", "x": 1, "y": 2, "size": 100, "tip": "t", "filter": F, "label": True},
           {"name": "B", "x": 2, "y": 3, "size": 25, "tip": "t", "filter": F, "label": False}]
    opt = _check(scatter.scatter(pts, "x", "y", (1.5, 2.5)))
    sizes = [d["symbolSize"] for d in opt["series"][0]["data"]]
    assert sizes[0] > sizes[1]
    assert opt["series"][0]["markLine"]["data"] == [{"xAxis": 1.5}, {"yAxis": 2.5}]


def test_boxplot():
    opt = _check(boxplot.boxplot([("Bihar", [1, 2, 3, 4, 5])]))
    assert opt["series"][0]["data"][0]["value"] == [1, 2, 3, 4, 5]


def test_funnel_keeps_order():
    opt = _check(funnel.funnel([{"name": "a · 10 · 100%", "value": 10}, {"name": "b · 8 · 80%", "value": 8}]),
                 clickable=False)
    assert opt["series"][0]["sort"] == "none"
    assert [d["value"] for d in opt["series"][0]["data"]] == [10, 8]


def test_trend_and_bump():
    opt = _check(line.trend(["Q1", "Q2"], [{"name": "X", "values": [1.0, None], "filter_by_index": [F, F]}],
                            "%", "Year to date"))
    assert opt["series"][0]["data"][1]["value"] is None
    opt = _check(line.bump(["2018", "2019"], [{"name": "Bihar", "ranks": [3, 1], "filter": F}]))
    assert opt["yAxis"]["inverse"] is True


def test_histogram():
    opt = _check(histogram.histogram([(70.0, 75.0, 3), (75.0, 80.0, 5)], "%", "districts"), clickable=False)
    assert opt["xAxis"]["data"] == ["70–75%", "75–80%"]
