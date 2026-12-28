"""The whole flow on the sample, every number checked against `oracle` (worked out a second time from
the workbook): upload → stored values → estimates → cards, charts and sentences → what-if → levers."""
import csv
import io
import math
from datetime import date

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from app.modules.dashboard.charts.palette import SEQUENTIAL
from tests.sectors import oracle
from tests.sectors.conftest import at, upload
from tests.sectors.fake_assistant import IHME_CONTAINS, FakeAssistant
from tests.sectors.oracle import AHEAD, HEM, NOT_STATES, TOTAL, UNUSUAL, WHOLE, moved, pct, three_figures

SECTOR = 7301
BOOK = oracle.workbook()
CAUSES = sorted({c for c, _p in BOOK})
PLACES = sorted({p for _c, p in BOOK})
STATES = [p for p in PLACES if p not in NOT_STATES]
PARTS = [c for c in CAUSES if c not in (TOTAL, WHOLE)]
NORMAL = {k: {y: v[0] for y, v in ys.items() if y not in UNUSUAL} for k, ys in BOOK.items()}


def third_guess(known, years):
    """The stand-in for chronos: a plain 2% fall a year from the last known value."""
    last = max(known)
    return [known[last] * 0.98 ** (y - last) for y in years]


def third_backend(frame, _timeout):
    rows = []
    for item, g in frame.groupby("item_id"):
        known = {int(str(t)[:4]): v for t, v in zip(g["timestamp"], g["target"])}
        last, h = max(known), int(g["horizon"].iloc[0])
        rows += [(item, k, v, v, v) for k, v in enumerate(third_guess(known, range(last + 1, last + h + 1)), 1)]
    return pd.DataFrame(rows, columns=["item_id", "step", "lo", "mid", "hi"]), False


class Flow:
    def __init__(self, client, status):
        self.client, self.status = client, status
        self.filters = client.get(f"{at(SECTOR)}/filters").json()
        self.key = {f["categories"]["Cause"]: f["key"] for g in self.filters["figures"] for f in g["items"]}
        self.name = {k: c for c, k in self.key.items()}

    def post(self, call, **body):
        r = self.client.post(f"{at(SECTOR)}/{call}", json=body)
        assert r.status_code == 200, r.text
        return r.json()

    def view(self, cause, place, year=None):
        return self.post("view", figure=self.key[cause], place=place, year=year)


@pytest.fixture(scope="module")
def flow():
    from app.llm import client as llm
    from app.main import app
    from app.modules.forecast import runner
    from app.modules.jobs import service as jobs
    from app.modules.sectors import pipeline

    patch = pytest.MonkeyPatch()
    patch.setattr(jobs._forecast_executor, "submit", lambda fn, *args: fn(*args))
    patch.setattr(pipeline, "today", lambda: date(2026, 12, 22))
    llm.set_client(FakeAssistant(contains=IHME_CONTAINS))
    runner.set_backend(third_backend)
    client = TestClient(app)
    try:
        status = upload(client, SECTOR, [("ihme_data.xlsx", oracle.SAMPLE.read_bytes())])
    finally:
        runner.set_backend(None)
        llm.set_client(None)
        patch.undo()
    assert status["status"] == "ready" and status["current_build"]["status"] == "succeeded", status
    return Flow(client, status)


@pytest.fixture(scope="module")
def saved(flow):
    """The CSV export: {(kind, cause, place, year): row}."""
    text = flow.client.get(f"{at(SECTOR)}/export.csv").content.decode("utf-8-sig")
    rows = list(csv.DictReader(io.StringIO(text)))
    out = {(r["kind"], r["figure"].split(" · ")[0], r["place"], int(r["period"])): r for r in rows}
    assert len(out) == len(rows)
    return out


@pytest.fixture(scope="module")
def expected():
    """Every estimate by the oracle; the total is the sum of its parts."""
    out = {c: oracle.contest({p: NORMAL[c, p] for p in PLACES}, third_guess) for c in CAUSES}
    out[TOTAL]["estimates"] = {p: {y: tuple(math.fsum(out[c]["estimates"][p][y][i] for c in PARTS) for i in range(3))
                                   for y in AHEAD} for p in PLACES}
    return out


@pytest.fixture(scope="module")
def outlines(flow):
    r = flow.client.get("/dashboards/maps/in-states.geojson")
    return {f["properties"]["name"] for f in r.json()["features"]}


# --- what was read -----------------------------------------------------------------------------------

def test_every_cell_of_the_workbook_is_stored_and_nothing_else(saved):
    actual = {k[1:]: r for k, r in saved.items() if k[0] == "actual"}
    truth = {(c, p, y): v for (c, p), ys in BOOK.items() for y, v in ys.items()}
    assert actual.keys() == truth.keys() and len(truth) == 5376
    for k, (value, low, high) in truth.items():
        r = actual[k]
        assert (float(r["value"]), float(r["low"]), float(r["high"])) == pytest.approx((value, low, high), rel=1e-12), k
        assert (r["unusual"] == "yes") == (k[2] in UNUSUAL)


def test_the_links_are_true_in_the_workbook(flow):
    for p in PLACES:
        for y in range(2010, 2024):
            assert math.fsum(BOOK[c, p][y][0] for c in PARTS) == pytest.approx(BOOK[TOTAL, p][y][0], rel=0.005)
            assert BOOK[TOTAL, p][y][0] <= BOOK[WHOLE, p][y][0]
    found = {(a["from"].split(" · ")[0], a["to"].split(" · ")[0], a["kind"]) for a in flow.status["summary"]["arrows"]}
    assert found == {(c, TOTAL, "sum") for c in PARTS} | {(TOTAL, WHOLE, "contains")}


# --- estimates ---------------------------------------------------------------------------------------

def test_every_contest_has_the_right_winner_and_misses(flow, expected):
    for e in flow.status["summary"]["estimates"]:
        cause = e["figure"].split(" · ")[0]
        assert e["winner"] == expected[cause]["winner"], cause
        assert e["typical_miss"] == pytest.approx(expected[cause]["typical"][e["winner"]], rel=1e-9), cause
        assert e["method"] == ("sum of parts" if cause == TOTAL else e["winner"])


def test_every_estimate_and_its_range(saved, expected):
    got = {k[1:]: r for k, r in saved.items() if k[0] == "estimate"}
    assert got.keys() == {(c, p, y) for c in CAUSES for p in PLACES for y in AHEAD}
    for (c, p, y), r in got.items():
        assert (float(r["value"]), float(r["low"]), float(r["high"])) == pytest.approx(
            expected[c]["estimates"][p][y], rel=1e-9), (c, p, y)
        assert 0 <= float(r["low"]) <= float(r["value"]) <= float(r["high"]) <= 1


# --- what the screen shows: every figure at every place ------------------------------------------------

def check_view(v, cause, place, year, expected, outlines):
    values = {y: x[0] for y, x in BOOK[cause, place].items()}
    now, low, high = BOOK[cause, place][year]
    cards = {c["key"]: c for c in v["cards"]}
    assert cards["value"]["text"] == pct(now) and cards["value"]["value"] == pytest.approx(now * 100)
    assert cards["value"]["range"]["text"] == f"{pct(low)} – {pct(high)}"
    assert ("previous" in cards) == (year > 2010) and ("first" in cards) == (year > 2011)
    if year > 2010:
        assert cards["previous"]["text"] == moved(values[year - 1], now)
        assert cards["previous"]["label"] == f"Since {year - 1}"
    if year > 2011:
        assert cards["first"]["text"] == moved(values[2010], now)
    peers = [p for p in PLACES if p in STATES] if place not in NOT_STATES or place == "India" else \
        [p for p in NOT_STATES if p != "India"]
    at_year = {p: BOOK[cause, p][year][0] for p in PLACES}
    if place in peers:
        rank = 1 + sum(at_year[p] > now for p in peers)
        assert cards["rank"]["value"] == rank and f"of {len(peers)} " in cards["rank"]["text"]
    else:
        assert "rank" not in cards
    mid, lo, hi = expected[cause]["estimates"][place][2028]
    way = "unchanged" if pct(mid) == pct(values[2023]) else "up" if mid > values[2023] else "down"
    assert cards["estimate"]["text"] == (f"{pct(mid)} in 2028, {way} from {pct(values[2023])} in 2023; likely between "
                                         f"{pct(lo)} and {pct(hi)} (about 8 in 10)")
    panels = {p["type"]: p for p in v["panels"]}
    check_trend(panels["trend"], cause, place, expected)
    check_ranking(panels["ranking"], cause, place, peers, at_year)
    assert ("map" in panels) == (place not in NOT_STATES or place == "India")
    if "map" in panels:
        check_map(panels["map"]["map"], at_year, outlines)
    assert ("parts" in panels) == ("parts_heatmap" in panels) == (cause == TOTAL)
    if cause == TOTAL:
        check_parts(panels["parts"], place, year, now)
        check_heat(panels["parts_heatmap"], peers, year)


def check_trend(panel, cause, place, expected):
    series = {s["name"]: {int(p["x"]): p for p in s["data"]} for s in panel["option"]["series"]}
    assert list(series) == ["Actual", "Low (in the file)", "High (in the file)", "Estimate", "Likely low", "Likely high"]
    book, est = BOOK[cause, place], expected[cause]["estimates"][place]
    for name, at, ahead in (("Actual", 0, None), ("Low (in the file)", 1, None), ("High (in the file)", 2, None),
                            ("Estimate", None, 0), ("Likely low", None, 1), ("Likely high", None, 2)):
        want = {y: book[y][at] for y in book} if ahead is None else \
            {2023: book[2023][0], **{y: est[y][ahead] for y in AHEAD}}         # joined to the last real year
        assert list(series[name]) == [*range(2010, 2029)]
        for y, p in series[name].items():
            if y not in want:
                assert p["y"] is None, (name, y)
            else:
                assert p["y"] == pytest.approx(want[y] * 100, abs=6e-7), (name, y)
                assert p["tip"] == f"{name} ({y}): {pct(want[y])}"
    [shade] = panel["option"]["annotations"]["xaxis"]
    assert (shade["x"], shade["x2"]) == ("2020", "2021")


def check_ranking(panel, cause, place, peers, at_year):
    bars = panel["option"]["series"][0]["data"]
    assert {b["x"] for b in bars} == set(peers)
    assert [b["y"] for b in bars] == sorted(b["y"] for b in bars)              # best (lowest) first
    assert all(b["text"] == pct(at_year[b["x"]]) and b["y"] == pytest.approx(at_year[b["x"]] * 100, abs=6e-7) for b in bars)
    if place in peers:
        rest = {b["fillColor"] for b in bars if b["x"] != place}
        assert len(rest) == 1 and next(b["fillColor"] for b in bars if b["x"] == place) not in rest
    [india] = panel["option"]["annotations"]["xaxis"]
    assert india["label"]["text"] == f"India {pct(at_year['India'])}" and india["x"] == pytest.approx(at_year["India"] * 100, abs=6e-7)


def check_map(m, at_year, outlines):
    assert {a["filter"]["place"] for a in m["areas"]} == set(STATES) and m["off_map"] == sorted(NOT_STATES - {"India"})
    for a in m["areas"]:
        assert a["name"] in outlines, f"{a['name']} has no outline to shade"
        assert a["value"] == pytest.approx(at_year[a["filter"]["place"]] * 100, abs=6e-7)
    shades = [SEQUENTIAL.index(a["color"]) for a in sorted(m["areas"], key=lambda a: a["value"])]
    assert shades == sorted(shades) and shades[0] == 0 and shades[-1] == len(SEQUENTIAL) - 1     # darker = higher
    # The colour an area has must be one whose legend line holds its value.
    for a in m["areas"]:
        lo, hi = (float(x.strip("% ")) for x in next(s["label"] for s in m["legend"] if s["color"] == a["color"]).split(" – "))
        assert lo * 0.99 <= a["value"] <= hi * 1.01, (a, m["legend"])


def check_parts(panel, place, year, total):
    bars = panel["option"]["series"][0]["data"]
    assert {b["x"] for b in bars} == set(PARTS) and [b["y"] for b in bars] == sorted((b["y"] for b in bars), reverse=True)
    for b in bars:
        v = BOOK[b["x"], place][year][0]
        assert b["text"] == f"{v / total * 100:.0f}% · {pct(v)}" and b["y"] == pytest.approx(v * 100, abs=6e-7)
    assert sum(b["y"] for b in bars) == pytest.approx(total * 100, rel=0.005)


def check_heat(panel, peers, year):
    rows = panel["option"]["series"]
    order = [r["name"] for r in rows][::-1]
    assert order == sorted(peers, key=lambda p: -BOOK[TOTAL, p][year][0])
    for c in PARTS:
        col = {p: BOOK[c, p][year][0] for p in peers}
        lo, hi = min(col.values()), max(col.values())
        for r in rows:
            cell = next(x for x in r["data"] if x["x"] == c)
            assert cell["text"] == pct(col[r["name"]])
            assert cell["y"] == pytest.approx((col[r["name"]] - lo) / (hi - lo) * 100, abs=0.051)


@pytest.mark.parametrize("cause", CAUSES)
def test_every_card_and_chart_in_every_place(flow, expected, outlines, cause):
    for place in PLACES:
        check_view(flow.view(cause, place), cause, place, 2023, expected, outlines)


@pytest.mark.parametrize("place", ["India", "Bihar", "Kerala", "Other Union Territories"])
def test_every_card_and_chart_in_every_year(flow, expected, outlines, place):
    for cause in (TOTAL, HEM):
        for year in range(2010, 2024):
            check_view(flow.view(cause, place, str(year)), cause, place, year, expected, outlines)


# --- the sentences ---------------------------------------------------------------------------------------

def test_every_sentence_says_true_numbers(flow, expected):
    seen = set()
    for cause in CAUSES:
        for place in PLACES:
            peers = STATES if place in STATES or place == "India" else sorted(NOT_STATES - {"India"})
            word = "states" if peers is STATES else "places"
            now = {p: BOOK[cause, p][2023][0] for p in PLACES}
            then = {p: BOOK[cause, p][2022][0] for p in PLACES}
            for i in flow.view(cause, place)["insights"]:
                t = i["text"]
                seen.add(i["key"])
                if i["key"] == "change":
                    assert t == f"In {place}, {cause} was {pct(now[place])} in 2023, {moved(then[place], now[place])} in 2022."
                elif i["key"] == "rank":
                    lowest = min(peers, key=now.get)
                    assert f"the lowest is {lowest}'s {pct(now[lowest])}, and {place}'s is " \
                           f"{three_figures(now[place] / now[lowest])}× that." in t
                elif i["key"] == "biggest_part":
                    big = max(PARTS, key=lambda c: BOOK[c, place][2023][0])
                    assert t == f"{big} is {BOOK[big, place][2023][0] / now[place] * 100:.0f}% of {TOTAL} in {place} (2023)."
                elif i["key"] == "mover":
                    fast = max(peers, key=lambda p: abs(now[p] - then[p]))
                    d = now[fast] - then[fast]
                    assert t == (f"Biggest move among {word} since 2022: {fast}, {'up' if d > 0 else 'down'} "
                                 f"{three_figures(abs(d) * 100)} points ({pct(then[fast])} → {pct(now[fast])}).")
                elif i["key"] == "against_parts":
                    change = {c: BOOK[c, place][2023][0] / BOOK[c, place][2019][0] - 1 for c in PARTS}
                    odd = next(c for c in PARTS if f"In {place}, {c} " in t)
                    up = change[odd] > 0
                    assert f"{'rose' if up else 'fell'} {abs(change[odd]) * 100:.0f}% since 2019" in t
                    assert sum((x < 0) == up for x in change.values()) >= 2 / 3 * len(PARTS)
                elif i["key"] == "estimate":
                    mid, lo, hi = expected[cause]["estimates"][place][2028]
                    assert pct(mid) in t and f"(likely between {pct(lo)} and {pct(hi)}), from {pct(now[place])} in 2023." in t
                else:
                    assert i["key"] == "unusual" and t.startswith("2020–2021 looked unusual")
    assert seen >= {"change", "rank", "biggest_part", "mover", "against_parts", "estimate"}


# --- the what-if ---------------------------------------------------------------------------------------------

@pytest.mark.parametrize("place", ["India", "Bihar", "Sikkim"])
@pytest.mark.parametrize("percent", [-60, -10, 25])
def test_a_changed_part_moves_its_totals_by_exactly_as_much(flow, expected, place, percent):
    def base(c, y):
        return (BOOK[c, place][2023][0],) * 1 if y == 2023 else expected[c]["estimates"][place][y][:1]

    for part in PARTS:
        out = flow.post("what-if", place=place, changes=[{"figure": flow.key[part], "percent": percent}])
        assert out["years"] == ["2023", *map(str, AHEAD)]
        moves = {flow.name[f["key"]]: f for f in out["figures"]}
        tiny = BOOK[part, place][2023][0] == 0
        assert tiny or set(moves) == {part, TOTAL, WHOLE}
        for c, f in moves.items():
            for row in f["years"]:
                y = int(row["period"])
                shift = base(part, y)[0] * percent / 100
                assert row["before"]["value"] == pytest.approx(base(c, y)[0] * 100, rel=1e-9)
                assert row["after"]["value"] == pytest.approx((base(c, y)[0] + shift) * 100, rel=1e-9)
        for panel in out["panels"]:                            # the before/after charts show the same numbers
            c = flow.name[panel["figures"][0]]
            line = {s["name"]: {p["x"]: p["y"] for p in s["data"]} for s in panel["option"]["series"]}
            for row in moves[c]["years"]:
                assert line["Before"][row["period"]] == pytest.approx(row["before"]["value"], abs=6e-7)
                assert line["After"][row["period"]] == pytest.approx(row["after"]["value"], abs=6e-7)
            assert all(line["Actual"][str(y)] == pytest.approx(BOOK[c, place][y][0] * 100, abs=6e-7) for y in range(2010, 2024))


def test_after_any_change_the_parts_still_add_up(flow):
    for changes in ([(TOTAL, -35)], [(TOTAL, -20), (HEM, 10)], [(HEM, -50), ("Ectopic pregnancy", 100)]):
        out = flow.post("what-if", place="Assam", changes=[{"figure": flow.key[c], "percent": p} for c, p in changes])
        after = {flow.name[f["key"]]: {r["period"]: r["after"]["value"] for r in f["years"]} for f in out["figures"]}
        moved_by = after[TOTAL]["2023"] / 100 - BOOK[TOTAL, "Assam"][2023][0]
        parts = math.fsum(after[c]["2023"] / 100 if c in after else BOOK[c, "Assam"][2023][0] for c in PARTS)
        assert parts * 100 == pytest.approx(after[TOTAL]["2023"], rel=1e-6)
        assert after[WHOLE]["2023"] / 100 == pytest.approx(BOOK[WHOLE, "Assam"][2023][0] + moved_by, rel=1e-9)


def test_no_change_moves_nothing(flow):
    out = flow.post("what-if", place="Bihar", changes=[{"figure": flow.key[HEM], "percent": 0}])
    assert [flow.name[f["key"]] for f in out["figures"]] == [HEM]


# --- what to improve -------------------------------------------------------------------------------------------

def test_every_lever_in_every_state(flow, expected):
    paces = {c: {p: oracle.yearly_pace(NORMAL[c, p]) for p in STATES} for c in PARTS}
    quarter = {c: oracle.quantile(list(paces[c].values()), 0.25) for c in PARTS}
    helped = 0
    for place in STATES:
        out = flow.post("levers", place=place, figure=flow.key[TOTAL])
        assert {x["short"] for x in out["levers"]} == set(PARTS)
        total = expected[TOTAL]["estimates"][place][2028][0]
        assert out["estimate"]["value"] == pytest.approx(total * 100, rel=1e-9)
        gains = []
        for x in out["levers"]:
            c = x["short"]
            assert x["pace"]["place"] == pytest.approx(paces[c][place] * 100, abs=0.006)
            assert x["pace"]["best_quarter"] == pytest.approx(quarter[c] * 100, abs=0.006)
            assert x["pace"]["fastest"]["place"] == min(paces[c], key=paces[c].get)
            gain = BOOK[c, place][2023][0] * (1 + quarter[c]) ** 5 - expected[c]["estimates"][place][2028][0]
            if gain < 0:
                assert x["status"] == "helps" and x["gain"]["difference"] == pytest.approx(gain * 100, rel=1e-6)
                assert x["gain"]["value"] == pytest.approx((total + gain) * 100, rel=1e-9)
                assert f"{three_figures(-gain * 100)} points lower in 2028 than estimated" in x["text"]
                gains.append(-gain)
                helped += 1
            else:
                assert x["status"] in ("already_ahead", "estimate_ahead") and x["gain"] is None
        assert gains == sorted(gains, reverse=True)
    assert helped > 100


@pytest.mark.parametrize("place", ["Bihar", "Assam", "Kerala"])
def test_a_goals_pace_fed_into_the_what_if_reaches_the_goal(flow, expected, place):
    goal = expected[TOTAL]["estimates"][place][2028][0] * 100 * 0.95
    out = flow.post("levers", place=place, figure=flow.key[TOTAL], goal={"value": goal, "year": "2028"})
    tried = 0
    for x in out["levers"]:
        if x["goal"] and x["goal"]["pace"] is not None:
            value = BOOK[x["short"], place][2023][0] * 100 * (1 + x["goal"]["pace"] / 100) ** 5
            back = flow.post("what-if", place=place, changes=[{"figure": x["figure"], "value": value, "from_year": "2028"}])
            got = next(f for f in back["figures"] if f["short"] == TOTAL)["years"][0]["after"]["value"]
            assert got == pytest.approx(goal, rel=1e-3), x["short"]
            tried += 1
    assert tried
