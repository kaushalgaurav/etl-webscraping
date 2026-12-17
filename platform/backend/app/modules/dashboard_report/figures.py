"""Which figures a survey can report on, and how each one rolls up.

Two kinds:

* **Named figures**: the 28 fixed dashboard KPIs (`constants/dashboard_kpis.py`)
  whose columns this survey has, with their own formulas.
* **Every other number column** the survey merged: Census, HMIS, Website, or a
  live feed's state figures. A count is summed over places; a rate is averaged
  (never summed). Website feeds say which they are; otherwise the column name
  decides (pct / rate / ratio / per / share / coverage = rate).

Direction ("is higher better?") decides the words improved / worsened and
"needs attention". Counts and anything unclear are neutral: rose / fell.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

import pandas as pd

from app.constants import dashboard_kpis, hmis_indicators, hmis_pct_formulas
from app.constants import indicator_dictionary as dictionary
from app.modules.dashboard_report import frame as fr
from app.modules.dashboard_report.webinfo import uploaded_file
from app.modules.merging import figure_kinds

# nimbli's six dashboard cards, in its order.
DEFAULT_CARDS = ["KPI-01", "KPI-03", "KPI-10", "KPI-12", "KPI-21", "KPI-23"]
DEFAULT_HEADLINE = "KPI-10"
MAX_CARDS = 8

LOWER_IS_BETTER = dictionary.KPI_LOWER_IS_BETTER
NEUTRAL = dictionary.KPI_NEUTRAL

_SKIP = re.compile(r"^_|(^|_)(id|code)(_|$)|ingested_at|^year$|^survey_id|_prev_hmis$|"
                   r"^metric_year|^unique_id$|(^|_)(lat|lon|latitude|longitude|pin|pincode)(_|$)")
# A Website figure column is web_<table>_<figure>; only these are its identity columns
# (a figure may well be called "Pregnancy id": a table's total count).
_WEB_IDENTITY = {"web_state_name", "web_district_name", "web_state_id", "web_district_id"}
# ...but a figure that is a code, a serial number or a coordinate is never a figure.
_WEB_NOT_FIGURE = re.compile(r"(^|_)(code|lat|lon|latitude|longitude|pin|pincode|s_no|sno|sr_no|srno|sl_no|"
                             r"slno|serial|serial_no|serial_number)$")


def _skip(column: str) -> bool:
    if figure_kinds.kind_of(column) is not None:
        return figure_kinds.is_place_column(column) or bool(_WEB_NOT_FIGURE.search(column))
    return bool(_SKIP.search(column))


_RATE = dictionary.RATE_WORDS
_DOWN = dictionary.DOWN_WORDS

SCALES = {"weighted_pct": 100, "literacy_pct": 100, "per_1000": 1000, "per_100000": 100_000}
LITERACY_BASE = {
    "total_population_both_sexes_census": "__rpt_pop7_both_census",
    "total_population_females_census": "__rpt_pop7_females_census",
    "total_population_males_census": "__rpt_pop7_males_census",
}


@dataclass
class Figure:
    id: str
    label: str
    group: str            # Census | HMIS | Website | Other
    unit: str             # "%", "per 1,000", "persons", "" ...
    kind: str             # count | rate
    direction: str        # up | down | neutral
    spec: dict | None     # explorer KPI spec; None for difference / state-only
    columns: list[str] = field(default_factory=list)
    domain: str = ""
    named: bool = False
    state_only: bool = False
    difference: tuple[str, str] | None = None
    note: str = ""
    concept: str | None = None      # indicator dictionary concept (or formula) id
    period_type: str | None = None  # running_total | current | rate
    period_text: str | None = None  # "total up to 02 Dec 2026" when the source gives no period
    undated: bool = False
    derived: bool = False           # a rate built from two figures (indicator dictionary formula)
    table_id: int | None = None     # Website table the figure (numerator) comes from
    site: str | None = None
    added: bool = False             # a KPI an admin added from a suggestion (kpi/suggestions.py)

    @property
    def change_kind(self) -> str:
        """Change of a percentage is in points; of anything else, in percent."""
        return "pp" if self.unit in ("%", "pp") else "pct"

    @property
    def census_only(self) -> bool:
        return bool(self.columns) and all(group_of(c) in ("Census", "Other") for c in self.columns)

    def public(self) -> dict:
        return {"id": self.id, "label": self.label, "group": self.group, "unit": self.unit,
                "kind": self.kind, "direction": self.direction, "domain": self.domain,
                "named": self.named, "state_only": self.state_only, "concept": self.concept,
                "period_type": self.period_type, "period_text": self.period_text,
                "derived": self.derived, "added": self.added}


def uploaded_files(figures) -> list[str]:
    """The uploaded files these figures came from, for the notes (spec §9)."""
    return sorted({name for f in figures if (name := uploaded_file(f.site))})


def group_of(column: str) -> str:
    kind = figure_kinds.kind_of(column)
    if kind is not None:
        return kind.group
    if column.endswith("_hmis"):
        return "HMIS"
    if column.endswith("_census"):
        return "Census"
    return "Other"


def _humanise(column: str) -> str:
    text = re.sub(r"_(census|hmis)$", "", column).replace("_", " ").strip()
    return text[:1].upper() + text[1:]


def _hmis_labels() -> dict[str, str]:
    return {m["variable"]: m["indicator"] for m in hmis_indicators.indicator_map().values() if m["variable"]}


# Short forms common on Indian health dashboards, spelled out in labels.
_WORDS = {"tri": "trimester", "reg": "registrations", "avg": "average", "del": "deliveries",
          "anc": "ANC", "pnc": "PNC", "ifa": "IFA", "tt": "TT", "hfr": "HFR", "hpr": "HPR",
          "abha": "ABHA", "opd": "OPD", "ipd": "IPD", "recepients": "recipients"}


def _words(field: str) -> str:
    words = [_WORDS.get(w.lower(), w.lower()) for w in re.split(r"[_\s]+", field) if w]
    text = " ".join(words)
    return text[:1].upper() + text[1:]


def readable_web_label(label: str) -> str:
    """'<table> · <figure>' as people read it. A technical field name (one word
    that is long, or carries '-' / '.', or ends in count / countdistinct, e.g.
    'MEG_..._DETAILS-pregnancy_id-countdistinct') gives way to the table name;
    a snake_case or ALL_CAPS field becomes words ('reg_tri_1st' -> 'Registrations
    trimester 1st')."""
    table, sep, figure = label.partition(" · ")
    if not sep:
        table, figure = "", label
    one_word = " " not in figure.strip()
    technical = one_word and (re.search(r"[-.]", figure) or len(figure) > 28
                              or re.search(r"(count|countdistinct|doc_count)$", figure, re.I))
    if technical and table:
        return table
    if one_word and ("_" in figure or figure.islower()):
        figure = _words(figure)
    return f"{table} · {figure}" if table else figure


_COPY = re.compile(r"\s*\(\d+\)\s*$")


def _technical(figure: str) -> bool:
    one_word = " " not in figure.strip()
    return bool(re.search(r"(^|\s)id$", figure.strip(), re.I)) or (one_word and bool(
        re.search(r"[-.]", figure) or len(figure) > 28
        or re.search(r"(count|countdistinct|doc_count)$", figure, re.I)))


def clean_web_label(label: str) -> str:
    """A Website figure's name as people read it: no " (2)" copy markers, no
    "tab · table · figure" chain when the figure says enough alone, and a
    technical figure name ("Pregnancy id", "MEG_..-countdistinct") gives way
    to its table's name."""
    parts = [_COPY.sub("", p).strip() for p in str(label).split(" · ") if p.strip()]
    if not parts:
        return str(label)
    if len(parts) >= 2 and _technical(parts[-1]):
        return " · ".join(parts[:-1])
    last = parts[-1]
    if " " not in last and ("_" in last or last.islower() or last.isupper()):
        last = _words(last)
    if len(parts) == 1:
        return last
    if len(last.split()) >= 2 or dictionary.match(last) is not None:
        return last
    return f"{parts[-2]} · {last}"


def _fallback_label(label: str) -> str:
    """Unique name when two cleaned labels collide: '<table> · <figure>'."""
    parts = [_COPY.sub("", p).strip() for p in str(label).split(" · ") if p.strip()]
    return readable_web_label(" · ".join(parts))


def period_text(info, period_type: str | None) -> str | None:
    if info is None or not info.undated or info.as_of is None:
        return None
    day = info.as_of.strftime("%d %b %Y")
    return f"total up to {day}" if period_type == "running_total" else f"as published on {day}"


def _kind_from_name(column: str) -> str:
    return "rate" if _RATE.search(column) else "count"


def _direction(column: str, kind: str) -> str:
    if _DOWN.search(column):
        return "down"
    return "up" if kind == "rate" else "neutral"


def _named(kpi: dict) -> Figure | None:
    agg = kpi["aggregation"]
    direction = "down" if kpi["id"] in LOWER_IS_BETTER else "neutral" if kpi["id"] in NEUTRAL else "up"
    common = {"id": kpi["id"], "label": kpi["name"], "unit": kpi["unit"], "direction": direction,
              "domain": kpi["domain"], "named": True, "note": kpi.get("meaning", "")}
    if agg == "difference":
        return Figure(**common, group="Census", kind="rate", spec=None,
                      difference=(kpi["minuend"], kpi["subtrahend"]))
    if agg == "sum":
        spec = {"aggregation": "sum", "numerator": kpi["column"]}
        kind = "count"
    elif agg == "official_pct":
        spec = {"aggregation": "mean", "numerator": kpi["column"]}
        kind = "rate"
    elif agg == "literacy_pct":
        spec = {"aggregation": "ratio_of_sums", "numerator": kpi["numerator"],
                "denominator": LITERACY_BASE[kpi["denominator"]], "scale": 100}
        kind = "rate"
    elif agg in SCALES:
        spec = {"aggregation": "ratio_of_sums", "numerator": kpi["numerator"],
                "denominator": kpi["denominator"], "scale": SCALES[agg]}
        kind = "rate"
    else:
        return None
    columns = [c for c in (spec["numerator"], spec.get("denominator")) if c]
    group = "HMIS" if any(c.endswith("_hmis") for c in columns) else "Census"
    return Figure(**common, group=group, kind=kind, spec={"id": kpi["id"], **spec}, columns=columns)


def catalog(df: pd.DataFrame | None, state_df: pd.DataFrame | None = None,
            web_labels: dict[str, str] | None = None, web_kinds: dict[str, str] | None = None,
            web_info: dict | None = None) -> list[Figure]:
    """Every figure the survey has values for, named ones first.

    `df` is the prepared district frame (None when the survey has only
    state-level sources); `state_df` is its dashboard_state rows.
    """
    web_labels, web_kinds, web_info = web_labels or {}, web_kinds or {}, web_info or {}
    filled = set(df.columns[df.notna().any()]) if df is not None else set()
    out: list[Figure] = []
    named_ids = set()
    for kpi in dashboard_kpis.KPIS:
        figure = _named(kpi)
        if figure is None:
            continue
        if figure.difference:
            continue  # added below, once its parts are known
        if all(c in filled for c in figure.columns):
            out.append(figure)
            named_ids.add(figure.id)
    parts = {f.id: f for f in out}
    for kpi in dashboard_kpis.KPIS:
        if kpi["aggregation"] == "difference" and kpi["minuend"] in named_ids and kpi["subtrahend"] in named_ids:
            figure = _named(kpi)
            figure.columns = parts[kpi["minuend"]].columns + parts[kpi["subtrahend"]].columns
            out.append(figure)

    hmis_labels = _hmis_labels()
    numeric: set[str] = set()
    if df is not None:
        for column in sorted(filled):
            if _skip(column) or column in (fr.STATE, fr.DISTRICT):
                continue
            values = pd.to_numeric(df[column], errors="coerce")
            if values.notna().sum() < df[column].notna().sum():
                continue  # text column
            numeric.add(column)
    state_columns: set[str] = set()
    if state_df is not None and not state_df.empty:
        state_columns = {c for c in state_df.columns
                         if figure_kinds.is_table_figure(c) and state_df[c].notna().any()}

    for column in sorted(numeric | state_columns):
        group = group_of(column)
        state_only = column in state_columns and column not in numeric
        table_kind = figure_kinds.kind_of(column)
        if table_kind is not None:
            out.append(_table_figure(table_kind, column, web_labels.get(column), web_kinds.get(column),
                                     web_info.get(column), state_only))
            continue
        kind = web_kinds.get(column) if web_kinds.get(column) in ("count", "rate") else _kind_from_name(column)
        if group == "HMIS":
            label = hmis_labels.get(column[:-len("_hmis")]) or _humanise(column)
        else:
            label = _humanise(column)
        unit = "%" if kind == "rate" and re.search(r"(^|_)(pct|percent|percentage)(_|$)|%", column, re.I) else ""
        spec = None if state_only else {"id": column, "aggregation": "mean" if kind == "rate" else "sum",
                                        "numerator": column}
        out.append(Figure(id=column, label=label, group=group, unit=unit, kind=kind,
                          direction=_direction(column, kind), spec=spec, columns=[column],
                          state_only=state_only, domain=group))
    if df is not None:
        _weigh_hmis_percentages(out, df)
    totals = {c: float(pd.to_numeric(df[c], errors="coerce").sum()) for c in numeric} if df is not None else {}
    out += derived_rates(out, totals)
    _unique_web_labels(out, web_labels)
    return out


def _weigh_hmis_percentages(figures: list[Figure], df: pd.DataFrame) -> None:
    """An HMIS percentage whose two counts this survey has (and that agree with HMIS's own
    figure) becomes total ÷ total for India and states, instead of the average of its
    districts' percentages: e.g. home deliveries 5.37% (true share), not 6.14%. A district
    alone gives HMIS's own figure back. Applies to dashboard cards (KPI-10, -11, …) and
    plain HMIS % columns alike."""
    for f in figures:
        spec = f.spec or {}
        if spec.get("aggregation") != "mean" or not spec.get("numerator"):
            continue
        found = hmis_pct_formulas.formula(spec["numerator"])
        if found is None or not hmis_pct_formulas.verified(df, spec["numerator"]):
            continue
        numerator, denominator, _ = found
        if numerator not in df.columns or denominator not in df.columns:
            continue
        f.spec = {"id": f.id, "aggregation": "ratio_of_sums", "numerator": numerator,
                  "denominator": denominator, "scale": 100}
        f.columns = [numerator, denominator]


def _table_figure(table_kind: figure_kinds.TableKind, column: str, raw_label: str | None,
                  stored_kind: str | None, info, state_only: bool) -> Figure:
    """A Website or uploaded figure, read through the indicator dictionary. Kind: a person's
    choice (Rename) first, then rate words in the name, then the dictionary,
    then what Save stored, then the column name."""
    # The figure's own name decides (its table's name only stands in when the figure's
    # name is technical, which clean_web_label already did): a part of a table never
    # takes on the whole table's meaning, nor its rate words.
    label = clean_web_label(raw_label) if raw_label else _humanise(column[len(table_kind.prefix):])
    concept = dictionary.match(label)
    if info is not None and info.admin_kind and info.kind in ("count", "rate"):
        kind = info.kind
    elif _RATE.search(label):
        kind = "rate"
    elif concept is not None:
        kind = concept.kind
    elif stored_kind in ("count", "rate"):
        kind = stored_kind
    else:
        kind = _kind_from_name(column)
    direction = concept.direction if concept is not None else _direction(column, kind)
    period_type = "rate" if kind == "rate" else (concept.period_type if concept else "running_total")
    # The column and label are joined by a space, so a word may end at a space too
    # ("Coverage percentage" used to be missed).
    unit = "%" if kind == "rate" and re.search(r"(^|[_\s])(pct|percent|percentage)([_\s]|$)|%",
                                               f"{column} {label}", re.I) else ""
    spec = None if state_only else {"id": column, "aggregation": "mean" if kind == "rate" else "sum",
                                    "numerator": column}
    table_id = (info.table_id if table_kind is figure_kinds.WEB_KIND
                else f"{table_kind.key}:{info.table_id}") if info else None
    return Figure(id=column, label=label, group=table_kind.group, unit=unit, kind=kind,
                  direction=direction, spec=spec, columns=[column], state_only=state_only,
                  domain=table_kind.group, concept=concept.id if concept else None,
                  period_type=period_type, period_text=period_text(info, period_type),
                  undated=bool(info and info.undated), table_id=table_id,
                  site=info.site if info else None)


def _web_figure(column: str, raw_label: str | None, stored_kind: str | None, info, state_only: bool) -> Figure:
    return _table_figure(figure_kinds.WEB_KIND, column, raw_label, stored_kind, info, state_only)


def _pairable(num: Figure, den: Figure) -> bool:
    """Same table, or same site with the same kind of total (spec: a rate never mixes
    period types or sources)."""
    if num.group != den.group:
        return False
    if num.table_id is not None and num.table_id == den.table_id:
        return True
    return (num.site is not None and num.site == den.site and num.undated == den.undated
            and num.period_type == den.period_type)


def derived_rates(figures: list[Figure], totals: dict[str, float] | None = None) -> list[Figure]:
    """One rate per dictionary formula per numerator table, wherever both parts exist
    as district-level Website or uploaded figures that may be divided (see `_pairable`).
    `totals` (column -> sum of its values) picks the base: the biggest candidate,
    and a share (x 100) is never built over a base smaller than its part."""
    totals = totals or {}
    web = [f for f in figures if figure_kinds.is_table_group(f.group)
           and not f.state_only and not f.derived and f.concept and f.kind == "count"]
    by_concept: dict[str, list[Figure]] = {}
    for f in web:
        by_concept.setdefault(f.concept, []).append(f)
    out: list[Figure] = []
    for formula in dictionary.FORMULAS:
        for num in by_concept.get(formula.numerator, []):
            dens = [d for d in by_concept.get(formula.denominator, []) if _pairable(num, d)]
            if not dens:
                continue
            # Same table first, then the biggest total (the whole, not one of its parts).
            den = min(dens, key=lambda d: (d.table_id != num.table_id, -totals.get(d.columns[0], 0.0),
                                           len(d.label), d.id))
            part, whole = totals.get(num.columns[0]), totals.get(den.columns[0])
            if formula.scale == 100 and part is not None and whole is not None and whole < part:
                continue  # a share over a smaller base is a mismatch, not a share
            fid = f"rate_{formula.id}__{num.table_id}"
            if any(f.id == fid for f in out):
                continue
            basis = f"; both {num.period_text}" if num.period_text else ""
            out.append(Figure(
                id=fid, label=formula.name, group=num.group, unit=formula.unit, kind="rate",
                direction=formula.direction,
                spec={"id": fid, "aggregation": "ratio_of_sums", "numerator": num.columns[0],
                      "denominator": den.columns[0], "scale": formula.scale},
                columns=[num.columns[0], den.columns[0]], domain=num.domain,
                note=f"{num.label} ÷ {den.label} × {formula.scale:,.0f}{basis}.",
                concept=formula.id, period_type="rate", period_text=num.period_text,
                undated=num.undated, derived=True, table_id=num.table_id, site=num.site))
    return out


def _unique_web_labels(figures: list[Figure], web_labels: dict[str, str]) -> None:
    """Two Website or uploaded figures never share a name: first '<table> · <figure>'; then an
    uploaded figure sharing a Website one's name says so (' (uploaded file)'), so an upload
    never renames a Website figure; then copies of one table get ' (2)', ' (3)' in order."""
    def groups() -> list[list[Figure]]:
        seen: dict[str, list[Figure]] = {}
        for f in figures:
            if figure_kinds.is_table_group(f.group):
                seen.setdefault(f.label.lower(), []).append(f)
        return [same for same in seen.values() if len(same) > 1]

    for same in groups():
        for f in same:
            if f.id in web_labels:
                f.label = _fallback_label(web_labels[f.id])
    for same in groups():
        if len({f.group for f in same}) > 1:
            for f in same:
                if figure_kinds.kind_of_group(f.group) is figure_kinds.UPLOAD_KIND:
                    f.label = f"{f.label} ({figure_kinds.UPLOAD_KIND.group.lower()})"
    for same in groups():
        for n, f in enumerate(same[1:], start=2):
            f.label = f"{f.label} ({n})"


def _from_table(figure: Figure) -> bool:
    """A Website or uploaded figure: one table someone gave us (spec §9: treated alike)."""
    return figure_kinds.is_table_group(figure.group)


def _table_of(figure: Figure) -> str:
    """Which table a figure is from, for "one card per table" (a Website and an uploaded
    table may share a name: their group keeps them apart)."""
    return f"{figure.group}:{figure.label.partition(' · ')[0]}" if _from_table(figure) else figure.id


def default_cards(figures: list[Figure]) -> list[str]:
    """nimbli's six when present, filled with other named figures, then Website and
    uploaded figures (one per table, those with district values first), then anything
    else, up to six. Added KPIs are never picked by default: a person puts one on a
    card in Configure."""
    figures = [f for f in figures if not f.added]
    ids = [f.id for f in figures]
    chosen = [i for i in DEFAULT_CARDS if i in ids]
    tables = set()
    preferences = (lambda f: f.named, lambda f: f.derived,
                   lambda f: _from_table(f) and not f.state_only,
                   _from_table, lambda f: True)
    for pass_no, preference in enumerate(preferences):
        for figure in figures:
            if len(chosen) >= 6:
                return chosen
            one_per_table = pass_no in (2, 3)
            if figure.id in chosen or not preference(figure) or (one_per_table and _table_of(figure) in tables):
                continue
            chosen.append(figure.id)
            tables.add(_table_of(figure))
    return chosen


def default_headline(figures: list[Figure], cards: list[str]) -> str | None:
    by_id = {f.id: f for f in figures}
    figures = [f for f in figures if not f.added]   # opt-in only, like default_cards
    if DEFAULT_HEADLINE in by_id:
        return DEFAULT_HEADLINE
    if not any(f.named for f in figures):
        # Website / uploaded data: a rate with a direction compares places fairly; a raw count doesn't.
        for preferred in (lambda f: f.derived and f.direction != "neutral",
                          lambda f: _from_table(f) and f.kind == "rate" and f.direction != "neutral"
                          and not f.state_only):
            pick = next((f.id for f in figures if preferred(f)), None)
            if pick:
                return pick
    varying = [c for c in cards if c in by_id and not by_id[c].census_only]
    return (varying or cards or [None])[0]
