"""ETL refresh config: refresh policies and the merge check (Task 5)."""
import pytest
from pydantic import ValidationError

from app.modules.workflows.etl.config import EtlConfig, connector_for
from app.modules.workflows.etl.validate import validate_against_db

CENSUS = {"kind": "fetch", "key": "census", "label": "Census 2011", "refresh": "once",
          "request": {"survey_id": 7, "type": "api",
                      "url": "https://censusindia.gov.in/nada/index.php/api/"}}
HMIS = {"kind": "fetch", "key": "hmis", "label": "HMIS", "refresh": "recent_years",
        "request": {"survey_id": 7, "type": "api", "url": "https://hmis.mohfw.gov.in/"}}
WEB = {"kind": "web", "key": "nfhs", "label": "NFHS-5", "page_url": "https://example.org/nfhs",
       "tables": [{"locator": {"kind": "table", "index": 0}, "name": "nfhs5",
                   "place_column": "District", "state_name": "Bihar", "year": "2019-2020"}]}


def test_valid_census_hmis_config():
    cfg = EtlConfig(survey_id=7, sources=[CENSUS, HMIS])
    assert [s.key for s in cfg.sources] == ["census", "hmis"]
    assert cfg.kpis.district_periods == 2 and cfg.checks.row_drop_pct == 20
    assert cfg.report.headline_count == 8 and cfg.sources[1].recent_years == 2


def test_config_rejects_single_source(db):
    cfg = EtlConfig(survey_id=7, sources=[CENSUS])
    with pytest.raises(ValueError) as err:
        validate_against_db(db, cfg)
    assert "at least two sources" in str(err.value)
    assert "census" in str(err.value)


def test_hmis_every_run_rejected():
    with pytest.raises(ValidationError, match="HMIS"):
        EtlConfig(survey_id=7, sources=[CENSUS, {**HMIS, "refresh": "every_run"}])


def test_duplicate_keys_rejected():
    with pytest.raises(ValidationError, match="unique"):
        EtlConfig(survey_id=7, sources=[CENSUS, {**HMIS, "key": "census"}])


def test_survey_id_mismatch_rejected():
    other = {**HMIS, "request": {**HMIS["request"], "survey_id": 8}}
    with pytest.raises(ValidationError, match="survey"):
        EtlConfig(survey_id=7, sources=[CENSUS, other])


def test_invalid_fetch_request_rejected():
    broken = {**HMIS, "request": {"survey_id": 7, "type": "nonsense", "url": "x"}}
    with pytest.raises(ValidationError):
        EtlConfig(survey_id=7, sources=[CENSUS, broken])


def test_hmis_plus_web_is_mergeable():
    cfg = EtlConfig(survey_id=7, sources=[HMIS, WEB])
    assert cfg.sources[1].kind == "web" and cfg.sources[1].refresh == "once"


def test_two_census_sources_are_one_warehouse():
    with pytest.raises(ValidationError, match="one Census source"):
        EtlConfig(survey_id=7, sources=[CENSUS, {**CENSUS, "key": "census2"}])


def test_connector_for():
    assert connector_for(CENSUS["request"]) == "census"
    assert connector_for(HMIS["request"]) == "hmis"
    assert connector_for({"url": "https://data.example.org/x.csv"}) is None


def test_second_census_source_refused():
    """Each Census fetch replaces the survey's census rows, so two would erase each other."""
    bihar = {**CENSUS, "key": "census-bihar",
             "request": {**CENSUS["request"], "state": 10}}
    with pytest.raises(ValidationError, match="one Census source"):
        EtlConfig(survey_id=7, sources=[CENSUS, bihar, HMIS])


def test_merge_connectors_must_still_reach_two_sources(db):
    cfg = EtlConfig(survey_id=7, sources=[CENSUS, HMIS], merge={"connectors": ["hmis"]})
    with pytest.raises(ValueError, match="at least two sources"):
        validate_against_db(db, cfg)
    assert EtlConfig(survey_id=7, sources=[CENSUS, HMIS, WEB], merge={"connectors": ["hmis"]})
