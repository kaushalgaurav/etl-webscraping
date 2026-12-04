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


def test_new_optional_fields_default_empty_and_seeded():
    plain = d.match("Maternal deaths")
    assert plain.base is None and plain.reference is None
    kpi = {c.id: c for c in d.concepts()}
    assert kpi["kpi:KPI-10"].theme == "Maternal Health" and kpi["kpi:KPI-10"].base == "KPI-26"
    assert kpi["kpi:KPI-12"].base == "anc_reg_hmis"
    assert all(kpi[f"kpi:{k}"].reported_only for k in ("KPI-21", "KPI-22", "KPI-27", "KPI-28"))
    assert kpi["hmis:infant_deaths"].reported_only
    assert kpi["hmis:anc_reg"].steps == ("anc_reg_hmis", "anc_4plus_hmis", "KPI-26")
    assert kpi["deliveries_total"].steps == ()
