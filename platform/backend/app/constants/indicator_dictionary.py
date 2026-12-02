"""Indicator dictionary: what a figure measures, whichever site it came from.

A figure's name ("Maternal deaths", "High risk expected deliveries") is matched
to a **concept**, which says how to read it: count or rate, whether higher is
better or worse, and what kind of total it is (a running total, a current
status, or a rate). **Formulas** combine two concepts into a rate (maternal
deaths per 1,000 deliveries) wherever a survey holds both.

Nothing here is about one portal. The hand-written concepts cover common
public-health measures; the official lists the backend already holds
(`hmis_indicators.tsv`, the 28 dashboard KPIs) are added as lower-priority
seeds. To teach it a new measure, add a Concept: no code change.

Matching is deterministic: a concept matches when every word of one of its
phrases appears in the name (plural-insensitive). The concept with the most
matching words wins; on a tie, the one whose words start earliest in the name
(the qualifier leads: "High risk expected deliveries" is about high risk);
then hand-written before seeded. No match = unclassified, never guessed.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, replace
from functools import lru_cache

# Words that make a figure "lower is better", and words that make it a rate.
DOWN_WORDS = re.compile(
    r"death|mortality|(^|_|\b)(imr|mmr|nmr|u5mr|sbr)(_|\b|$)|still_?\s?birth|low_?\s?birth|"
    r"anaemi|anemi|underweight|stunt|wast|dropout|shortfall|vacan|teen|high_?\s?risk", re.I)
RATE_WORDS = re.compile(
    r"(^|_|\b)(pct|percent|percentage|rate|ratio|share|coverage|per|avg|average|"
    r"mean|index|proportion)(_|\b|$)|%|(^|_|\b)vs(_|\b|$)", re.I)

# Directions of the 28 fixed dashboard KPIs (constants/dashboard_kpis.py).
KPI_LOWER_IS_BETTER = {"KPI-21", "KPI-22", "KPI-27", "KPI-28"}
KPI_NEUTRAL = {"KPI-02", "KPI-06", "KPI-09", "KPI-15", "KPI-25", "KPI-26", "KPI-01"}


@dataclass(frozen=True)
class Concept:
    id: str
    name: str
    kind: str          # count | rate
    direction: str     # up | down | neutral
    period_type: str   # running_total | current | rate
    words: tuple[str, ...]
    # Used by the dynamic dashboard (all optional):
    theme: str | None = None            # e.g. "Maternal Health"
    base: str | None = None             # figure id of the count this rate is a share of
    reported_only: bool = False         # low values may be under-reporting, not good news
    reference: dict | None = None       # a fixed target, e.g. {"value": 90, "label": "..."}
    steps: tuple[str, ...] = ()         # figure ids of a funnel that starts here


@dataclass(frozen=True)
class Formula:
    id: str
    name: str
    numerator: str
    denominator: str
    scale: float
    unit: str
    direction: str


def _c(id, name, kind, direction, period_type, *words) -> Concept:
    return Concept(id, name, kind, direction, period_type, tuple(words))


# Dashboard fields for concepts, by concept id (applied in concepts()).
_TOTAL_DELIVERIES, _ANC_REGISTERED = "KPI-26", "anc_reg_hmis"
EXTRA: dict[str, dict] = {
    "kpi:KPI-10": {"base": _TOTAL_DELIVERIES}, "kpi:KPI-11": {"base": _TOTAL_DELIVERIES},
    "kpi:KPI-12": {"base": _ANC_REGISTERED}, "kpi:KPI-13": {"base": _ANC_REGISTERED},
    "hmis:pct_inst_del": {"base": "total_del_hmis"}, "hmis:pct_safe_del": {"base": "total_del_hmis"},
    "hmis:pct_anc_4plus": {"base": _ANC_REGISTERED}, "hmis:pct_anc_1st_tri": {"base": _ANC_REGISTERED},
    **{f"kpi:{k}": {"reported_only": True} for k in ("KPI-21", "KPI-22", "KPI-27", "KPI-28")},
    "hmis:infant_deaths": {"reported_only": True}, "hmis:maternal_deaths": {"reported_only": True},
    "maternal_deaths": {"reported_only": True}, "infant_deaths": {"reported_only": True},
    "neonatal_deaths": {"reported_only": True}, "still_births": {"reported_only": True},
    "hmis:anc_reg": {"steps": ("anc_reg_hmis", "anc_4plus_hmis", _TOTAL_DELIVERIES)},
}
# Themes of the hand-written concepts, by their section.
_THEMES = {
    "Maternal Health": ("deliveries_", "live_births", "still_births", "maternal_deaths", "anc_",
                        "avg_anc", "high_risk", "anaemic", "teen_", "age_over", "multigravida",
                        "tt_doses", "ifa_", "mothers_counselled", "active_mothers"),
    "Mortality": ("infant_deaths", "neonatal_deaths"),
    "Child Health": ("full_immunisation", "children_screened"),
    "Disease Control": ("tb_",),
    "Health Services": ("opd_", "ipd_", "hospital_", "claims", "cards_", "hospitals_", "abha_",
                        "facilities_", "professionals_", "meetings_", "vacancies"),
}


def _hand_theme(concept_id: str) -> str | None:
    hits = [(len(p), t) for t, prefixes in _THEMES.items() for p in prefixes if concept_id.startswith(p)]
    return max(hits)[1] if hits else None


RT, CUR, RATE = "running_total", "current", "rate"

HAND_WRITTEN: list[Concept] = [
    # Maternal and newborn health
    # "=": only the plain name ("C-section deliveries" is not all deliveries).
    _c("deliveries_total", "Deliveries", "count", "neutral", RT, "=deliveries", "=total deliveries"),
    _c("deliveries_institutional", "Institutional deliveries", "count", "up", RT,
       "institutional deliveries", "institutional delivery"),
    _c("deliveries_home", "Home deliveries", "count", "down", RT, "home deliveries", "home delivery"),
    _c("deliveries_expected", "Expected deliveries", "count", "neutral", CUR, "expected deliveries"),
    _c("live_births", "Live births", "count", "neutral", RT, "live births"),
    _c("still_births", "Still births", "count", "down", RT, "still births", "stillbirths"),
    _c("maternal_deaths", "Maternal deaths", "count", "down", RT, "maternal deaths"),
    _c("infant_deaths", "Infant deaths", "count", "down", RT, "infant deaths"),
    _c("neonatal_deaths", "Neonatal deaths", "count", "down", RT, "neonatal deaths"),
    _c("anc_registrations", "ANC registrations", "count", "up", RT, "anc registrations", "registrations"),
    _c("anc_registrations_1st_trimester", "ANC registrations in the 1st trimester", "count", "up", RT,
       "registrations 1st trimester", "1st trimester registration", "first trimester registration"),
    _c("anc_4plus", "Pregnant women with 4+ ANC check-ups", "count", "up", RT, "4 anc", "anc 4", "4 or more anc"),
    _c("avg_anc_visits", "Average ANC visits", "rate", "up", RATE, "average anc", "avg anc"),
    _c("high_risk_pregnancies", "High-risk pregnancies", "count", "down", CUR,
       "high risk", "high risk pregnancies"),
    _c("anaemic_pregnant", "Anaemic pregnant women", "count", "down", CUR, "anaemic"),
    _c("teen_mothers", "Teen mothers", "count", "down", RT, "teen mothers", "teenage pregnancy"),
    _c("age_over_35", "Mothers aged over 35", "count", "neutral", RT, "age greater than 35", "above 35"),
    _c("multigravida", "Multigravida mothers", "count", "neutral", RT, "multi gravida", "multigravida"),
    _c("tt_doses", "TT/Td doses given", "count", "up", RT, "tt doses", "td doses"),
    _c("ifa_recipients", "IFA recipients", "count", "up", RT, "ifa"),
    _c("mothers_counselled", "Mothers counselled", "count", "up", RT, "counselled"),
    _c("active_mothers", "Active mothers", "count", "neutral", CUR, "active mothers"),
    # Child health and immunisation
    _c("full_immunisation", "Fully immunised children", "count", "up", RT,
       "fully immunised", "full immunisation", "full immunization", "fully immunized"),
    _c("children_screened", "Children screened", "count", "up", RT, "screened", "screenings"),
    # Disease programmes
    _c("tb_notified", "TB cases notified", "count", "neutral", RT, "tb notified", "tb cases"),
    _c("tb_treatment_success", "TB treatment success rate", "rate", "up", RATE, "treatment success"),
    # Services, insurance, digital health, infrastructure, staff
    _c("opd_visits", "OPD visits", "count", "neutral", RT, "opd"),
    _c("ipd_admissions", "IPD admissions", "count", "neutral", RT, "ipd"),
    _c("hospital_admissions", "Hospital admissions", "count", "neutral", RT,
       "hospital admissions", "admissions"),
    _c("claims", "Claims", "count", "neutral", RT, "claims"),
    _c("cards_created", "Health insurance cards created", "count", "up", RT, "cards created", "ayushman cards"),
    _c("hospitals_empanelled", "Hospitals empanelled", "count", "up", CUR, "hospitals empanelled"),
    _c("abha_created", "ABHA (health accounts) created", "count", "up", RT, "abha"),
    _c("facilities_verified", "Verified health facilities", "count", "up", CUR,
       "verified facilities", "verified health facilities"),
    _c("professionals_verified", "Verified healthcare professionals", "count", "up", CUR,
       "verified healthcare professionals"),
    _c("meetings_held", "Meetings held", "count", "up", RT, "meetings"),
    _c("vacancies", "Vacant posts", "count", "down", CUR, "vacant", "vacancies"),
]

FORMULAS: list[Formula] = [
    Formula("maternal_deaths_per_1000_deliveries", "Maternal deaths per 1,000 deliveries",
            "maternal_deaths", "deliveries_total", 1000, "per 1,000 deliveries", "down"),
    Formula("infant_deaths_per_1000_deliveries", "Infant deaths per 1,000 deliveries",
            "infant_deaths", "deliveries_total", 1000, "per 1,000 deliveries", "down"),
    Formula("maternal_deaths_per_100000_live_births", "Maternal deaths per 1,00,000 live births",
            "maternal_deaths", "live_births", 100_000, "per 1,00,000 live births", "down"),
    Formula("infant_deaths_per_1000_live_births", "Infant deaths per 1,000 live births",
            "infant_deaths", "live_births", 1000, "per 1,000 live births", "down"),
    Formula("institutional_delivery_share", "Institutional share of deliveries (%)",
            "deliveries_institutional", "deliveries_total", 100, "%", "up"),
    Formula("high_risk_share", "High-risk share of expected deliveries (%)",
            "high_risk_pregnancies", "deliveries_expected", 100, "%", "down"),
    Formula("anaemic_share", "Anaemic share of expected deliveries (%)",
            "anaemic_pregnant", "deliveries_expected", 100, "%", "down"),
    Formula("teen_mother_share", "Teen mothers' share of expected deliveries (%)",
            "teen_mothers", "deliveries_expected", 100, "%", "down"),
    Formula("first_trimester_registration_share", "ANC registered in the 1st trimester (%)",
            "anc_registrations_1st_trimester", "anc_registrations", 100, "%", "up"),
]


def _token(word: str) -> str:
    word = word.replace("anemi", "anaemi")
    if len(word) > 4 and word.endswith("ies"):
        return word[:-3] + "y"
    if len(word) > 3 and word.endswith("s") and not word.endswith("ss"):
        return word[:-1]
    return word


def _ordered_tokens(text: str) -> list[str]:
    text = str(text or "").lower().replace("&", " and ")
    return [_token(w) for w in re.findall(r"[a-z0-9]+", text)]


def tokens(text: str) -> frozenset[str]:
    """Lowercase word tokens, plural-insensitive ("deaths" -> "death", "deliveries" -> "delivery")."""
    return frozenset(_ordered_tokens(text))


def _seed_kind(text: str) -> str:
    return "rate" if text.strip().startswith("%") or RATE_WORDS.search(text) else "count"


def _seeds() -> list[Concept]:
    from app.constants import dashboard_kpis, hmis_indicators
    out = []
    kpi_theme = {kpi[c]: kpi["domain"] for kpi in dashboard_kpis.KPIS
                 for c in ("column", "numerator") if kpi.get(c)}
    for meta in hmis_indicators.indicator_map().values():
        variable, label = meta.get("variable"), meta.get("indicator")
        if not variable or not label:
            continue
        kind = _seed_kind(label)
        direction = "down" if DOWN_WORDS.search(label) else "up" if kind == "rate" else "neutral"
        out.append(Concept(f"hmis:{variable}", label, kind, direction,
                           RATE if kind == "rate" else RT, (label,),
                           theme=kpi_theme.get(f"{variable}_hmis")))
    for kpi in dashboard_kpis.KPIS:
        kind = "count" if kpi.get("aggregation") == "sum" else "rate"
        direction = ("down" if kpi["id"] in KPI_LOWER_IS_BETTER else
                     "neutral" if kpi["id"] in KPI_NEUTRAL or kind == "count" else "up")
        out.append(Concept(f"kpi:{kpi['id']}", kpi["name"], kind, direction,
                           RATE if kind == "rate" else RT, (kpi["name"],), theme=kpi["domain"]))
    return out


@lru_cache(maxsize=1)
def concepts() -> list[Concept]:
    """Hand-written concepts first, then the seeds from the official lists."""
    out = [replace(c, theme=c.theme or _hand_theme(c.id)) for c in HAND_WRITTEN] + _seeds()
    return [replace(c, **EXTRA[c.id]) if c.id in EXTRA else c for c in out]


@lru_cache(maxsize=1)
def by_id() -> dict[str, Concept]:
    return {c.id: c for c in concepts()}


# Words that don't change what a plain name ("=" phrase) means: "Total deliveries", "No. of deliveries".
_FILLER = frozenset({"total", "no", "number", "of", "reported", "all", "the"})


@lru_cache(maxsize=4096)
def match(text: str) -> Concept | None:
    words = _ordered_tokens(text)
    have = set(words)
    if not have:
        return None
    best, best_key = None, None
    for rank, concept in enumerate(concepts()):
        for phrase in concept.words:
            need = tokens(phrase)
            if not need or not need <= have:
                continue
            if phrase.startswith("=") and have - _FILLER != need - _FILLER:
                continue
            start = min(words.index(t) for t in need)
            key = (-len(need), start, rank)
            if best_key is None or key < best_key:
                best, best_key = concept, key
    return best


def formula(formula_id: str) -> Formula:
    return next(f for f in FORMULAS if f.id == formula_id)
