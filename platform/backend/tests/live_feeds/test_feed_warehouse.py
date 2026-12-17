"""Clean and master for live feed tables (Task 8)."""
import itertools
from datetime import datetime, timezone

from app.models import WebClean, WebMaster, WebRaw, WebTable
from app.modules.web_warehouse import service

_surveys = itertools.count(2900)
T1 = datetime(2026, 11, 20, 3, tzinfo=timezone.utc)
T2 = datetime(2026, 11, 25, 3, tzinfo=timezone.utc)
T_OLD = datetime(2026, 2, 1, 3, tzinfo=timezone.utc)   # previous financial year


def feed_table(db, survey):
    t = WebTable(survey_id=survey, name="ABHA", page_url="https://dashboard.abdm.gov.in/abdm/",
                 source_locator={"source": "feed", "feed_url": "https://x", "path": "$.list"},
                 kind="feed", level="state", place_column="text", template={"url": "https://x"},
                 indicator_meta={"value": {"name": "ABHA accounts", "kind": "count"}})
    db.add(t); db.commit()
    return t


def raw(db, t, n, place, state, level, value, as_of):
    year = "2026-2027" if as_of.month >= 4 else "2025-2026"
    db.add(WebRaw(survey_id=t.survey_id, web_table_id=t.id, row_number=n, place_text=place,
                  state_text=state, year_text=year, column_name="ABHA accounts",
                  value_text=str(value), level=level, as_of=as_of))


def test_feed_clean_state_and_district_levels(db):
    t = feed_table(db, next(_surveys))
    raw(db, t, 1, "Bihar", "Bihar", "state", 100, T1)
    raw(db, t, 2, "Gaya", "Bihar", "district", 10, T1)
    raw(db, t, 3, "Atlantis", "Bihar", "district", 1, T1)
    db.commit()
    service.build_clean(db, survey_id=t.survey_id)
    rows = {(c.level, c.state_id, c.unique_id, c.matched): c for c in
            db.query(WebClean).filter_by(web_table_id=t.id)}
    assert (("state", 10, None, True)) in rows
    gaya = next(c for c in rows.values() if c.district_name == "Gaya")
    assert gaya.level == "district" and gaya.state_id == 10 and gaya.as_of is not None
    assert db.get(WebTable, t.id).match_summary["unmatched"] == ["Atlantis"]


def test_master_latest_snapshot_per_year(db):
    t = feed_table(db, next(_surveys))
    raw(db, t, 1, "Bihar", "Bihar", "state", 50, T_OLD)
    raw(db, t, 2, "Bihar", "Bihar", "state", 100, T1)
    raw(db, t, 3, "Bihar", "Bihar", "state", 120, T2)
    raw(db, t, 4, "Gaya", "Bihar", "district", 9, T1)
    raw(db, t, 5, "Gaya", "Bihar", "district", 11, T2)
    db.commit()
    service.build_clean(db, survey_id=t.survey_id)
    service.build_master(db, survey_id=t.survey_id)
    master = {(m.place_key, m.year): m for m in db.query(WebMaster).filter_by(web_table_id=t.id)}
    assert master[("s:10", "2026-2027")].value == 120
    assert master[("s:10", "2025-2026")].value == 50
    gaya = next(m for k, m in master.items() if k[0].startswith("d:"))
    assert gaya.value == 11 and gaya.level == "district" and gaya.unique_id


def test_list_tables_reports_levels(db):
    t = feed_table(db, next(_surveys))
    raw(db, t, 1, "Bihar", "Bihar", "state", 100, T1)
    db.commit()
    service.build_clean(db, survey_id=t.survey_id)
    service.build_master(db, survey_id=t.survey_id)
    row = next(r for r in service.list_tables(db, t.survey_id) if r["name"] == "ABHA")
    assert row["kind"] == "feed" and row["levels"] == ["state"] and row["mergeable"] is True
    assert row["latest_as_of"].startswith("2026-11-20")


# ---- 2026-12-09: a source splits one 2011 district into parts (Jaipur + Jaipur (Gramin)) ----

def test_parts_of_one_district_are_added_up_for_a_count(db):
    # the master kept whichever part came last: Jaipur showed 131 cards instead of 1,408,810
    t = feed_table(db, next(_surveys))
    raw(db, t, 1, "Gaya", "Bihar", "district", 1408679, T1)
    raw(db, t, 2, "Gaya (Gramin)", "Bihar", "district", 131, T1)
    raw(db, t, 3, "Patna", "Bihar", "district", 50, T1)
    db.commit()
    service.build_clean(db, survey_id=t.survey_id)
    service.build_master(db, survey_id=t.survey_id)
    values = {m.district_name: m.value for m in db.query(WebMaster).filter_by(web_table_id=t.id, level="district")}
    assert values["Gaya"] == 1408810 and values["Patna"] == 50


def test_parts_of_one_district_keep_the_district_s_own_value_for_a_rate(db):
    t = feed_table(db, next(_surveys))
    t.indicator_meta = {"value": {"name": "ABHA accounts", "kind": "rate"}}
    db.commit()
    raw(db, t, 1, "Gaya (Gramin)", "Bihar", "district", 40.0, T1)
    raw(db, t, 2, "Gaya", "Bihar", "district", 60.0, T1)
    raw(db, t, 3, "Nalanda (Gramin)", "Bihar", "district", 10.0, T1)
    raw(db, t, 4, "Nalanda (Shahar)", "Bihar", "district", 20.0, T1)
    db.commit()
    service.build_clean(db, survey_id=t.survey_id)
    service.build_master(db, survey_id=t.survey_id)
    values = {m.district_name: m.value for m in db.query(WebMaster).filter_by(web_table_id=t.id, level="district")}
    assert values["Gaya"] == 60.0
    assert "Nalanda" not in values   # two parts, neither the district itself: a rate is never guessed


def test_a_later_snapshot_still_replaces_an_earlier_one(db):
    t = feed_table(db, next(_surveys))
    raw(db, t, 1, "Gaya", "Bihar", "district", 100, T1)
    raw(db, t, 2, "Gaya (Gramin)", "Bihar", "district", 5, T1)
    raw(db, t, 3, "Gaya", "Bihar", "district", 120, T2)
    raw(db, t, 4, "Gaya (Gramin)", "Bihar", "district", 7, T2)
    db.commit()
    service.build_clean(db, survey_id=t.survey_id)
    service.build_master(db, survey_id=t.survey_id)
    values = {m.district_name: m.value for m in db.query(WebMaster).filter_by(web_table_id=t.id, level="district")}
    assert values["Gaya"] == 127


def test_a_place_listed_twice_in_one_snapshot_is_counted_once():
    # review 2026-12-16: a repeated row (not a part) doubled the district's count
    from types import SimpleNamespace

    from app.modules.web_warehouse.service import _parts_value

    def row(value):
        return SimpleNamespace(value=value, district_name="Jaipur")
    found = [(row(1000.0), "Jaipur"), (row(1000.0), "Jaipur"), (row(131.0), "Jaipur (Gramin)")]
    assert _parts_value(found, "count") == 1131.0
    assert _parts_value(found, "rate") == 1000.0
