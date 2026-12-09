"""The before/after Clean score: four checks, averaged into 0-100."""
import pandas as pd

from app.modules.cleaning import quality


def test_filled_counts_placeholders_as_empty():
    c = quality.measure(pd.DataFrame({"a": ["x", "NA", " - ", None], "b": [1.0, 2.0, None, 4.0]}))
    assert (c.cells, c.filled) == (8, 4)


def test_numbers_readable_text_vs_real_numbers():
    text = quality.measure(pd.DataFrame({"n": ["1,234", "12%", "7"]}))
    real = quality.measure(pd.DataFrame({"n": [1234.0, 12.0, 7.0]}))
    assert (text.number_cells, text.readable) == (3, 0)
    assert (real.number_cells, real.readable) == (3, 3)


def test_mostly_words_is_not_a_number_column():
    c = quality.measure(pd.DataFrame({"w": ["good", "bad", "ok", "1"]}))
    assert c.number_cells == 0


def test_column_with_no_value_is_not_counted():
    c = quality.measure(pd.DataFrame({"a": ["x", None], "other_report": [None, "NA"]}))
    assert (c.cells, c.filled) == (2, 1)


def test_duplicates_counted():
    c = quality.measure(pd.DataFrame({"a": [1, 1, 2, 2, 3]}))
    assert (c.rows, c.duplicates) == (5, 2)


def test_places_from_state_and_district():
    df = pd.DataFrame({"state_name": ["Bihar", "Bihar"], "district_name": ["Patna", "Nowhere"]})
    c = quality.measure(df, lambda f: quality.district_places(f, "state_name", "district_name"))
    assert c.places == {("bihar", "patna"): True, ("bihar", "nowhere"): False}


def test_score_before_after_and_checks():
    before = quality.measure(pd.DataFrame({"n": ["1,234", "NA", "5", "5"]}))
    after = quality.measure(pd.DataFrame({"n": [1234.0, 5.0]}))
    q = quality.score(before, after)
    assert q["checks"]["filled"]["before"] == 75.0 and q["checks"]["filled"]["after"] == 100.0
    assert q["checks"]["numbers"]["before"] == 0.0 and q["checks"]["numbers"]["after"] == 100.0
    assert q["checks"]["unique"] == {"label": "Unique rows", "before": 75.0, "after": 100.0,
                                     "removed": 1}
    # no place columns: shown as None, left out of the average
    assert q["checks"]["places"]["before"] is None
    assert q["before"] == round((75 + 0 + 75) / 3) and q["after"] == 100
    assert q["change"] == q["after"] - q["before"]
    assert (q["rows_before"], q["rows_after"]) == (4, 2)


def test_check_on_one_side_only_is_not_averaged():
    before = quality.measure(pd.DataFrame({"n": ["1", "2"]}))
    after = quality.measure(pd.DataFrame({"n": [None, None]}, dtype=object))
    q = quality.score(before, after)
    assert q["checks"]["numbers"]["after"] is None and q["checks"]["filled"]["after"] is None
    # numbers and filled apply only before, so both scores use unique only
    # (after: the two blank rows are copies of each other)
    assert q["before"] == 100 and q["after"] == 50


def test_counts_add_across_datasets():
    a = quality.measure(pd.DataFrame({"n": [1.0, None]}))
    b = quality.measure(pd.DataFrame({"n": [1.0, 2.0, 3.0, 3.0]}))
    total = quality.Counts().add(a).add(b)
    assert (total.cells, total.filled, total.rows, total.duplicates) == (6, 5, 6, 1)


def test_empty_frame_scores_none():
    q = quality.score(quality.Counts(), quality.Counts())
    assert q["before"] is None and q["after"] is None and q["change"] is None


def _q(before, after):
    return quality.score(quality.measure(pd.DataFrame({"n": before})),
                         quality.measure(pd.DataFrame({"n": after})))


def test_record_and_history_newest_first(db):
    assert quality.record(db, "census", 9101, _q(["1", "1"], [1.0]))
    assert quality.record(db, "census", 9101, _q([1.0, None], [1.0]))
    rows = quality.history(db, "census", 9101)
    # newest first: [1.0, None] -> filled 50, numbers 100, unique 100 -> 83
    assert len(rows) == 2 and rows[0]["before"] == 83 and rows[0]["after"] == 100
    assert rows[1]["before"] == 50 and rows[1]["checks"]["unique"]["removed"] == 1
    assert rows[1]["change"] == rows[1]["after"] - rows[1]["before"]
    assert quality.history(db, "hmis", 9101) == []


def test_no_survey_is_not_saved(db):
    assert quality.record(db, "census", None, _q(["1"], [1.0])) is False


def test_missing_table_is_skipped_not_an_error(db, monkeypatch):
    monkeypatch.setattr(quality, "TABLE", "clean_scores_not_migrated")
    assert quality.record(db, "census", 9102, _q(["1"], [1.0])) is False
    assert quality.history(db, "census", 9102) == []
