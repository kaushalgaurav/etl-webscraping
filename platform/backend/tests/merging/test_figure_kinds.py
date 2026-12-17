"""Tests for figure_kinds: single rule for Website and uploaded table figures."""
from app.modules.merging import web_join
from app.modules.merging.figure_kinds import (
    DISTRICT_NAME_COLUMNS,
    KINDS,
    PLACE_COLUMNS,
    STATE_NAME_COLUMNS,
    UPLOAD_KIND,
    WEB_KIND,
    is_place_column,
    is_table_figure,
    is_table_group,
    kind_of,
    kind_of_group,
    merged_column,
    table_column,
)
from app.modules.web_warehouse.family import UPLOAD, WEB


def test_kinds_by_prefix():
    assert kind_of("web_beds_total") is WEB_KIND
    assert kind_of("upload_beds_total") is UPLOAD_KIND
    assert kind_of("beds_hmis") is None
    assert kind_of("population_census") is None


def test_place_columns_are_not_figures():
    assert not is_table_figure("upload_state_name")
    assert not is_table_figure("web_district_id")
    assert is_place_column("web_district_id")
    assert is_place_column("upload_state_name")
    assert is_table_figure("upload_district_data_beds")
    assert is_table_figure("web_district_data_beds")
    assert not is_table_figure("beds_hmis")


def test_groups():
    assert kind_of_group("Uploaded file") is UPLOAD_KIND
    assert kind_of_group("Website") is WEB_KIND
    assert kind_of_group("HMIS") is None
    assert is_table_group("Website")
    assert is_table_group("Uploaded file")
    assert not is_table_group("HMIS")


def test_table_column_matches_web_column():
    assert table_column(WEB_KIND, "NFHS-5 district", "anc_4") == web_join.web_column("NFHS-5 district", "anc_4")
    assert merged_column(WEB_KIND, "NFHS-5 district", "anc_4") == web_join.merged_column("NFHS-5 district", "anc_4")
    assert table_column(UPLOAD_KIND, "NFHS-5 district", "anc_4").startswith("upload_nfhs_5_district_")


def test_long_names_cut_to_63():
    long_name = "a" * 200
    c1 = table_column(UPLOAD_KIND, long_name, "ind_one")
    c2 = table_column(UPLOAD_KIND, long_name, "ind_two")
    assert len(c1) <= 63
    assert len(c2) <= 63
    assert c1 != c2


def test_place_column_tuples_and_family_link():
    assert STATE_NAME_COLUMNS == ("web_state_name", "upload_state_name")
    assert DISTRICT_NAME_COLUMNS == ("web_district_name", "upload_district_name")
    assert len(PLACE_COLUMNS) == 8
    assert len(KINDS) == 2
    assert WEB.figures is WEB_KIND
    assert UPLOAD.figures is UPLOAD_KIND
