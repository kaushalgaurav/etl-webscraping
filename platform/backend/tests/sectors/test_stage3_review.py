"""What the independent review of the pattern arrows found, each as it was reproduced."""
import numpy as np
import pandas as pd
import pytest

from app.modules.sectors import patterns, whatif
from app.modules.sectors.arrows import Links
from app.modules.sectors.whatif import Num
from tests.sectors.conftest import at, saved
from tests.sectors.fake_assistant import FakeAssistant
from tests.sectors.test_patterns import BIRTHS, INFANT, STAFF, STATES, STEPS, WAYS, _p, build, made_up

SECTOR = 7251


def _web(unit, *ps):
    return whatif.Web({"figures": {k: {"unit": unit if k == "y" else "count"} for k in "xzy"}, "patterns": {"y": list(ps)}})


def test_a_value_already_past_100_percent_or_below_zero_never_moves_the_wrong_way():
    up = whatif.solve(_web("percent", _p("x", .4, .3, .5)), {"x": Num(10.), "y": Num(108.)}, {"x": Num(10.5)}).after["y"]
    assert up.value == pytest.approx(108)              # can't go further past 100%, and must not fall
    down = whatif.solve(_web("percent", _p("x", .4, .3, .5)), {"x": Num(10.), "y": Num(108.)}, {"x": Num(9.)}).after["y"]
    assert down.value == pytest.approx(108 * .9 ** .4)
    growth = whatif.solve(_web("percent", _p("x", .1, .1, .1, "raw")), {"x": Num(10.), "y": Num(-2.)}, {"x": Num(11.)}).after["y"]
    assert growth.value == pytest.approx(-1.9)


def _panel(names, cols, units, steps, directions=None):
    v = pd.DataFrame([{"figure_key": k, "place": f"p{i}", "start_year": 2010 + j, "value": c[i, j]}
                      for k, c in zip(names, cols) for i in range(c.shape[0]) for j in range(c.shape[1])])
    v = v.assign(period=v["start_year"].astype(str), unusual=False)
    figs = {k: {"name": k, "unit": u, "step": s, "period_kind": "calendar", "direction": (directions or {}).get(k)}
            for k, u, s in zip(names, units, steps)}
    return figs, {p: {"level": "state"} for p in v["place"].unique()}, v


def _find(*args, **kwargs):
    return patterns.find(*_panel(*args, **kwargs), Links(), lambda pairs: set(pairs))[0]


def _walks(rng, n=20, t=14, size=.06):
    return np.cumsum(rng.normal(0, size, (n, t)), 1)


@pytest.mark.parametrize("directions, kept", [
    ({"x": "higher", "y": "lower"}, False), ({"x": "higher", "y": "higher"}, True), ({"x": "higher", "y": "neither"}, True)])
def test_a_link_against_what_the_figures_mean_is_dropped(directions, kept):
    rng = np.random.default_rng(1)
    x = _walks(rng)
    out = _find("xy", [100 * np.exp(x), 10 * np.exp(.7 * x + _walks(rng, size=.01))], ["count"] * 2,
                ["coverage", "impact"], directions)
    assert bool(out) is kept


def test_a_zero_in_one_small_place_does_not_let_big_places_decide():
    rng = np.random.default_rng(2)
    size = np.exp(rng.normal(0, 1.5, (20, 1)))
    x = _walks(rng)
    a, b = 100 * size * np.exp(x), 50 * size * np.exp(.6 * x + _walks(rng, size=.01))
    b[3, 4] = 0
    out = _find("xy", [a, b], ["count"] * 2, ["resources", "impact"])
    assert [(p["scale"], p["places"]) for p in out] == [("log", 19)] and out[0]["strength"] == pytest.approx(.6, abs=.1)


def test_counts_of_mixed_sizes_with_zeros_are_not_linked_by_national_swings():
    found = 0
    for seed in range(40):
        rng = np.random.default_rng(seed)
        size = np.exp(rng.normal(0, 1.5, (20, 1)))
        cols = [100 * size * np.exp(np.cumsum(rng.normal(0, .1, (1, 12)), 1) + _walks(rng, t=12, size=.03)) for _ in "xy"]
        cols[1][5, 2] = 0
        found += len(_find("xy", cols, ["count"] * 2, ["resources", "impact"]))
    assert found <= 1


def test_the_sentence_never_describes_a_bigger_move_than_the_data_showed():
    rng = np.random.default_rng(3)
    x = _walks(rng, size=.001)
    out = _find("xy", [100 * np.exp(x), 10 * np.exp(-8 * x + _walks(rng, size=.0005))], ["count"] * 2, ["resources", "impact"])[0]
    text = patterns.sentence(out, "X", "Y")
    assert "10% higher" not in text and out["step"] / 100 <= np.expm1(out["widest"]) and "100%" not in text

    share = np.full((20, 14), .3)
    share[:9] += np.cumsum(rng.normal(0, .01, (9, 14)), 1)
    share[0, 0] = 0                                    # a share stays on its own scale
    out = _find("xy", [share, .5 - .5 * share + rng.normal(0, .001, share.shape)], ["fraction"] * 2, ["resources", "impact"])[0]
    assert out["scale"] == "raw" and 0 < out["step"] <= out["widest"]


@pytest.fixture(scope="module")
def made():
    return build(SECTOR, made_up(), FakeAssistant(steps=STEPS, directions=WAYS))


def test_a_pattern_into_a_figure_the_person_set_is_not_cited(made):
    c, figs, _ = made
    out = c.post(f"{at(SECTOR)}/what-if", json={"place": "Bihar", "changes": [
        {"figure": figs[STAFF], "percent": 10}, {"figure": figs[BIRTHS], "percent": -5}]}).json()
    assert not any(n.startswith(f"Where {STAFF}") and BIRTHS in n for n in out["notes"])
    assert any(n.startswith(f"Where {BIRTHS}") for n in out["notes"])


def test_a_very_steep_pattern_does_not_crash():
    out = whatif.solve(_web("count", _p("x", -60, -80, -40), _p("z", 90, 80, 95)),
                       {"x": Num(10.), "z": Num(1.), "y": Num(5.)}, {"x": Num(1e-5), "z": Num(1e9)}).after["y"]
    assert np.isfinite([out.value, out.lo, out.hi]).all()


def test_a_fault_in_the_pattern_step_does_not_rebuild_for_ever(db, monkeypatch):
    def broken(*_a, **_k):
        raise RuntimeError("x")

    monkeypatch.setattr(patterns, "find", broken)
    build(SECTOR + 1, made_up(), FakeAssistant(steps=STEPS, directions=WAYS))
    model = saved(db, SECTOR + 1).model
    assert model["missing_answers"] is False and model["patterns"] == {}
    assert any("Patterns between figures could not be looked for" in n for n in model["summary"]["notes"])
