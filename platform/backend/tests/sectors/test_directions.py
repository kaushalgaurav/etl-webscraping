from tests.sectors.conftest import at, upload
from tests.sectors.fake_assistant import FakeAssistant

CSV = b"State,Year,Anaemia %\nBihar,2020,50\nKerala,2020,30\nGoa,2020,40\n"


def _ranking(client, sector):
    view = client.post(f"{at(sector)}/view", json={}).json()
    panel = next(p for p in view["panels"] if p["type"] == "ranking")
    return panel, [d["x"] for d in panel["option"]["series"][0]["data"]]


def test_the_ranking_is_best_first_when_the_direction_is_known(client, sector_id, assistant):
    assistant(FakeAssistant(directions={"anaemia": "lower"}))
    upload(client, sector_id, [("a.csv", CSV)])
    panel, names = _ranking(client, sector_id)
    assert names == ["Kerala", "Goa", "Bihar"] and "best first (lower is better)" in panel["why"]


def test_the_ranking_is_highest_first_when_it_is_not(client, sector_id, assistant):
    assistant(FakeAssistant(down=True))
    upload(client, sector_id, [("a.csv", CSV)])
    panel, names = _ranking(client, sector_id)
    assert names == ["Bihar", "Goa", "Kerala"] and "highest first" in panel["why"]
