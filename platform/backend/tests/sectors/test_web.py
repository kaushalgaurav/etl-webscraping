"""The web of links as a table panel (spec §5.11): no arrow diagram, one row per link."""
from tests.sectors.test_levers import _rates_csv
from tests.sectors.test_whatif import SECTOR, sample  # noqa: F401
from tests.sectors.conftest import at, upload
from tests.sectors.fake_assistant import FakeAssistant


def test_the_web_lists_every_link_in_words(sample):  # noqa: F811
    c, _figs = sample
    out = c.get(f"{at(SECTOR)}/web").json()
    panel = out["panel"]
    assert panel["renderer"] == "table" and panel["type"] == "links" and len(panel["rows"]) == 11
    assert [x["key"] for x in panel["columns"]] == ["step", "from", "to", "kind", "text"]
    row = next(r for r in panel["rows"] if r["kind_key"] == "contains")
    assert row["text"] == ("Maternal disorders is part of Maternal and neonatal disorders: when it changes, the bigger "
                           "figure changes by the same amount. Checked on 448 rows.")
    assert row["step"] == "Impact" and row["kind"] == "Exact"
    assert out["note"] is None


def test_a_rate_is_one_row(client, sector_id, assistant):
    assistant(FakeAssistant(steps={"number": "services", "percent": "coverage"}))
    upload(client, sector_id, [("b.csv", _rates_csv())])
    [row] = client.get(f"{at(sector_id)}/web").json()["panel"]["rows"]
    assert row["from"] == "Number of hospital births, Number of births" and row["to"] == "Hospital births percent"
    assert "÷" in row["text"] and "× 100" in row["text"] and row["step"] == "Coverage"


def test_a_sector_without_links_says_so(client, sector_id, assistant):
    assistant(FakeAssistant(down=True))
    upload(client, sector_id, [("a.csv", b"State,Year,Coverage %\nBihar,2020,50\nKerala,2020,90\n")])
    out = client.get(f"{at(sector_id)}/web").json()
    assert out["panel"]["rows"] == [] and "No links" in out["note"]
