"""Website Clean: one quality score per table, saved, and shown in the tables list."""
from app.modules.cleaning import quality
from app.modules.web_warehouse import service

from tests.live_feeds.test_feed_warehouse import T1, T2, feed_table, raw
from tests.web_warehouse.helpers import new_survey, saved_table


def test_table_clean_scores_each_table(db):
    s = new_survey()
    t = saved_table(db, s, ["District", "Beds"],
                    [["Patna", "1,200"], ["Gaya", "NA"], ["Gaya", "NA"], ["Nowhere", "3"],
                     ["Total", "1,203"]])
    result = service.build_clean(db, survey_id=s)
    q = result["tables"][0]["quality"]
    # raw values are kept as text, so numbers start at 0% and end at 100%
    assert q["checks"]["numbers"]["before"] == 0.0 and q["checks"]["numbers"]["after"] == 100.0
    # one copy of Gaya and the Total row are gone
    assert (q["rows_before"], q["rows_after"]) == (5, 3)
    assert q["checks"]["unique"]["removed"] == 1
    # Total is no place; Patna and Gaya found, Nowhere not
    assert q["checks"]["places"]["after"] == round(100 * 2 / 3, 1)
    assert q["checks"]["places"]["unrecognised"] == 1
    assert q["after"] > q["before"]
    saved = quality.history(db, "web", s)
    assert len(saved) == 1 and saved[0]["web_table_id"] == t.key and saved[0]["after"] == q["after"]


def test_tables_list_carries_latest_score(db):
    s = new_survey()
    t = saved_table(db, s, ["District", "Beds"], [["Patna", "1"]])
    assert service.list_tables(db, s)[0]["quality"] is None
    service.build_clean(db, survey_id=s, table=t.key)
    service.build_clean(db, survey_id=s, table=t.key)
    listed = service.list_tables(db, s)[0]["quality"]
    assert listed["after"] == quality.history(db, "web", s, web_table_id=t.id)[0]["after"]
    assert len(quality.history(db, "web", s, web_table_id=t.id)) == 2


def test_feed_clean_scores_new_rows_only(db):
    t = feed_table(db, new_survey())
    raw(db, t, 1, "Bihar", "Bihar", "state", "1,00", T1)
    raw(db, t, 2, "Gaya", "Bihar", "district", 10, T1)
    db.commit()
    q = service.build_clean(db, survey_id=t.survey_id)["tables"][0]["quality"]
    assert q["rows_before"] == 2 and q["checks"]["places"]["after"] == 100.0
    # nothing new: no score, the last one stays
    again = service.build_clean(db, survey_id=t.survey_id)["tables"][0]["quality"]
    assert again is None
    assert len(quality.history(db, "web", t.survey_id)) == 1
    raw(db, t, 3, "Bihar", "Bihar", "state", 120, T2)
    db.commit()
    q3 = service.build_clean(db, survey_id=t.survey_id)["tables"][0]["quality"]
    assert q3["rows_before"] == 1 and len(quality.history(db, "web", t.survey_id)) == 2
