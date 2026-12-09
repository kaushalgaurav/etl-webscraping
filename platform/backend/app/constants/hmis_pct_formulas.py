"""HMIS percentages as one count over another, so India and state values are true shares.

HMIS publishes each district's percentage ("% Home deliveries to Total Reported
Deliveries"). Averaging those over districts gives every district the same weight:
for home deliveries in 2019-20 that is 6.14% for India, while the real share
(all home deliveries ÷ all deliveries) is 5.37%. With the two counts, India and a
state are total ÷ total; a single district gives HMIS's own figure back (to its
rounding).

Each formula below was found in the data (2026-12-08, survey 101: Census + HMIS
2019-20, 609 districts): the counts reproduce HMIS's percentage in every
district, and the readable names say the same thing. A formula is still used
for a survey only when that survey's own rows agree (`verified`); otherwise
the percentage stays an average of districts and is described as one.
Percentages without a formula (their counts aren't in HMIS's district reports,
e.g. HIV tests) stay averages.

Keys and parts are HMIS variables without the `_hmis` suffix.
"""
import pandas as pd

FORMULAS: dict[str, tuple[tuple[str, ...], str]] = {
    # deliveries
    "pct_inst_del": (("inst_del",), "total_del"),
    "pct_home_del": (("home_del",), "total_del"),
    "pct_safe_del": (("inst_del", "home_del_sba"), "total_del"),
    "pct_live_births_del": (("live_births",), "total_del"),
    "pct_pnc_48h_14d": (("pnc_48h_14d",), "total_del"),
    "pct_home_del_sba": (("home_del_sba",), "home_del"),
    "pct_pnc_48h_home": (("pnc_48h_home",), "home_del"),
    "pct_del_public": (("del_public",), "inst_del"),
    "pct_del_pvt": (("del_pvt",), "inst_del"),
    "pct_csec": (("csec_public", "csec_pvt"), "inst_del"),
    "pct_csec_public": (("csec_public",), "del_public"),
    "pct_csec_pvt": (("csec_pvt",), "del_pvt"),
    "pct_discharge_lt48h_public": (("discharge_lt48h_public",), "del_public"),
    "pct_discharge_lt48h_pvt": (("discharge_lt48h_pvt",), "del_pvt"),
    # antenatal care (over women registered for ANC)
    "pct_anc_1st_tri": (("anc_reg_1st_tri",), "anc_reg"),
    "pct_anc_4plus": (("anc_4plus",), "anc_reg"),
    "pct_inst_del_anc": (("inst_del",), "anc_reg"),
    "pct_mtp_public_anc": (("mtp_public",), "anc_reg"),
    "pct_albendazole": (("albendazole",), "anc_reg"),
    "pct_calcium_360": (("calcium_360",), "anc_reg"),
    "pct_ifa_180": (("ifa_180",), "anc_reg"),
    "pct_gdm_pos": (("gdm_pos",), "anc_reg"),
    "pct_ogtt_tested": (("ogtt_tested",), "anc_reg"),
    "pct_syphilis_tested": (("syphilis_tested",), "anc_reg"),
    "pct_tt2_booster": (("tt2", "tt_booster"), "anc_reg"),
    # newborns and immunisation (over live births)
    "pct_bcg": (("bcg",), "live_births"),
    "pct_bf_1hr": (("bf_1hr",), "live_births"),
    "pct_hepb0": (("hepb0",), "live_births"),
    "pct_opv0": (("opv0",), "live_births"),
    "pct_measles_mr": (("measles", "mr"), "live_births"),
    "pct_nb_weighed": (("nb_weighed",), "live_births"),
    "pct_lbw": (("lbw",), "nb_weighed"),
    # family planning
    "pct_steril_public": (("steril_public",), "steril_total"),
    "pct_steril_pvt": (("steril_pvt",), "steril_total"),
    "pct_vasectomy": (("vasectomy",), "steril_total"),
    "pct_tubectomy": (("tubectomy",), "steril_total"),
    # hospital services
    "pct_hysterectomy": (("hysterectomy",), "major_ops"),
    "pct_ipd_opd": (("ipd",), "opd_total"),
    "pct_opd_ayush": (("opd_ayush",), "opd_total"),
    "pct_opd_dental": (("opd_dental",), "opd_total"),
}

SUFFIX = "_hmis"
# HMIS rounds its percentages to 2 decimals: 0.06 points leaves room for that.
TOLERANCE = 0.06
# Share of a survey's districts (with all three values) that must agree.
MIN_AGREEMENT = 0.95
MIN_DISTRICTS = 3


def _variable(column: str) -> str | None:
    if not column.endswith(SUFFIX) or column.endswith("_prev" + SUFFIX):
        return None
    return column[:-len(SUFFIX)]


def numerator_column(variable: str) -> str:
    """The numerator's column: the count itself, or the sum the report adds (two counts)."""
    parts = FORMULAS[variable][0]
    return parts[0] + SUFFIX if len(parts) == 1 else f"__rpt_{variable}_num{SUFFIX}"


def formula(column: str) -> tuple[str, str, tuple[str, ...]] | None:
    """(numerator column, denominator column, numerator parts) of an HMIS % column."""
    variable = _variable(column)
    if variable not in FORMULAS:
        return None
    parts, base = FORMULAS[variable]
    return numerator_column(variable), base + SUFFIX, tuple(p + SUFFIX for p in parts)


def _sum(df: pd.DataFrame, columns: tuple[str, ...]) -> pd.Series:
    values = [pd.to_numeric(df[c], errors="coerce") for c in columns]
    return pd.concat(values, axis=1).sum(axis=1, min_count=1)


def add_numerators(df: pd.DataFrame, wanted=None) -> pd.DataFrame:
    """Add the summed numerators (`__rpt_<pct>_num_hmis`, and `_prev_hmis` from the
    previous-year columns) to `df` in place; `wanted` limits it to those columns."""
    for variable, (parts, _) in FORMULAS.items():
        if len(parts) == 1:
            continue
        for tail in (SUFFIX, "_prev" + SUFFIX):
            name = f"__rpt_{variable}_num{tail}"
            columns = tuple(p + tail for p in parts)
            if (wanted is None or name in wanted) and name not in df.columns \
                    and all(c in df.columns for c in columns):
                df[name] = _sum(df, columns)
    return df


def verified(df: pd.DataFrame, column: str) -> bool:
    """True when this survey's rows agree: the counts give HMIS's own percentage in at
    least MIN_AGREEMENT of the districts that have all of them."""
    found = formula(column)
    if found is None or column not in df.columns:
        return False
    _, base, parts = found
    if base not in df.columns or not all(p in df.columns for p in parts):
        return False
    published = pd.to_numeric(df[column], errors="coerce")
    den = pd.to_numeric(df[base], errors="coerce")
    num = _sum(df, parts)
    rows = published.notna() & num.notna() & (den > 0)
    if rows.sum() < MIN_DISTRICTS:
        return False
    agree = ((100 * num[rows] / den[rows]) - published[rows]).abs() <= TOLERANCE
    return bool(agree.mean() >= MIN_AGREEMENT)
