"""Findings: one test per type with hand-made candidates, plus ranking rules."""
import json

from app.llm.guard import unsupported_numbers
from app.modules.dashboard import findings as fd, meaning, scope as sc, trust
from app.modules.dashboard_report.figures import Figure
from app.modules.dashboard_report.summary import ScopeValues
from tests.dashboard import helpers as h

INDIA = sc.resolve(h.context(), sc.Filters())
BIHAR = sc.resolve(h.context(), sc.Filters(state="Bihar"))
PATNA = sc.resolve(h.context(), sc.Filters(state="Bihar", district="Patna"))


def cand(fid, places, *, kind="rate", unit="%", direction="up", prev=None, base=None, overall=None,
         parent=None, level="state", trend=None, theme="T", columns=None, base_label="deliveries"):
    fig = Figure(id=fid, label=fid.replace("_", " ").capitalize(), group="HMIS", unit=unit, kind=kind,
                 direction=direction, spec={"id": fid}, columns=columns or [f"{fid}_hmis"])
    m = meaning.Meaning(figure_id=fid, key=fid, label=fig.label, direction=direction, theme=theme, kind=kind)
    sv = ScopeValues(level=level, overall={fid: overall}, previous={},
                     places={fid: places}, previous_places={fid: prev or {}},
                     parent={fid: parent} if parent is not None else {}, reporting={},
                     prev_mode={fid: "slice" if prev else None}, sub_places=sorted(places))
    pf = trust.place_flags(m, unit, places)
    flags = trust.figure_flags(m, fig, sv, INDIA, [])
    return fd.Candidate(figure=fig, meaning=m, values=sv, rankable=trust.rankable(places, pf),
                        base_places=base, flags=flags, place_flags=pf, trend=trend or [],
                        base_label=base_label)


def spread(n=12, low=None, start=70.0):
    out = {f"P{i:02d}": start + i * 0.5 for i in range(n)}
    if low is not None:
        out["P00"] = low
    return out


def _check_numbers(f):
    assert unsupported_numbers(f.sentence, [n["value"] for n in f.numbers]) == [], f.sentence
    json.dumps(f.public(), allow_nan=False)


def test_stands_out_lowest_place():
    c = cand("anc", spread(low=66.0), overall=70.0)       # far below, but not an "unusual" value
    found = fd.stands_out(c, INDIA)
    worst = next(f for f in found if f.key.endswith(":worst:All India"))
    assert worst.sentence.startswith("P00 has the lowest Anc at 66.0%")
    assert "below All India" in worst.sentence
    assert worst.filters == {"indicator": "anc", "state": "P00"}
    assert worst.panel.section == "finding"
    _check_numbers(worst)


def test_unconfirmed_extreme_value_does_not_stand_out():
    c = cand("anc", spread(low=40.0), overall=70.0)      # robust z >= 3.5, no previous period
    assert not [f for f in fd.stands_out(c, INDIA) if ":worst:" in f.key]
    prev = spread(low=41.0)
    c = cand("anc", spread(low=40.0), overall=70.0, prev=prev)   # also extreme last period
    assert [f for f in fd.stands_out(c, INDIA) if ":worst:" in f.key]


def test_no_stands_out_under_8_places():
    assert fd.stands_out(cand("anc", spread(n=7, low=10.0), overall=70.0), INDIA) == []


def test_gap_to_parent_threshold():
    places = {"Patna": 60.0, "Gaya": 80.0}
    c = cand("anc", places, overall=70.0, level="district")
    f = fd.gap_to_parent(c, PATNA)
    assert len(f) == 1 and f[0].sentence.startswith("Patna is 10.0 pts behind Bihar")
    _check_numbers(f[0])
    c = cand("anc", {"Patna": 66.0, "Gaya": 80.0}, overall=70.0, level="district")
    assert fd.gap_to_parent(c, PATNA) == []          # 4 points < 5
    c = cand("anc", spread(), overall=50.0, parent=70.0, level="district")
    assert "behind India" in fd.gap_to_parent(c, BIHAR)[0].sentence


def test_change_biggest_up_and_down():
    now = {f"P{i}": 70.0 + i for i in range(8)}
    prev = dict(now)
    prev["P1"] = now["P1"] - 6.0      # improved by 6
    prev["P5"] = now["P5"] + 5.0      # slipped by 5 (more than 5% of 80)
    c = cand("anc", now, prev=prev, overall=72.0)
    f = next(x for x in fd.change(c, INDIA) if not x.key.endswith("worsened:All India"))
    assert f.sentence == "P1 improved most on Anc (+6.0 pts); P5 slipped most (-5.0 pts)."
    _check_numbers(f)


def test_most_places_worsened():
    now = {f"P{i}": 70.0 for i in range(10)}
    prev = {p: 73.0 for p in now}
    prev["P0"] = 68.0
    found = fd.change(cand("anc", now, prev=prev), INDIA)
    w = next(f for f in found if "worsened" in f.key)
    assert w.sentence == "9 of 10 states got worse on Anc."
    _check_numbers(w)


def test_turning_point_needs_4_distinct_periods():
    rising = [("2016", 60.0), ("2017", 62.0), ("2018", 65.0), ("2019", 63.0)]
    f = fd.turning_point(cand("anc", spread(), trend=rising), INDIA)
    assert len(f) == 1 and f[0].sentence.startswith("Anc fell in 2019 after rising for 2 periods")
    _check_numbers(f[0])
    assert fd.turning_point(cand("anc", spread(), trend=rising[1:]), INDIA) == []


def test_concentration_top3():
    places = {f"P{i:02d}": 10.0 for i in range(12)}
    places.update({"P00": 200.0, "P01": 150.0, "P02": 100.0})
    f = fd.concentration(cand("del", places, kind="count", unit="", direction="neutral"), INDIA)
    assert f and f[0].sentence.startswith("P00, P01 and P02 hold 83% of all 540")
    _check_numbers(f[0])
    flat = {f"P{i:02d}": 10.0 for i in range(12)}
    assert fd.concentration(cand("del", flat, kind="count", unit="", direction="neutral"), INDIA) == []


def test_moves_together_and_near_duplicate_excluded():
    a = cand("anc", {f"P{i:02d}": 50.0 + i for i in range(12)}, theme="Maternal")
    b = cand("inst", {f"P{i:02d}": 30.0 + 2 * i + (i % 3) for i in range(12)}, theme="Child")
    found = fd.moves_together([a, b], INDIA)
    assert len(found) == 1 and "Association, not cause." in found[0].sentence
    _check_numbers(found[0])
    same_col = cand("inst", b.places, theme="Child", columns=["anc_hmis"])
    assert fd.moves_together([a, same_col], INDIA) == []
    twin = cand("inst", {f"P{i:02d}": 30.0 + 2 * i for i in range(12)}, theme="Maternal")
    assert fd.near_duplicate(a, twin, 0.97)
    assert fd.moves_together([a, twin], INDIA) == []


def test_behind_on_many():
    cands = [cand(f"r{k}", {f"P{i:02d}": 50.0 + i + k for i in range(10)}) for k in range(3)]
    found = fd.behind_on_many(cands, INDIA)
    assert found and found[0].sentence == "P00 and P01 are in the bottom fifth on 3 or more indicators."
    assert found[0].panel.type == "place_indicator"
    _check_numbers(found[0])


def test_people_affected_needs_base():
    places = {f"P{i}": 80.0 + i for i in range(6)}
    base = {f"P{i}": 1000.0 * (i + 1) for i in range(6)}
    f = fd.people_affected(cand("inst", places, base=base), INDIA)
    assert f and f[0].sentence.startswith("P5 accounts for 900 of the 3,500 deliveries")
    _check_numbers(f[0])
    assert fd.people_affected(cand("inst", places), INDIA) == []


def test_data_warning_only_over_10_percent():
    places = {f"P{i:02d}": 80.0 for i in range(20)}
    places["P00"] = 112.0
    assert fd.data_warning(cand("anc", places), INDIA) == []          # 1 of 20 = 5%
    places["P01"] = 120.0
    places["P02"] = 130.0
    f = fd.data_warning(cand("anc", places), INDIA)
    assert f and f[0].sentence == "3 of 20 states values on Anc are above 100%: not ranked."
    _check_numbers(f[0])


def test_flagged_value_never_named_in_a_finding():
    places = spread(n=12, low=66.0)
    places["P11"] = 112.0             # would be the best by far, and the biggest mover
    prev = {p: v - 1.0 for p, v in places.items()}
    prev["P11"], prev["P03"] = 80.0, places["P03"] + 6.0
    c = cand("anc", places, overall=72.0, prev=prev)
    found = fd.detect([c], INDIA, set())
    assert found
    for f in found:
        if f.type != "data_warning":
            assert "P11" not in f.sentence


def test_every_number_in_sentence_is_listed():
    cands = [cand("anc", spread(low=66.0), overall=70.0, prev={p: 65.0 for p in spread()}),
             cand("del", {f"P{i:02d}": 10.0 + (300 if i < 3 else 0) for i in range(12)}, kind="count",
                  unit="", direction="neutral")]
    found = fd.detect(cands, INDIA, set())
    assert len(found) >= 3
    for f in found:
        _check_numbers(f)


def _many():
    return [cand(f"r{k}", spread(low=66.0 + k * 0.1), overall=70.0, prev={p: 60.0 for p in spread()})
            for k in range(4)]


def test_rank_caps_per_figure_and_type():
    ranked = fd.rank(fd.detect(_many(), INDIA, set()), top=5)
    assert len(ranked) <= 5
    types = [f.type for f in ranked]
    assert all(types.count(t) <= 2 for t in types)
    for fid in {x for f in ranked for x in f.figures}:
        assert sum(fid in f.figures for f in ranked) <= 2


def test_dismissed_left_out():
    all_found = fd.detect(_many(), INDIA, set())
    gone = fd.dismiss_key(all_found[0])
    assert gone not in {fd.dismiss_key(f) for f in fd.detect(_many(), INDIA, {gone})}


def test_deterministic_order():
    a = [f.key for f in fd.rank(fd.detect(_many(), INDIA, set()))]
    b = [f.key for f in fd.rank(fd.detect(list(reversed(_many())), INDIA, set()))]
    assert a == b


def test_act_panels():
    cands = [cand(f"r{k}", {f"P{i:02d}": 50.0 + i + k for i in range(10)},
                  base={f"P{i:02d}": 100.0 for i in range(10)}) for k in range(3)]
    panels = fd.act_panels(cands, INDIA)
    assert [p.key for p in panels] == ["act.behind_on_many", "act.people_affected"]
    for p in panels:
        json.dumps(p.public(), allow_nan=False)


def test_concentration_at_district_scope_names_the_state():
    """At a district, places are the state's districts: the total is the state's, not the district's."""
    places = {f"P{i:02d}": 10.0 for i in range(12)}
    places.update({"P00": 200.0, "P01": 150.0, "P02": 100.0})
    f = fd.concentration(cand("del", places, kind="count", unit="", direction="neutral", level="district"), PATNA)
    assert f and f[0].sentence.endswith(" in Bihar.") and "Patna" not in f[0].sentence
