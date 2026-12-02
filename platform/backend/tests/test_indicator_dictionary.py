from app.constants import indicator_dictionary as d


def test_basic_matches():
    assert d.match("Maternal deaths").id == "maternal_deaths"
    assert d.match("Infant Death").id == "infant_deaths"
    assert d.match("Deliveries").id == "deliveries_total"
    assert d.match("Average ANC 1st trimester").kind == "rate"


def test_most_specific_concept_wins():
    assert d.match("Expected Deliveries · Pregnancy Status wise ANCs").id == "deliveries_expected"
    assert d.match("High risk expected deliveries").id == "high_risk_pregnancies"
    assert d.match("Institutional deliveries").id == "deliveries_institutional"
    assert d.match("Registrations trimester 1st").id == "anc_registrations_1st_trimester"


def test_direction_and_period_type():
    c = d.match("Teen mothers")
    assert (c.kind, c.direction) == ("count", "down")
    assert d.match("Active mothers").period_type == "current"
    assert d.match("Maternal deaths").period_type == "running_total"


def test_unknown_stays_unclassified():
    assert d.match("Pregnancy id") is None
    assert d.match("Banana exports") is None
    assert d.match("") is None


def test_seeded_from_official_lists():
    ids = {c.id for c in d.concepts()}
    assert "hmis:anc_reg_1st_tri" in ids          # from hmis_indicators.tsv
    assert "kpi:KPI-10" in ids                     # from dashboard_kpis
    assert d.match("% 1st Trimester registration to Total ANC Registrations").kind == "rate"


def test_formulas_name_known_concepts():
    known = {c.id for c in d.concepts()}
    for f in d.FORMULAS:
        assert f.numerator in known and f.denominator in known
    assert d.formula("maternal_deaths_per_1000_deliveries").scale == 1000
