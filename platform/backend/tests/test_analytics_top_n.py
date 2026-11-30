"""'Top N' for Ask a prompt on a merged table (found in the 2026-11-25 end-to-end test:
it returned all ~500 columns, including timestamps, and the request failed)."""
import json

import pandas as pd

from app.modules.analytics.service import run_computation


def merged():
    rows = []
    for period in ("UpToSeptember", "UpToMarch"):  # census repeats on every HMIS period row
        for uid, d, lit in ((101, "Patna", 60.0), (102, "Gaya", 50.0), (103, "Nalanda", 55.0)):
            rows.append({"unique_id": uid, "state_name_census": "Bihar", "district_name_census": d,
                         "period_hmis": period, "female_literacy_census": lit, "inst_del_hmis": 5,
                         "_ingested_at": pd.Timestamp("2026-11-25"), "other_census": 1})
    return pd.DataFrame(rows)


def test_top_n_returns_places_and_the_ranked_column_once_each():
    out = run_computation(merged(), {"type": "top_n", "column": "female_literacy_census", "n": 2,
                                     "ascending": True})
    assert out["ok"], out
    rows = out["result"]
    assert [r["district"] for r in rows] == ["Gaya", "Nalanda"]
    assert set(rows[0]) == {"state", "district", "female_literacy_census"}
    json.dumps(rows)  # storable


def test_top_n_one_row_per_district_when_sources_fill_different_name_columns():
    df = pd.DataFrame([
        {"unique_id": 197, "district_name_hmis": None, "district_name_census": "Murshidabad", "x_census": 9},
        {"unique_id": 197, "district_name_hmis": "Murshidabad", "district_name_census": "Murshidabad", "x_census": 9},
        {"unique_id": 812, "district_name_hmis": "Jaipur", "district_name_census": "Jaipur", "x_census": 8}])
    rows = run_computation(df, {"type": "top_n", "column": "x_census", "n": 5})["result"]
    assert [r["district"] for r in rows] == ["Murshidabad", "Jaipur"]


def test_top_n_on_an_hmis_column_keeps_its_period():
    rows = run_computation(merged(), {"type": "top_n", "column": "inst_del_hmis", "n": 10})["result"]
    assert len(rows) == 6 and {r["period_hmis"] for r in rows} == {"UpToSeptember", "UpToMarch"}
