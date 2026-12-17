"""Nima's view of one survey: four small tables and a catalogue, built so the known traps
can't happen in a query.

Built from the dashboard's prepared survey (`dashboard_report.summary.Context`), so
places, figures, the literacy base (people aged 7+) and the true HMIS percentage
formulas are the dashboard's:

  places         one row per district: Census 2011 figures (once), Census rates
  hmis           one row per district × HMIS period; the report's own previous-year
                 columns become rows of the earlier year (`from_previous_columns`),
                 unless that year was fetched
  web            one row per district × year: Website figures
  state_figures  live feeds' own state values (never sums of districts)
  figures        the catalogue: every figure, its table and column, and how to combine
                 it across places (`combine`)

A value the dashboard never ranks (a % over 100, a negative count) stays in totals and is
marked in `<figure>_flag`.
"""
from __future__ import annotations

import threading
from collections import OrderedDict
from dataclasses import dataclass, field

import pandas as pd
from sqlalchemy.orm import Session

from app.constants import hmis_pct_formulas
from app.modules.agent.query import breaks, hygiene, naming, shares as shares_mod
from app.modules.dashboard_report import frame as fr
from app.modules.dashboard_report.summary import Context, definition
from app.modules.merging import figure_kinds
from app.modules.merging.figure_kinds import UPLOAD_KIND, WEB_KIND

PLACE_COLUMNS = ["state", "district", "district_id"]
TABLE_FIGURE_TABLES = tuple(k.view_table for k in figure_kinds.KINDS)
BASE = {"places": PLACE_COLUMNS, "hmis": PLACE_COLUMNS + ["year", "period", "from_previous_columns"],
        "web": PLACE_COLUMNS + ["year"], "uploads": PLACE_COLUMNS + ["year"]}
PREPARED_LABELS = {"__rpt_pop7_both_census": "Population aged 7 and above",
                   "__rpt_pop7_females_census": "Females aged 7 and above",
                   "__rpt_pop7_males_census": "Males aged 7 and above"}
CENSUS_SUM = "sum over places (Census, once per district)"
AVERAGE_ONLY = "average of districts only (no true total)"
STATE_VALUES = "source's own state values: state_figures"
LIVE_VALUES = (STATE_VALUES + " (a state's or India's total is the states' own values, counts only; "
               "never a sum of districts); web holds its districts")
OVER_100, NEGATIVE = "over_100", "negative"
# Place codes a source carries as numbers (Census `state_census` = 10): never figures.
PLACE_CODES = {"state", "district", "sub_district", "town_village", "level", "tru", "urbrur"}


def _place_code(column: str) -> bool:
    for suffix in ("_census", "_hmis"):
        if column.endswith(suffix):
            return column[:-len(suffix)] in PLACE_CODES
    return False


@dataclass
class ViewFigure:
    name: str            # the column in `table`
    table: str
    column: str          # the merged data's column id the values come from
    label: str
    unit: str
    kind: str            # count | rate
    combine: str         # how to combine across places
    source: str          # Census | HMIS | Website | Other
    years: list[str]
    definition: str
    flag_column: str | None = None
    caution: str | None = None  # a year-to-year jump that is a recording change (query/breaks.py)


@dataclass
class SurveyView:
    survey_id: int
    tables: dict[str, pd.DataFrame]
    figures: list[ViewFigure]
    hmis_periods: dict[str, list[str]] = field(default_factory=dict)
    live_state_figures: set[str] = field(default_factory=set)


def _table_of(columns: list[str]) -> str:
    for c in columns:
        kind = figure_kinds.kind_of(c)
        if kind is not None:
            return kind.view_table
    if any(c.endswith("_hmis") for c in columns):
        return "hmis"
    return "places"


def _numeric(series: pd.Series) -> pd.Series:
    return pd.to_numeric(series, errors="coerce")


def _scale_text(scale) -> str:
    scale = float(scale or 1)
    return str(int(scale)) if scale.is_integer() else f"{scale:g}"


class _Builder:
    def __init__(self, ctx: Context):
        self.ctx = ctx
        self.df = ctx.df
        self.figures = [f for f in ctx.figures if not f.difference]
        self.by_id = {f.id: f for f in ctx.figures}
        self.raw: dict[str, dict[str, str]] = {"places": {}, "hmis": {}, "web": {}, "uploads": {}}   # table -> id -> label
        self.computed: dict[str, tuple[str, str, str, float]] = {}  # figure id -> (table, num, den, scale)
        self.alias: dict[str, str] = {}   # figure id -> column id it reads
        # rate column id -> (table, numerator, denominator, scale): its parts are kept as
        # `<rate>_num` / `<rate>_den`, filled only where a district reports both (the
        # dashboard's pairing), so SUM(_num) / SUM(_den) equals the dashboard's value
        self.pairs: dict[str, tuple[str, str, str, float]] = {}
        self.state_ids: list[str] = []

    # ---- which columns go where ----
    def _add_raw(self, column: str, label: str | None = None) -> None:
        if column.startswith("__rpt_") and column.endswith("_num_hmis"):
            return  # a two-count numerator: its parts are columns, the sum is written out
        if _place_code(column):
            return
        table = _table_of([column])
        if column not in self.raw[table]:
            figure = self.by_id.get(column)
            self.raw[table][column] = label or (figure.label if figure else None) \
                or PREPARED_LABELS.get(column) or column

    def plan(self) -> None:
        ratio_targets: dict[tuple, str] = {}
        for f in self.figures:
            spec = f.spec or {}
            if _place_code(f.id):
                continue
            if f.state_only or not spec:
                if f.state_only:
                    self.state_ids.append(f.id)
                continue
            if spec.get("aggregation") in ("sum", "mean") and spec.get("numerator") == f.id:
                self._add_raw(f.id, f.label)
            if spec.get("aggregation") == "ratio_of_sums":
                for part in (spec["numerator"], spec["denominator"]):
                    if part.startswith("__rpt_") and part.endswith("_num_hmis"):
                        for p in hmis_pct_formulas.formula(f.id)[2] if hmis_pct_formulas.formula(f.id) \
                                else ():
                            self._add_raw(p)
                    else:
                        self._add_raw(part)
                if f.id.endswith(("_hmis", "_census")) or figure_kinds.is_table_figure(f.id):
                    self._add_raw(f.id, f.label)   # the source's own per-district value
                    ratio_targets[(spec["numerator"], spec["denominator"], spec.get("scale"))] = f.id
                    self.pairs[f.id] = (_table_of([f.id]), spec["numerator"], spec["denominator"],
                                        float(spec.get("scale") or 1))
        for f in self.figures:
            spec = f.spec or {}
            if f.state_only or not spec or _place_code(f.id) \
                    or f.id in self.raw[_table_of(f.columns or [f.id])]:
                continue
            if spec.get("aggregation") in ("sum", "mean"):
                self.alias[f.id] = spec["numerator"]
                self._add_raw(spec["numerator"])
            elif spec.get("aggregation") == "ratio_of_sums":
                key = (spec["numerator"], spec["denominator"], spec.get("scale"))
                if key in ratio_targets:
                    self.alias[f.id] = ratio_targets[key]
                else:
                    self.computed[f.id] = (_table_of(f.columns), spec["numerator"], spec["denominator"],
                                           float(spec.get("scale") or 1))
                    self.pairs[f.id] = self.computed[f.id]

    def names(self) -> dict[str, str]:
        labels: dict[str, str] = {}
        for table in ("places", "hmis", *TABLE_FIGURE_TABLES):
            labels.update(dict(sorted(self.raw[table].items())))
        labels.update({fid: self.by_id[fid].label for fid in sorted(self.computed)})
        labels.update({fid: self.by_id[fid].label for fid in sorted(self.state_ids)})
        reserved = {c for cols in BASE.values() for c in cols} | {"figure", "value"}
        return naming.column_names(labels, reserved)

    # ---- tables ----
    def places(self) -> pd.DataFrame:
        # unique_id is a number on one database and text ("101.0") on another (dashboard_master's
        # columns follow its first merge's data), so it becomes a number before grouping:
        # otherwise "101" and "101.0" are two places and int("101.0") fails (production, 2026-12-09).
        ids = _numeric(self.df["unique_id"])
        df = self.df[ids.notna()]
        columns = [c for c in self.raw["places"] if c in df.columns]
        grouped = df.groupby(ids[ids.notna()].astype("int64").rename("district_id"), sort=True)
        out = grouped[[fr.STATE, fr.DISTRICT] + columns].first().reset_index()
        out = out.rename(columns={fr.STATE: "state", fr.DISTRICT: "district"})
        for c in columns:
            out[c] = _numeric(out[c])
        return out

    def _with_previous_rows(self, fetched: pd.DataFrame, needed: list[str]) -> pd.DataFrame:
        columns = {k: fetched[k] for k in ("unique_id", fr.STATE, fr.DISTRICT, "period_hmis")}
        columns["report_year_hmis"] = fetched["report_year_hmis"].map(fr.previous_year)
        found = False
        for c in needed:
            source = c[:-len("_hmis")] + "_prev_hmis"
            if c.endswith("_hmis") and source in fetched.columns:
                columns[c] = _numeric(fetched[source])
                found = True
            else:
                columns[c] = pd.Series(float("nan"), index=fetched.index)
        prev = pd.DataFrame(columns)
        if not found:
            return fetched.assign(from_previous_columns=False)
        prev = prev[prev[needed].notna().any(axis=1) & prev["report_year_hmis"].notna()]
        have = set(zip(fetched["unique_id"], fetched["report_year_hmis"], fetched["period_hmis"]))
        keep = [(u, y, p) not in have for u, y, p in
                zip(prev["unique_id"], prev["report_year_hmis"], prev["period_hmis"])]
        return pd.concat([fetched.assign(from_previous_columns=False),
                          prev[keep].assign(from_previous_columns=True)], ignore_index=True)

    def _computed_columns(self, table: str) -> dict[str, tuple[str, str, float]]:
        return {fid: (num, den, scale) for fid, (t, num, den, scale) in self.computed.items() if t == table}

    def _pair_columns(self, table: str) -> dict[str, tuple[str, str, float]]:
        return {fid: (num, den, scale) for fid, (t, num, den, scale) in self.pairs.items() if t == table}

    @staticmethod
    def add_pairs(frame: pd.DataFrame, pairs: dict[str, tuple[str, str, float]]) -> pd.DataFrame:
        """`<rate>__num` / `<rate>__den`: the parts, only where both are reported."""
        extra = {}
        for fid, (num, den, _) in pairs.items():
            n = _numeric(frame[num]) if num in frame.columns else pd.Series(float("nan"), index=frame.index)
            d = _numeric(frame[den]) if den in frame.columns else pd.Series(float("nan"), index=frame.index)
            both = n.notna() & d.notna()
            extra[f"{fid}__num"], extra[f"{fid}__den"] = n.where(both), d.where(both)
        return pd.concat([frame, pd.DataFrame(extra, index=frame.index)], axis=1) if extra else frame

    def _join_census(self, frame: pd.DataFrame, places: pd.DataFrame | None, columns: list[str]) -> pd.DataFrame:
        census = [c for c in columns if _table_of([c]) == "places" and c not in frame.columns]
        if census and places is not None:
            lookup = places.set_index("district_id")
            for c in census:
                frame[c] = frame["unique_id"].map(lookup[c]) if c in lookup.columns else float("nan")
        return frame

    def hmis(self, places: pd.DataFrame | None) -> pd.DataFrame | None:
        raw = list(self.raw["hmis"])
        if not raw or "report_year_hmis" not in self.df.columns:
            return None
        computed = self._computed_columns("hmis")
        pairs = self._pair_columns("hmis")
        needed = list(dict.fromkeys(raw + [c for _, (n, d, _) in list(computed.items()) + list(pairs.items())
                                           for c in (n, d) if c.endswith("_hmis")]))
        rows = self.df[self.df["report_year_hmis"].notna()]
        values = {c: _numeric(rows[c]) if c in rows.columns else pd.Series(float("nan"), index=rows.index)
                  for c in needed}
        values.update({c[:-len("_hmis")] + "_prev_hmis": rows[c[:-len("_hmis")] + "_prev_hmis"]
                       for c in needed if c[:-len("_hmis")] + "_prev_hmis" in rows.columns})
        fetched = pd.concat([rows[["unique_id", fr.STATE, fr.DISTRICT, "report_year_hmis", "period_hmis"]],
                             pd.DataFrame(values, index=rows.index)], axis=1)
        frame = self._with_previous_rows(fetched, needed)
        frame = self._join_census(frame, places, [c for _, (n, d, _) in list(computed.items())
                                                  + list(pairs.items()) for c in (n, d)])
        for fid, (num, den, scale) in computed.items():
            frame[fid] = _numeric(frame[num]) / _numeric(frame[den]).where(_numeric(frame[den]) != 0) * scale
        frame = self.add_pairs(frame, pairs)
        frame["period"] = frame["period_hmis"].map(lambda p: fr.PERIOD_LABELS.get(p, p))
        frame = frame.rename(columns={"unique_id": "district_id", fr.STATE: "state", fr.DISTRICT: "district",
                                      "report_year_hmis": "year"})
        frame["district_id"] = _numeric(frame["district_id"]).astype("Int64")
        return frame[BASE["hmis"] + raw + list(computed) + [f"{fid}__{p}" for fid in pairs for p in ("num", "den")]]

    def _table_frame(self, kind: figure_kinds.TableKind, places: pd.DataFrame | None) -> pd.DataFrame | None:
        table_name = kind.view_table
        raw = list(self.raw[table_name])
        if not raw or "year" not in self.df.columns:
            return None
        computed = self._computed_columns(table_name)
        pairs = self._pair_columns(table_name)
        present = [c for c in raw if c in self.df.columns]
        rows = self.df[self.df["year"].notna() & self.df[present].notna().any(axis=1)] if present \
            else self.df.iloc[0:0]
        wanted = list(dict.fromkeys(raw + [c for _, (n, d, _) in list(computed.items()) + list(pairs.items())
                                           for c in (n, d) if figure_kinds.kind_of(c) is kind]))
        frame = pd.concat([rows[["unique_id", fr.STATE, fr.DISTRICT, "year"]],
                           pd.DataFrame({c: _numeric(rows[c]) if c in rows.columns
                                         else pd.Series(float("nan"), index=rows.index)
                                         for c in wanted}, index=rows.index)], axis=1)
        # The merge repeats a table's value on every HMIS period row of its district and year:
        # one row per district per year, or a sum counts it once per period.
        frame = frame.groupby(["unique_id", "year"], as_index=False, dropna=False, sort=False).first()
        frame = self._join_census(frame, places, [c for _, (n, d, _) in list(computed.items())
                                                  + list(pairs.items()) for c in (n, d)])
        for fid, (num, den, scale) in computed.items():
            frame[fid] = _numeric(frame[num]) / _numeric(frame[den]).where(_numeric(frame[den]) != 0) * scale
        frame = self.add_pairs(frame, pairs)
        frame = frame.rename(columns={"unique_id": "district_id", fr.STATE: "state", fr.DISTRICT: "district"})
        frame["district_id"] = _numeric(frame["district_id"]).astype("Int64")
        return frame[BASE[table_name] + raw + list(computed)
                     + [f"{fid}__{p}" for fid in pairs for p in ("num", "den")]]

    def web(self, places: pd.DataFrame | None) -> pd.DataFrame | None:
        return self._table_frame(WEB_KIND, places)

    def uploads(self, places: pd.DataFrame | None) -> pd.DataFrame | None:
        return self._table_frame(UPLOAD_KIND, places)

    def state_figures(self, names: dict[str, str]) -> tuple[pd.DataFrame, set[str]]:
        sdf = self.ctx.state_df
        columns = [c for c in sdf.columns if c.startswith("web_") and sdf[c].notna().any()] \
            if sdf is not None and not sdf.empty else []
        if not columns:
            return pd.DataFrame(columns=["state", "year", "figure", "kind", "unit", "value"]), set()
        state = fr.STATE if fr.STATE in sdf.columns else "state_name"
        long = sdf[[state, "year"] + columns].melt(id_vars=[state, "year"], var_name="column", value_name="value")
        long = long[long["value"].notna()]
        long["figure"] = long["column"].map(lambda c: names.get(c, c))
        long["kind"] = long["column"].map(lambda c: getattr(self.by_id.get(c), "kind", None) or "count")
        long["unit"] = long["column"].map(lambda c: getattr(self.by_id.get(c), "unit", None) or "")
        long = long.rename(columns={state: "state"})
        long["value"] = _numeric(long["value"])
        out = long[["state", "year", "figure", "kind", "unit", "value"]].reset_index(drop=True)
        return out, set(out["figure"])

    # ---- catalogue ----
    def combine(self, f, table: str, column: str, names: dict[str, str], live: set[str]) -> str:
        spec = f.spec or {}
        if f.state_only:
            return STATE_VALUES
        if column in live:
            return LIVE_VALUES
        if spec.get("aggregation") == "ratio_of_sums" and column in self.pairs:
            name = names[column]
            return f"SUM({name}_num) / SUM({name}_den) * {_scale_text(self.pairs[column][3])}"
        if spec.get("aggregation") == "mean":
            return AVERAGE_ONLY
        return CENSUS_SUM if table == "places" else "sum"


def _flag(values: pd.Series, unit: str, kind: str) -> pd.Series:
    flags = pd.Series([None] * len(values), index=values.index, dtype="object")
    numbers = _numeric(values)
    if unit == "%":
        flags[numbers > 100] = OVER_100
    if kind == "count":
        flags[numbers < 0] = NEGATIVE
    return flags


def _without_repeats(figures: list[ViewFigure], tables: dict[str, pd.DataFrame],
                     live: set[str]) -> tuple[list[ViewFigure], set[str]]:
    """One figure per set of identical values (query/hygiene.py): the repeats leave the
    catalogue, and their columns (or state rows) leave the tables, unless the kept one reads them."""
    drop = hygiene.duplicates(figures, tables)
    if not drop:
        return figures, live
    kept = [f for i, f in enumerate(figures) if i not in drop]
    still_read = {(f.table, f.name) for f in kept}
    for i in drop:
        f = figures[i]
        if (f.table, f.name) in still_read:
            continue
        if f.table == "state_figures":
            frame = tables["state_figures"]
            tables["state_figures"] = frame[frame["figure"] != f.name].reset_index(drop=True)
            live = live - {f.name}
        else:
            tables[f.table] = tables[f.table].drop(
                columns=[c for c in (f.name, f"{f.name}_num", f"{f.name}_den", f"{f.name}_flag")
                         if c in tables[f.table].columns])
    return kept, live


_BASE_STOP = {"total", "number", "no", "of", "reported", "the", "a", "an"}


def _words(text: str) -> frozenset:
    import re
    return frozenset(re.findall(r"[a-z0-9]+", text.lower())) - _BASE_STOP


def _totals_through_bases(figures: list[ViewFigure], tables: dict[str, pd.DataFrame]) -> None:
    """A % with no published total whose label names its base ("% Deaths due to Asphyxia to
    Total Reported Infant Deaths") gets parts when exactly one count figure is that base: each
    district's % × its base, added up, gives the true national share (11.3%, not the 9.31% average of
    districts, 2026-12-09). The base is never guessed: the words after the last " to " must equal
    one count figure's label words."""
    frame = tables.get("hmis")
    if frame is None:
        return
    counts: dict[frozenset, set[str]] = {}
    for f in figures:
        if f.table == "hmis" and f.kind == "count" and f.name in frame.columns:
            counts.setdefault(_words(f.label), set()).add(f.name)
    extra = {}
    for f in figures:
        if f.table != "hmis" or f.combine != AVERAGE_ONLY or f.unit != "%" or " to " not in f.label.lower():
            continue
        base_words = _words(f.label.lower().rsplit(" to ", 1)[1])
        bases = counts.get(base_words, set())
        if not base_words or len(bases) != 1:
            continue
        base = next(iter(bases))
        share, size = _numeric(frame[f.name]), _numeric(frame[base])
        both = share.notna() & size.notna()
        extra[f"{f.name}_num"] = (share / 100 * size).where(both)
        extra[f"{f.name}_den"] = size.where(both)
        f.combine = f"SUM({f.name}_num) / SUM({f.name}_den) * 100"
        f.definition = (f"{f.definition} A state's or India's value: each district's % × its {base} "
                        "(the base), added up, ÷ the bases added up.").strip()
    if extra:
        tables["hmis"] = pd.concat([frame, pd.DataFrame(extra, index=frame.index)], axis=1)


def build_view(ctx: Context, web_groups: dict[str, tuple[str, str]] | None = None) -> SurveyView:
    """`web_groups`: Website column id -> (its table's title, its field name), for cards sent as
    two counts (`shares`)."""
    b = _Builder(ctx)
    tables: dict[str, pd.DataFrame] = {}
    if ctx.df is not None:
        b.plan()
    names = b.names() if ctx.df is not None else naming.column_names(
        {f.id: f.label for f in ctx.figures if f.state_only})
    places = hmis = web = uploads = None
    if ctx.df is not None:
        places = b.places()
        hmis, web, uploads = b.hmis(places), b.web(places), b.uploads(places)
        for fid, (table, num, den, scale) in b.computed.items():
            if table == "places":
                places[fid] = _numeric(places[num]) / _numeric(places[den]).where(_numeric(places[den]) != 0) \
                    * scale
        places = b.add_pairs(places, b._pair_columns("places"))
    state_df, live = b.state_figures(names)
    sdf = ctx.state_df
    live_ids = {c for c in (sdf.columns if sdf is not None and not sdf.empty else [])
                if c.startswith("web_") and sdf[c].notna().any()}

    # the catalogue (built before renaming: it needs the original ids)
    figures: list[ViewFigure] = []
    frames = {"places": places, "hmis": hmis, "web": web, "uploads": uploads}
    flag_columns: dict[str, str] = {}
    for f in ctx.figures:
        if f.difference:
            continue
        if f.state_only:
            table, column = "state_figures", f.id
            years = sorted(set(state_df.loc[state_df["figure"] == names.get(f.id), "year"]))
        else:
            column = b.alias.get(f.id, f.id)
            table = b.computed[f.id][0] if f.id in b.computed else _table_of([column])
            frame = frames.get(table)
            if frame is None or column not in frame.columns:
                continue
            year_col = "year" if "year" in frame.columns else None
            years = sorted(set(frame.loc[frame[column].notna(), year_col].dropna())) if year_col else ["2011"]
            if table in ("hmis", *TABLE_FIGURE_TABLES) and column not in flag_columns:
                flags = _flag(frame[column], f.unit, f.kind)
                if flags.notna().any():
                    flag_name = f"{names[column]}_flag"
                    frame[flag_name] = flags
                    flag_columns[column] = flag_name
        figures.append(ViewFigure(name=names.get(column, names.get(f.id, f.id)), table=table, column=column,
                                  label=f.label, unit=f.unit or "", kind=f.kind,
                                  combine=b.combine(f, table, column, names, live_ids), source=f.group,
                                  years=[str(y) for y in years], definition=definition(f),
                                  flag_column=flag_columns.get(column)))

    paired = {f"{fid}__{p}": f"{names[fid]}_{p}" for fid in b.pairs if fid in names for p in ("num", "den")}
    for table, frame in frames.items():
        if frame is not None:
            tables[table] = frame.rename(columns={c: paired.get(c, names.get(c, c)) for c in frame.columns})
    found = shares_mod.find(web_groups, sdf, fr.STATE if sdf is not None and fr.STATE in sdf.columns
                            else "state_name")
    for share in found:
        name = _free_name(naming.column_names({"x": share.title}).get("x", "share"), figures)
        rows = share.rows.assign(figure=name, kind="rate", unit="%")
        state_df = pd.concat([state_df, rows[["state", "year", "figure", "kind", "unit", "value"]]],
                             ignore_index=True)
        figures.append(ViewFigure(name=name, table="state_figures", column=f"share:{share.part}", label=share.title,
                                  unit="%", kind="rate", combine=STATE_VALUES, source="Website",
                                  years=sorted({str(y) for y in share.rows["year"]}),
                                  definition=shares_mod.definition(share, web_groups[share.part][1])))
        for f in figures:
            if f.column == share.base:
                f.label = shares_mod.base_label(share)
    if ctx.df is not None or not state_df.empty:
        tables["state_figures"] = state_df
    figures, live = _without_repeats(figures, tables, live)
    _totals_through_bases(figures, tables)
    for f in figures:
        notes = [hygiene.name_caution(f, tables), hygiene.coverage_caution(f, tables)]
        if f.table in ("hmis", *TABLE_FIGURE_TABLES):
            notes.append(breaks.year_jump(tables[f.table], f.name, kind=f.kind, unit=f.unit,
                                          average_only=f.combine == AVERAGE_ONLY))
        f.caution = " ".join(n for n in notes if n) or None
    for share in found:  # what the base and the % are, not "a % holding counts"
        for f in figures:
            if f.column == share.base:
                f.caution = shares_mod.base_caution(share)
            elif f.column == f"share:{share.part}":
                f.caution = shares_mod.caution(share)
    tables["figures"] = pd.DataFrame([{
        "name": f.name, "table": f.table, "label": f.label, "unit": f.unit, "kind": f.kind,
        "combine": f.combine, "source": f.source, "years": ", ".join(f.years),
        "definition": f.definition, "caution": f.caution} for f in figures],
        columns=["name", "table", "label", "unit", "kind", "combine", "source", "years", "definition", "caution"])

    periods: dict[str, list[str]] = {}
    if hmis is not None:
        order = {fr.PERIOD_LABELS.get(p, p): i for i, p in enumerate(fr.PERIOD_ORDER)}
        for year, group in hmis.groupby("year"):  # fetched years and the previous-column ones
            periods[str(year)] = sorted(set(group["period"].dropna()), key=lambda p: (order.get(p, 99), p))
    return SurveyView(survey_id=ctx.survey_id, tables=tables, figures=figures, hmis_periods=periods,
                      live_state_figures=live)


SIZE = 4
_cache: OrderedDict[tuple, SurveyView] = OrderedDict()
_lock = threading.Lock()


def _free_name(name: str, figures: list) -> str:
    taken = {f.name for f in figures}
    return name if name not in taken else next(f"{name}_{i}" for i in range(2, 99) if f"{name}_{i}" not in taken)


def _web_groups(db: Session, survey_id: int) -> dict[str, tuple[str, str]]:
    """Website column id -> (its table's title, its field's name), from the saved tables."""
    from app.models import WebTable
    from app.modules.dashboard import meaning
    try:
        fields = meaning.web_fields(db, survey_id)
        keys = {v.split(":", 1)[0] for v in fields.values() if ":" in v}
        tables = {t.key: t for t in db.query(WebTable).filter(WebTable.external_id.in_(keys))} if keys else {}
    except Exception:  # the view must still build without it
        db.rollback()
        return {}
    out = {}
    for column, value in fields.items():
        key, _, fld = value.partition(":")
        table = tables.get(key)
        if table is None:
            continue
        meta = (table.indicator_meta or {}).get(fld)
        name = meta.get("name") if isinstance(meta, dict) and meta.get("name") else fld
        out[column] = (table.name, name)
    return out


def get_view(db: Session, survey_id: int) -> SurveyView:
    """The survey's view, rebuilt when it is merged again (cached like the dashboard)."""
    from app.modules.dashboard import context as dashboard_context
    key = dashboard_context.cache_key(db, survey_id)
    with _lock:
        if key in _cache:
            _cache.move_to_end(key)
            return _cache[key]
    view = build_view(dashboard_context.get_context(db, survey_id), web_groups=_web_groups(db, survey_id))
    with _lock:
        for old in [k for k in _cache if k[0] == survey_id]:
            del _cache[old]
        _cache[key] = view
        while len(_cache) > SIZE:
            _cache.popitem(last=False)
    return view
