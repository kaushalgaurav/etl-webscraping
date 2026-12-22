"""Relations appear by themselves once a sector's files hold figures that can explain others: the real
deaths first, then a second file of MADE-UP factors (`made_up_factors`: what is planted is known)."""
import io

import pandas as pd
import pytest

from tests.sectors import made_up_factors as made, oracle
from tests.sectors.conftest import at, upload
from tests.sectors.fake_assistant import IHME_CONTAINS, FakeAssistant

STEPS = {"nurses": "resources", "ambulances": "resources", "births in": "coverage", "rainfall": "background"}
WAYS = {"nurses": "higher", "ambulances": "higher", "births in": "higher", "rainfall": "neither"}


def helper():
    """Says yes to every pair of names, so only the data can turn a relation down."""
    return FakeAssistant(steps=STEPS, directions=WAYS, contains=IHME_CONTAINS)


def patterns(status):
    return {(a["from"].split(" · ")[0], a["to"].split(" · ")[0]) for a in status["summary"]["arrows"] if a["kind"] == "pattern"}


@pytest.fixture
def both(client, sector_id, assistant):
    assistant(helper())
    before = upload(client, sector_id, [("ihme_data.xlsx", oracle.SAMPLE.read_bytes())])
    csv = client.get(f"{at(sector_id)}/export.csv").content
    after = upload(client, sector_id, [(made.FILE.name, made.FILE.read_bytes())])
    keys = {f["name"].split(" · ")[0]: f["key"] for g in client.get(f"{at(sector_id)}/filters").json()["figures"]
            for f in g["items"]}

    def what_if(figure, percent):
        r = client.post(f"{at(sector_id)}/what-if", json={"place": "Bihar", "changes": [{"figure": keys[figure], "percent": percent}]})
        assert r.status_code == 200, r.text
        return {f["short"].split(" · ")[0]: f["years"][0]["change"]["percent"] for f in r.json()["figures"]}, r.json()

    return before, after, what_if, csv


def test_the_saved_file_is_the_one_the_generator_makes():
    pd.testing.assert_frame_equal(pd.read_csv(made.FILE), made.table())


def test_relations_appear_with_the_second_file_and_only_where_there_are_any(both):
    before, after, _what_if, _csv = both
    assert patterns(before) == set()
    found = patterns(after)
    assert {(made.NURSES, made.BIRTHS), (made.BIRTHS, oracle.HEM)} <= found
    assert not any(made.AMBULANCES in pair or made.RAIN in pair for pair in found)
    assert {x for x, _y in found} == {made.NURSES, made.BIRTHS}
    exact = lambda s: {(a["from"], a["to"]) for a in s["summary"]["arrows"] if a["kind"] != "pattern"}  # noqa: E731
    assert exact(before) == exact(after)


def test_the_what_if_moves_deaths_by_what_was_planted(both):
    _before, _after, what_if, _csv = both
    moved, out = what_if(made.BIRTHS, 10)
    assert moved[oracle.HEM] == pytest.approx((1.1 ** made.ON_DEATHS - 1) * 100, abs=1.0)       # −7.3%
    assert moved[oracle.TOTAL] < 0 and moved[oracle.WHOLE] < 0                                    # and on up the totals
    assert any("not proof" in n for n in out["notes"])
    moved, _out = what_if(made.NURSES, 10)
    assert moved[made.BIRTHS] == pytest.approx((1.1 ** made.ON_BIRTHS - 1) * 100, abs=1.0)      # +5.9%
    assert moved[oracle.HEM] == pytest.approx((1.1 ** (made.ON_BIRTHS * made.ON_DEATHS) - 1) * 100, abs=1.0)
    moved, _out = what_if(made.AMBULANCES, 10)
    assert set(moved) == {made.AMBULANCES}


def test_a_second_file_without_the_covid_dip_does_not_move_the_deaths_estimates(both, client, sector_id):
    first, now = (pd.read_csv(io.BytesIO(c)).query("kind == 'estimate'").set_index(["figure", "place", "period"])["value"]
                  for c in (both[3], client.get(f"{at(sector_id)}/export.csv").content))
    assert now.reindex(first.index).to_numpy() == pytest.approx(first.to_numpy(), rel=1e-6)
