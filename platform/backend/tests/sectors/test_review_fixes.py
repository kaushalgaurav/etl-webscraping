"""Builds, estimates and dashboard sentences that must stay true with nobody checking them
(final review findings)."""
import io
from datetime import date

import numpy as np
import pandas as pd
import pytest

from app.modules.sectors import estimates
from tests.sectors.conftest import at, upload


_next = iter(range(80_000, 81_000))


def build(client, files, sector=None):
    sector = sector or next(_next)
    return sector, upload(client, sector, files)


def csv(df):
    return df.to_csv(index=False).encode()


STATES = ["Bihar", "Kerala", "Goa", "Punjab", "Assam", "Odisha"]


def test_a_table_with_no_year_is_shown_as_a_snapshot(client):
    sector, status = build(client, [("hospitals.csv", b"State,Hospitals\nBihar,10\nKerala,20\nGoa,5\n")])
    assert status["status"] == "ready", status["latest_build"]
    view = client.post(f"{at(sector)}/view", json={"place": "Kerala"}).json()
    assert next(c for c in view["cards"] if c["key"] == "value")["text"] == "20"
    assert view["year"] is None and {p["type"] for p in view["panels"]} >= {"ranking", "map"}


def test_an_unexpected_error_never_shows_its_text_to_users(client, monkeypatch):
    from app.modules.sectors import arrows

    def broken(*a, **k):
        raise RuntimeError("SELECT secret FROM somewhere")

    monkeypatch.setattr("app.modules.sectors.pipeline._insert", broken)
    _sector, status = build(client, [("a.csv", b"State,Year,Beds\nBihar,2020,5\nKerala,2020,6\n")])
    assert status["latest_build"]["status"] == "failed"
    assert "secret" not in status["latest_build"]["error"] and status["latest_build"]["error"]


def _teachers(years, with_total=True):
    rows = []
    for i, s in enumerate(STATES):
        for y in years:
            m, f = 5000 + 100 * i + 50 * (y - 2010), 3000 + 80 * i + 60 * (y - 2010)
            rows += [(s, "Male", y, m), (s, "Female", y, f)] + ([(s, "Total", y, m + f)] if with_total else [])
    return pd.DataFrame(rows, columns=["State", "Sex", "Year", "Number of teachers"])


def test_a_total_with_newer_actuals_keeps_its_own_estimates(client):
    newer = _teachers(range(2024, 2026))
    newer = newer[newer["Sex"] == "Total"]
    sector, status = build(client, [("t.csv", csv(_teachers(range(2010, 2024)))), ("t2025.csv", csv(newer))])
    filters = client.get(f"{at(sector)}/filters").json()
    total = next(f["key"] for g in filters["figures"] for f in g["items"] if f["is_total"])
    view = client.post(f"{at(sector)}/view", json={"figure": total, "place": "Bihar"}).json()
    trend = next(p for p in view["panels"] if p["type"] == "trend")
    xs = [pt["x"] for pt in trend["option"]["series"][0]["data"]]
    assert len(xs) == len(set(xs)) and xs[xs.index("2025") + 1] == "2026"
    card = next(c for c in view["cards"] if c["key"] == "estimate")
    assert "from" in card["text"] and "in 2025" in card["text"]


def test_a_flat_estimate_is_not_called_down(client):
    rows = [(s, y, 45.1 + i) for i, s in enumerate(STATES) for y in range(2012, 2025)]
    sector, _ = build(client, [("x.csv", csv(pd.DataFrame(rows, columns=["State", "Year", "Coverage %"])))])
    view = client.post(f"{at(sector)}/view", json={"place": "Bihar"}).json()
    texts = [c["text"] for c in view["cards"]] + [i["text"] for i in view["insights"]]
    assert not any("down" in t or "up " in t for t in texts if "2028" in t), texts
    assert any("unchanged" in t or "level" in t for t in texts if "2028" in t)


def test_movers_among_shares_are_in_points_and_tiny_bases_never_win(client):
    rows = []
    for i, s in enumerate(STATES):
        rows += [(s, 2022, 40.0 + 5 * i), (s, 2023, 41.0 + 5 * i)]
    rows += [("Goa", 2022, 2.0), ("Goa", 2023, 3.0)]
    df = pd.DataFrame(rows, columns=["State", "Year", "Coverage %"]).drop_duplicates(["State", "Year"], keep="last")
    sector, _ = build(client, [("x.csv", csv(df))])
    view = client.post(f"{at(sector)}/view", json={"place": "Bihar"}).json()
    mover = [i["text"] for i in view["insights"] if i["key"] == "mover"]
    assert mover and "point" in mover[0] and "%" not in mover[0].split(":")[1].split("(")[0]

    counts = []
    for i, s in enumerate(STATES):
        counts += [(s, 2022, 1000 + 100 * i), (s, 2023, 1100 + 100 * i)]
    counts = [r for r in counts if r[0] != "Goa"] + [("Goa", 2022, 2), ("Goa", 2023, 4)]
    sector, _ = build(client, [("y.csv", csv(pd.DataFrame(counts, columns=["State", "Year", "Number of beds"])))])
    view = client.post(f"{at(sector)}/view", json={"place": "Bihar"}).json()
    mover = [i["text"] for i in view["insights"] if i["key"] == "mover"]
    assert mover and "Goa" not in mover[0]


def test_the_default_view_always_answers(client):
    beds = pd.DataFrame([("India", 2020, 100), ("Bihar", 2020, 5), ("Kerala", 2020, 7)],
                        columns=["State", "Year", "Number of beds"])
    sector, _ = build(client, [("beds.csv", csv(beds)), ("teachers.csv", csv(_teachers(range(2018, 2021))))])
    assert client.post(f"{at(sector)}/view", json={}).status_code == 200


def test_deleting_the_file_behind_the_dashboard_never_leaves_its_numbers_up(client):
    sector, _ = build(client, [("beds.csv", b"State,Year,Beds\nBihar,2020,5\nKerala,2020,6\n"),
                               ("notes.csv", b"\x00\x01 not a table")])
    file_id = next(f["file_id"] for f in client.get(at(sector)).json()["files"] if f["name"] == "beds.csv")
    client.delete(f"{at(sector)}/files/{file_id}")
    status = client.get(at(sector)).json()
    assert status["has_dashboard"] is False and status["status"] == "failed"


def test_export_cells_cannot_run_as_formulas(client):
    df = pd.DataFrame({"District": ['=HYPERLINK("http://x.example","click")', "Patna"], "Year": [2020, 2020],
                       "+cmd|' /C calc'!A0": [1, 2]})
    sector, _ = build(client, [("evil.csv", csv(df))])
    import csv as csvlib

    text = client.get(f"{at(sector)}/export.csv").content.decode("utf-8-sig")
    rows = list(csvlib.reader(io.StringIO(text)))[1:]
    assert rows
    for row in rows:
        for cell in row:
            assert not cell.startswith(("=", "+", "@")), row


def test_a_long_place_name_is_kept_whole():
    from app.models.sectors import SecValue

    assert SecValue.__table__.c.place.type.length is None and SecValue.__table__.c.source.type.length is None
    assert SecValue.__table__.c.period.nullable is True


def test_summed_share_ranges_never_pass_100():
    figs = {k: {"key": k, "name": k, "measure": "m", "column": "m", "table": "t", "unit": "percent",
                "categories": {"c": k}, "period_kind": "calendar", "snapshot": False} for k in ("a", "b", "t")}
    rng = np.random.default_rng(5)
    rows = []
    for p in range(12):
        for y in range(2010, 2024):
            a = float(rng.uniform(40, 60))
            rows += [("a", f"P{p}", str(y), y, a, False), ("b", f"P{p}", str(y), y, 100 - a, False),
                     ("t", f"P{p}", str(y), y, 100.0, False)]
    vals = pd.DataFrame(rows, columns=["figure_key", "place", "period", "start_year", "value", "unusual"])
    out = estimates.run(figs, vals, {"t": ["a", "b"]}, today=date(2026, 12, 22)).rows
    assert (out.loc[out["figure_key"] == "t", "high"] <= 100 + 1e-9).all()


def test_parts_panel_does_not_claim_they_add_up_when_a_part_is_missing(client):
    df = _teachers(range(2018, 2021))
    df = df[~((df["State"] == "Bihar") & (df["Sex"] == "Female") & (df["Year"] == 2020))]
    sector, _ = build(client, [("t.csv", csv(df))])
    filters = client.get(f"{at(sector)}/filters").json()
    total = next(f["key"] for g in filters["figures"] for f in g["items"] if f["is_total"])
    view = client.post(f"{at(sector)}/view", json={"figure": total, "place": "Bihar", "year": "2020"}).json()
    parts = [p for p in view["panels"] if p["type"] == "parts"]
    assert not parts or "add up exactly" not in parts[0]["why"]
