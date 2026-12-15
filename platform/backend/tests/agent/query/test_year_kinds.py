import pandas as pd

from app.modules.agent.query import checks
from app.modules.agent.query.view import build_view
from tests.agent.query.helpers import context, merged


def _view(years):
    df = merged()
    web = df[df["year"] == "2026-2027"]
    extra = []
    for year in years:
        chunk = web.copy()
        chunk["year"] = year
        extra.append(chunk)
    return build_view(context(pd.concat([df] + extra, ignore_index=True)))


def _notes(view, sql):
    return checks.notes(view, sql)


def test_nima_cautions_part_year():
    view = _view(["2023", "2024 (till April)"])
    got = _notes(view, "SELECT year, SUM(ayushman_cards) FROM web GROUP BY year")
    assert any("2024 is a part year (till April); don't compare it with full years." in n for n in got)
    assert not any("part year" in n for n in _notes(
        view, "SELECT SUM(ayushman_cards) FROM web WHERE year = '2023'"))


def test_nima_cautions_mixed_year_kinds():
    view = _view(["2019", "2019-2020"])
    got = _notes(view, "SELECT year, SUM(ayushman_cards) FROM web GROUP BY year")
    assert any("Calendar years (2019) and April–March years (2019-2020) are different periods." in n
               for n in got)
    assert not any("different periods" in n for n in _notes(
        view, "SELECT SUM(ayushman_cards) FROM web WHERE year = '2019'"))
