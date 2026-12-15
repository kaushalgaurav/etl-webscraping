import pandas as pd

from app.modules.merging import web_join


def frame(year, col):
    return pd.DataFrame({web_join.KEY: [1028, 1034], web_join.YEAR: [year, year], col: [1.0, 2.0]})


def test_merge_note_on_mixed_kinds():
    _, report = web_join.join_with_web(None, None, [frame("2019", "web_a_x"), frame("2019-2020", "web_b_y")])
    note = next(r for r in report if r.startswith("Years written two ways"))
    assert "(2019 and 2019-2020) were not joined on year" in note and "table 1 (2019)" in note


def test_no_note_when_years_are_one_kind():
    _, report = web_join.join_with_web(None, None, [frame("2019", "web_a_x"), frame("2020", "web_b_y")])
    assert not any("written two ways" in r for r in report)
