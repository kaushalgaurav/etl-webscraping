"""Rule matching of Sambodhi template indicators to a survey's figures: same name (with
survey/round/year words removed) and the same kind of number; a different survey round never
matches; another year matches with a note."""
from app.constants.kpi_catalog import load_catalog
from app.modules.kpi import template_match as tm
from app.modules.kpi.template_match import Candidate

CATALOG = {e["id"]: e for e in load_catalog()}
INST5 = "rmnch__percentage_of_institutional_births_nfhs_5_overall_state_and_district_lev"
LIT4 = "socio_economic__overall_literacy_among_women_nfhs_4_district_level_2015_16"
LIT5 = "socio_economic__overall_literacy_among_women_nfhs_5_district_level_2019_20"
TB = "communicable_diseases__tb_deaths_hmis_2019_20"
LIFE = "demographic__life_expectancy_at_birth_in_years"


def cand(fid, label, unit="", kind="count", context="", years=()):
    return Candidate(figure_id=fid, key=f"upload:t1:{fid}", label=label, unit=unit, kind=kind,
                     context=context, years=set(years))


def _match(entry_id, candidates):
    return [m for m in tm.rule_matches([CATALOG[entry_id]], candidates)]


def test_unit_kind_from_names():
    assert tm.unit_kind("Percentage of Institutional births") == "pct"
    assert tm.unit_kind("Overall literacy among women (%)") == "pct"
    assert tm.unit_kind("No of ABHA IDs") == "count"
    assert tm.unit_kind("Sex ratio (females per 1,000 males)") == "per"
    assert tm.unit_kind("Life expectancy at birth (In years)") is None


def test_rounds_and_years_read_from_text():
    assert tm.rounds("Overall literacy among women (%)* NFHS 5 District level") == {"NFHS-5"}
    assert tm.rounds("NFHS-4 factsheet.xlsx") == {"NFHS-4"}
    assert tm.years("Percentage of births (2019-21)") == {"2019-2021"}
    assert tm.years("TB deaths HMIS (2019-20)") == {"2019-2020"}
    assert tm.years("Incidence of Suicides during 2021") == {"2021"}


def test_nfhs5_upload_fills_the_nfhs5_indicator():
    c = cand("inst", "Institutional births %", unit="%", kind="rate",
             context="NFHS-5 factsheet.xlsx", years={"2019-2021"})
    [m] = _match(INST5, [c])
    assert (m.indicator_id, m.figure_key, m.how) == (INST5, "upload:t1:inst", "rule")
    assert m.evidence == "same name and unit" and m.year_note is None


def test_other_round_never_matches():
    c = cand("lit", "Overall literacy among women (%)", unit="%", kind="rate",
             context="NFHS-5 factsheet.xlsx", years={"2019-2020"})
    assert _match(LIT4, [c]) == []
    assert len(_match(LIT5, [c])) == 1


def test_percent_indicator_never_takes_a_count():
    c = cand("inst", "Institutional births", unit="", kind="count")
    assert _match(INST5, [c]) == []


def test_other_year_matches_with_a_note():
    c = cand("tb", "TB deaths", kind="count", context="HMIS", years={"2022-2023", "2023-2024"})
    [m] = _match(TB, [c])
    assert m.year_note == "Template asks for 2019-20; this value is for 2023-2024"


def test_unknown_unit_needs_a_near_exact_name():
    loose = cand("life", "Life expectancy of women", unit="", kind="rate")
    assert _match(LIFE, [loose]) == []
    exact = cand("life2", "Life expectancy at birth", unit="years", kind="rate")
    assert len(_match(LIFE, [exact])) == 1


def test_identity_rows_never_matched():
    assert _match("demographic__state", [cand("st", "State")]) == []


def test_two_equally_good_figures_match_neither():
    a = cand("a", "TB deaths", kind="count", context="table A")
    b = cand("b", "TB deaths", kind="count", context="table B")
    assert _match(TB, [a, b]) == []


def test_rule_ok_checks_round_and_unit():
    entry = CATALOG[LIT4]
    assert not tm.rule_ok(entry, cand("x", "Literacy", unit="%", kind="rate", context="NFHS-5"))
    assert not tm.rule_ok(entry, cand("x", "Literacy", unit="", kind="count"))
    assert tm.rule_ok(entry, cand("x", "Literacy", unit="%", kind="rate", context="NFHS-4"))
