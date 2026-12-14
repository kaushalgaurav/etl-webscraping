"""One warehouse code path, several families of tables: the Website family is the default."""
from app.models import CleanScore
from app.modules.cleaning import quality
from app.modules.web_warehouse import family, service

from tests.web_warehouse.helpers import new_survey, saved_table

HEADER = ["District", "Beds"]
ROWS = [["Patna", "10"], ["Gaya", "1,250"], ["Total", "1260"]]


def _without_scores(answer: dict) -> dict:
    """The answer minus what depends on when it ran."""
    return {**answer, "tables": [{k: v for k, v in t.items() if k != "quality"}
                                 for t in answer["tables"]]}


def test_web_family_is_the_default(db):
    survey = new_survey()
    saved_table(db, survey, HEADER, ROWS)
    default = service.build_clean(db, survey_id=survey)
    explicit = service.build_clean(db, survey_id=survey, family=family.WEB)
    assert _without_scores(default) == _without_scores(explicit)
    assert explicit["tables"][0]["match_summary"]["matched"] == 2
    assert (service.build_master(db, survey_id=survey, family=family.WEB)
            == service.build_master(db, survey_id=survey))


def test_web_family_names_its_tables(db):
    assert family.WEB.table.__tablename__ == "web_tables"
    assert family.WEB.id_column == "web_table_id" and family.WEB.connector == "web"
    assert family.WEB.feeds is True


def test_list_table_rows_keeps_list_tables(db):
    survey = new_survey()
    table = saved_table(db, survey, HEADER, ROWS)
    service.build_clean(db, survey_id=survey)
    rows = service.list_table_rows(db, survey, family=family.WEB)
    assert [t.id for t, _ in rows] == [table.id]
    counts = rows[0][1]
    assert counts["mergeable"] is True and counts["rows"] == 3 and counts["values"] == 3
    assert counts["quality"] == service.list_tables(db, survey)[0]["quality"]


def test_quality_keyed_by_the_family_column(db):
    survey = new_survey()
    table = saved_table(db, survey, HEADER, ROWS)
    service.build_clean(db, survey_id=survey)
    assert quality.latest_per_table(db, [table.id], column="web_table_id")[table.id]["after"] is not None
    saved = db.query(CleanScore).filter_by(web_table_id=table.id).all()
    assert saved and all(s.upload_table_id is None for s in saved)
