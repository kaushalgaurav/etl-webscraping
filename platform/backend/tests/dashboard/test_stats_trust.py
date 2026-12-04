"""Descriptive statistics and trust flags."""
import json
import math

from app.modules.dashboard import meaning, scope as sc, stats, trust
from app.modules.dashboard_report.figures import Figure
from app.modules.dashboard_report.summary import ScopeValues, scope_values
from tests.dashboard import helpers as h

NAN = float("nan")


def _meaning(**kw):
    base = dict(figure_id="f", key="f", label="F", direction="up", theme=None, kind="rate")
    return meaning.Meaning(**{**base, **kw})


def _sv(places, sub_places, fid="f", prev_mode=None):
    return ScopeValues(level="state", overall={fid: 1.0}, previous={}, places={fid: places},
                       previous_places={}, parent={}, reporting={fid: len(places)},
                       prev_mode={fid: prev_mode}, sub_places=sub_places)


def _fig(**kw):
    base = dict(id="f", label="F", group="HMIS", unit="%", kind="rate", direction="up",
                spec={"id": "f"}, columns=["f_hmis"])
    return Figure(**{**base, **kw})


def test_spearman_known_value():
    a = {str(i): float(i) for i in range(10)}
    b = {str(i): float(i * i) for i in range(10)}
    rho, n = stats.spearman(a, b)
    assert rho == 1.0 and n == 10
    rho, _ = stats.spearman(a, {k: -v for k, v in b.items()})
    assert rho == -1.0


def test_spearman_too_few_or_constant_returns_none():
    assert stats.spearman({"a": 1, "b": 2}, {"a": 1, "b": 2}) == (None, 2)
    same = {str(i): 5.0 for i in range(10)}
    assert stats.spearman(same, {str(i): float(i) for i in range(10)})[0] is None


def test_mad_zero_spread_gives_empty():
    assert stats.mad_z({"a": 1.0, "b": 1.0, "c": 1.0, "d": 9.0}) == {}
    z = stats.mad_z({"a": 1.0, "b": 2.0, "c": 3.0, "d": 4.0, "e": 100.0})
    assert z["e"] > 3.5 and abs(z["c"]) < 1e-9


def test_quantiles_and_five_number():
    assert stats.quantiles([1.0, 2.0, 3.0, 4.0, 5.0]) == (2.0, 3.0, 4.0)
    assert stats.five_number([5.0, 1.0, 3.0, 2.0, 4.0]) == [1.0, 2.0, 3.0, 4.0, 5.0]
    assert stats.quantiles([1.0]) is None


def test_bins_percent_edges():
    out = stats.bins([12.0, 55.0, 71.0, 74.0, 99.0, 100.0, 112.0], percent=True)
    edges = [(lo, hi) for lo, hi, _ in out]
    assert edges[0] == (10.0, 20.0)
    assert (70.0, 75.0) in edges and (95.0, 100.0) in edges
    assert edges[-1][0] == 100.0           # values above 100% get their own last bin
    assert sum(n for _, _, n in out) == 7
    plain = stats.bins([float(i) for i in range(40)])
    assert len(plain) == 8 and sum(n for _, _, n in plain) == 40


def test_over_100_flag_counts_and_rankable_excludes():
    ctx = h.context()
    s = sc.resolve(ctx, sc.Filters(state="Bihar"))
    fig = ctx.by_id["pct_inst_del_hmis"]
    m = meaning.resolve([fig], {}, {})[fig.id]
    sv = scope_values(ctx, s.period, "Bihar", [fig])
    places = sv.places[fig.id]
    flags = trust.place_flags(m, fig.unit, places)
    assert flags["Patna"] == ["over_100"]
    ranked = trust.rankable(places, flags)
    assert "Patna" not in ranked and len(ranked) == 5
    figure_flags = trust.figure_flags(m, fig, sv, s, [])
    over = next(f for f in figure_flags if f.type == "over_100")
    assert over.text == "Includes 1 value above 100%" and over.places == ("Patna",)


def test_negative_count_flag():
    m = _meaning(kind="count")
    flags = trust.place_flags(m, "", {"a": -3.0, "b": 4.0, "c": None})
    assert flags == {"a": ["negative"]}


def test_low_coverage_flag():
    sv = _sv({"a": 1.0, "b": None, "c": None}, ["a", "b", "c", "d"])
    s = sc.resolve(h.context(), sc.Filters())
    types = [f.type for f in trust.figure_flags(_meaning(), _fig(), sv, s, [])]
    assert "low_coverage" in types
    sv = _sv({"a": 1.0, "b": 2.0, "c": None}, ["a", "b", "c", "d"])
    assert "low_coverage" not in [f.type for f in trust.figure_flags(_meaning(), _fig(), sv, s, [])]


def test_reported_only_text_with_and_without_reference():
    s = sc.resolve(h.context(), sc.Filters())
    sv = _sv({"a": 1.0}, ["a"])
    f = trust.figure_flags(_meaning(reported_only=True), _fig(), sv, s, [])
    assert next(x for x in f if x.type == "reported_only").text == "Reported by facilities only."
    ref = {"value": 28, "label": "SRS 2020: 28 per 1,000 live births"}
    f = trust.figure_flags(_meaning(reported_only=True, reference=ref), _fig(), sv, s, [])
    assert "SRS 2020: 28 per 1,000 live births" in next(x for x in f if x.type == "reported_only").text


def test_no_period_and_unmatched_flags():
    s = sc.resolve(h.context(), sc.Filters())
    sv = _sv({"a": 1.0}, ["a"])
    web = _fig(id="f", group="Website", columns=["web_x"], undated=True, period_text="total up to 02 Dec 2026")
    flags = {f.type: f for f in trust.figure_flags(_meaning(), web, sv, s, [{"name": "Xyz", "state": None}])}
    assert "no_period" in flags and flags["unmatched_places"].places == ("Xyz",)


def test_no_nan_anywhere():
    vals = {"a": NAN, "b": 1.0, "c": 2.0, "d": None, "e": 3.0, "f": 4.0, "g": 5.0}
    out = {
        "clean": stats.clean(vals),
        "mad": stats.mad_z(stats.clean(vals)),
        "spearman": stats.spearman(vals, {k: (v or 0) for k, v in vals.items() if k != "a"}),
        "five": stats.five_number(list(stats.clean(vals).values())),
        "bins": stats.bins(list(stats.clean(vals).values())),
        "flags": trust.place_flags(_meaning(), "%", vals),
        "rank": trust.rankable(vals, {}),
    }
    json.dumps(out, allow_nan=False)
    assert not any(isinstance(v, float) and math.isnan(v) for v in out["rank"].values())
