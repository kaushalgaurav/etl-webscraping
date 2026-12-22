"""A sector holds any number of data, each on its own: nothing done to one can show in another."""
import pytest

from app.models import Job
from app.models.sectors import SecFile, SecValue
from tests.sectors import made_up_factors, oracle
from tests.sectors.conftest import at, saved, upload

BEDS = b"State,Year,Number of beds\n" + b"".join(
    f"{s},{y},{100 * i * (y - 2000)}\n".encode() for i, s in enumerate(("Bihar", "Kerala", "Goa"), 1) for y in range(2012, 2025))


def everything(client, address):
    """All that a person can see of one data."""
    status = client.get(address).json()
    views = [client.post(f"{address}/view", json={"figure": f["key"]}).json()
             for g in client.get(f"{address}/filters").json()["figures"] for f in g["items"]]
    return status, views, client.get(f"{address}/web").json(), client.get(f"{address}/export.csv").content


def headings(client, sector):
    return [d["name"] for d in client.get(f"/sectors/{sector}").json()["data"]]


def test_uploads_become_headings_and_never_touch_each_other(client, sector_id):
    upload(client, sector_id, [("ihme_data.xlsx", oracle.SAMPLE.read_bytes())])
    deaths = at(sector_id)
    before = everything(client, deaths)
    upload(client, sector_id, [("made_up.csv", made_up_factors.FILE.read_bytes())], new=True, name="Health staff")
    staff = at(sector_id)
    upload(client, sector_id, [("beds.csv", BEDS)], new=True)
    beds = at(sector_id)
    assert headings(client, sector_id) == ["beds", "Health staff", "ihme data"]              # newest first
    assert everything(client, deaths) == before
    assert client.get(staff).json()["summary"]["figures"]["count"] == 4
    names = lambda a: {f["name"] for g in client.get(f"{a}/filters").json()["figures"] for f in g["items"]}  # noqa: E731
    assert names(beds) == {"Number of beds"} and not names(beds) & names(staff) and not names(deaths) & names(staff)
    others = everything(client, staff)
    assert client.delete(beds).status_code == 204
    assert headings(client, sector_id) == ["Health staff", "ihme data"]
    assert everything(client, deaths) == before and everything(client, staff) == others


def test_the_same_file_name_in_two_data_is_two_files(client, sector_id):
    upload(client, sector_id, [("beds.csv", BEDS)])
    first = at(sector_id)
    old = everything(client, first)
    upload(client, sector_id, [("beds.csv", BEDS.replace(b"Goa", b"Assam"))], new=True)
    assert everything(client, first) == old and at(sector_id) != first
    assert {p["name"] for g in client.get(f"{at(sector_id)}/filters").json()["places"] for p in g["items"]} >= {"Assam"}


def test_there_is_no_limit_on_how_many(client, sector_id):
    for i in range(30):
        upload(client, sector_id, [(f"beds_{i}.csv", BEDS)], new=True)
    listed = client.get(f"/sectors/{sector_id}").json()["data"]
    assert len(listed) == 30 and all(d["status"] == "ready" and d["about"]["figures"] == 1 for d in listed)


def test_a_data_can_be_renamed_and_is_named_after_its_files(client, sector_id):
    status = upload(client, sector_id, [("school_beds.csv", BEDS), ("more.csv", BEDS.replace(b"beds", b"desks"))])
    assert status["name"] == "school beds and 1 more"
    before = everything(client, at(sector_id))[1:]
    assert client.patch(at(sector_id), json={"name": "Schools"}).json()["name"] == "Schools"
    assert headings(client, sector_id) == ["Schools"] and everything(client, at(sector_id))[1:] == before
    assert client.patch(at(sector_id), json={"name": "  "}).status_code == 422


def test_deleting_removes_its_numbers_and_answers_404_after(client, sector_id, db):
    upload(client, sector_id, [("beds.csv", BEDS)])
    address, build = at(sector_id), saved(db, sector_id).current_job_id
    assert db.query(SecValue).filter_by(job_id=build).count() > 0
    assert client.delete(address).status_code == 204
    assert db.query(SecValue).filter_by(job_id=build).count() == 0
    assert [f.status for f in db.query(SecFile).filter_by(sector_id=sector_id)] == ["deleted"]
    for r in (client.get(address), client.post(f"{address}/view", json={}), client.delete(address), client.post(f"{address}/rebuild")):
        assert r.status_code == 404
    r = client.post(f"/sectors/{sector_id}/uploads", json={"files": [{"name": "a.csv", "size": 3}], "data_id": address.rsplit("/", 1)[1]})
    assert r.status_code == 404


def test_a_data_deleted_while_it_is_being_built_does_not_come_back(client, sector_id, db, monkeypatch):
    from app.modules.sectors import estimates

    upload(client, sector_id, [("beds.csv", BEDS)])
    address, real = at(sector_id), estimates.run

    def deleted_meanwhile(*a, **k):
        assert client.delete(address).status_code == 204
        return real(*a, **k)

    monkeypatch.setattr(estimates, "run", deleted_meanwhile)
    client.post(f"{address}/rebuild")
    row = saved(db, sector_id)
    assert row.current_job_id is None and row.model is None and client.get(address).status_code == 404
    assert db.query(SecValue).filter_by(job_id=row.last_job_id).count() == 0
    assert db.get(Job, row.last_job_id).status == "failed"


def test_another_sectors_data_cannot_be_reached_through_this_one(client, sector_id):
    upload(client, sector_id, [("beds.csv", BEDS)])
    client.put(f"/sectors/{sector_id + 5000}", json={"name": "other"})
    key = at(sector_id).rsplit("/", 1)[1]
    assert client.get(f"/sectors/{sector_id + 5000}/data/{key}").status_code == 404
    assert client.get(f"/sectors/{sector_id}/data/not-an-id").status_code == 404


@pytest.mark.parametrize("apart", [True, False])
def test_unusual_years_are_judged_per_set_of_files_that_share_figures(client, sector_id, apart):
    """One file per state with the same dip is judged together; a file with other figures apart."""
    def rows(states, heading, dip):
        return f"State,Year,{heading}\n" + "".join(
            f"{s},{y},{round(1000 * i * 1.03 ** (y - 2010) * (0.6 if dip and y == 2020 else 1) * (1 + 0.002 * ((i * 3 + y) % 4)), 3)}\n"
            for i, s in enumerate(states, 1) for y in range(2010, 2025))

    files = [("a.csv", rows(("Bihar", "Kerala"), "Number of births", True).encode())]
    if apart:
        files.append(("b.csv", rows(("Bihar", "Kerala", "Goa", "Assam", "Punjab"), "Number of roads", False).encode()))
    else:
        files.append(("b.csv", rows(("Goa", "Assam"), "Number of births", True).encode()))
    status = upload(client, sector_id, files)
    assert status["summary"]["unusual"]["years"] == ["2020"]
    model = {f["name"]: f["key"] for g in client.get(f"{at(sector_id)}/filters").json()["figures"] for f in g["items"]}
    shade = {}
    for name, key in model.items():
        v = client.post(f"{at(sector_id)}/view", json={"figure": key, "place": "Bihar"}).json()
        trend = next(p for p in v["panels"] if p["type"] == "trend")
        shade[name] = len(trend["option"]["annotations"]["xaxis"])
        assert any("looked unusual" in n for n in v["notes"]) == bool(shade[name])
    assert shade == ({"Number of births": 1, "Number of roads": 0} if apart else {"Number of births": 1})
