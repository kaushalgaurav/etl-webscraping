"""Expected answers for the test set, worked out independently of Nima's query view.

Shares only the *definitions* with the dashboard (prepared place names and ids, figure
specs incl. the HMIS percentage formulas). Does every calculation itself with plain
pandas on the merged rows, by the documented rules:

- Census once per district; HMIS one period at a time (the report's previous-year
  columns stand in for an earlier year that wasn't fetched); Website one year.
- A figure combines as its spec says: a count is summed, a rate with a formula is
  total ÷ total over the districts that report both parts, others are averaged.
- Rankings, filters and counts of places leave out values the dashboard never ranks
  (a % over 100, a negative count).
- A live feed's state value is the source's own (dashboard_state), never a sum; its India
  value is the sum of those state values for a count, none for a rate.
- A rate's two parts are added over the districts reporting both (the dashboard's pairing).
"""
from __future__ import annotations

import operator

import pandas as pd

from app.modules.dashboard_report import frame as fr

OPS = {">": operator.gt, ">=": operator.ge, "<": operator.lt, "<=": operator.le}
POPULATION = "total_population_both_sexes_census"


def _num(series: pd.Series) -> pd.Series:
    return pd.to_numeric(series, errors="coerce")


def source_of(column: str) -> str:
    if column.startswith("web_"):
        return "web"
    return "hmis" if column.endswith("_hmis") else "census"


class Reference:
    def __init__(self, df: pd.DataFrame | None, state_df: pd.DataFrame | None, figures: list):
        self.df = df
        self.sdf = state_df if state_df is not None else pd.DataFrame()
        self.figures = {f.id: f for f in figures}

    # ---- rows: one value per district for one column at one time ----
    def _rows(self, column: str, year: str | None, period: str | None) -> pd.DataFrame:
        """[unique_id, state, district, value]: one row per district."""
        empty = pd.DataFrame(columns=["unique_id", "state", "district", "value"])
        if self.df is None:
            return empty
        df = self.df[self.df["unique_id"].notna()]
        kind = source_of(column)
        if kind == "census":
            if column not in df.columns:
                return empty
            rows = df.groupby("unique_id", sort=True)[[fr.STATE, fr.DISTRICT, column]].first().reset_index()
        elif kind == "hmis":
            rows = df[(df.get("report_year_hmis") == year) & (df.get("period_hmis") == period)] \
                if "report_year_hmis" in df.columns else df.iloc[0:0]
            if column not in rows.columns or rows[column].notna().sum() == 0:
                later = df[(df["report_year_hmis"].map(fr.previous_year) == year)
                           & (df["period_hmis"] == period)] if "report_year_hmis" in df.columns else df.iloc[0:0]
                prev = column[:-len("_hmis")] + "_prev_hmis"
                if prev not in later.columns:
                    return empty
                rows = later.rename(columns={column: f"{column}__fetched", prev: column})
            rows = rows[["unique_id", fr.STATE, fr.DISTRICT, column]]
        else:
            if column not in df.columns:
                return empty
            rows = df[(df["year"] == year) & df[column].notna()][["unique_id", fr.STATE, fr.DISTRICT, column]]
        rows = rows.rename(columns={fr.STATE: "state", fr.DISTRICT: "district", column: "value"})
        rows["value"] = _num(rows["value"])
        return rows[rows["value"].notna()].drop_duplicates("unique_id")

    def _paired(self, spec: dict, year, period, state=None, only=None) -> pd.DataFrame:
        """Numerator and denominator side by side, per district reporting both."""
        num = self._rows(spec["numerator"], year, period)
        den = self._rows(spec["denominator"], year, period)[["unique_id", "value"]]
        both = num.merge(den, on="unique_id", suffixes=("_num", "_den"))
        return self._scope(both, state, only)

    @staticmethod
    def _scope(rows: pd.DataFrame, state=None, only=None) -> pd.DataFrame:
        if state is not None:
            rows = rows[rows["state"] == state]
        if only is not None:
            rows = rows[rows["unique_id"].isin(only)]
        return rows

    def _spec(self, figure_id: str) -> dict:
        figure = self.figures[figure_id]
        return figure.spec or {}

    # ---- values ----
    def _has_state_values(self, figure_id: str) -> bool:
        column = self.figures[figure_id].id
        return not self.sdf.empty and column in self.sdf.columns and self.sdf[column].notna().any()

    def _state_value(self, figure_id: str, state: str | None, year: str | None) -> float | None:
        column = self.figures[figure_id].id
        if self.sdf.empty or column not in self.sdf.columns:
            return None
        rows = self.sdf[self.sdf[column].notna()]
        if year is not None:
            rows = rows[rows["year"] == year]
        elif not rows.empty:
            rows = rows[rows["year"] == sorted(rows["year"])[-1]]
        if state is not None:
            rows = rows[rows[fr.STATE] == state]
            return float(_num(rows[column]).iloc[0]) if not rows.empty else None
        if self.figures[figure_id].kind != "count" or rows.empty:
            return None  # an India rate is never a sum of states
        return float(_num(rows[column]).sum())

    def total(self, figure_id: str, *, state: str | None = None, year: str | None = None,
              period: str | None = None, only: set | None = None) -> float | None:
        figure = self.figures.get(figure_id)
        if figure is None:
            return None
        if figure.state_only or (only is None and self._has_state_values(figure_id)):
            # A live feed's own state values; India = their sum for a count (never for a rate)
            return self._state_value(figure_id, state, year)
        spec = self._spec(figure_id)
        if spec.get("aggregation") == "ratio_of_sums":
            # Like the dashboard (explorer pair_on="uid"): both parts over the districts that
            # report both, so a blank numerator doesn't shrink the rate.
            both = self._paired(spec, year, period, state, only)
            den = both["value_den"].sum()
            return float(both["value_num"].sum() / den * float(spec.get("scale") or 1)) if den else None
        rows = self._scope(self._rows(spec.get("numerator", figure_id), year, period), state, only)
        if rows.empty:
            return None
        return float(rows["value"].mean() if spec.get("aggregation") == "mean" else rows["value"].sum())

    def _not_ranked(self, figure_id: str, value: float) -> bool:
        figure = self.figures[figure_id]
        return (figure.unit == "%" and value > 100) or (figure.kind == "count" and value < 0)

    def district_values(self, figure_id: str, *, year=None, period=None, state=None) -> dict[int, tuple]:
        """unique_id -> (district, state, value) per district, flagged values left out."""
        if figure_id not in self.figures:
            return {}
        spec = self._spec(figure_id)
        if spec.get("aggregation") == "ratio_of_sums":
            both = self._paired(spec, year, period, state)
            both = both[both["value_den"] != 0]
            values = both.assign(value=both["value_num"] / both["value_den"] * float(spec.get("scale") or 1))
        else:
            values = self._scope(self._rows(spec.get("numerator", figure_id), year, period), state)
        return {int(float(r.unique_id)): (r.district, r.state, float(r.value)) for r in values.itertuples()
                if not self._not_ranked(figure_id, float(r.value))}

    def by_place(self, figure_id: str, level: str, *, state=None, year=None, period=None) -> dict[str, float]:
        if level == "district":
            values = list(self.district_values(figure_id, year=year, period=period, state=state).values())
            repeated = {d for d in [d for d, _, _ in values] if [x for x, _, _ in values].count(d) > 1}
            # A name two states share ("Aurangabad") is told apart by its state.
            return {(f"{d} ({s})" if d in repeated else d): v for d, s, v in values}
        states = sorted({s for _, s, _ in self.district_values(figure_id, year=year, period=period).values()}
                        | (set(self.sdf[fr.STATE].dropna()) if self.figures[figure_id].state_only
                           and not self.sdf.empty else set()))
        out = {}
        for s in states:
            value = self.total(figure_id, state=s, year=year, period=period)
            if value is not None and not self._not_ranked(figure_id, value):
                out[s] = value
        return out

    def share(self, figure_id: str, state: str, *, year=None, period=None) -> float | None:
        part, whole = (self.total(figure_id, state=state, year=year, period=period),
                       self.total(figure_id, year=year, period=period))
        return part / whole * 100 if part is not None and whole else None

    def count_where(self, figure_id: str, op: str, threshold: float, level: str = "district", *,
                    year=None, period=None, state=None) -> int:
        if level == "district":  # by district id: two Aurangabads are two districts
            values = [v for _, _, v in self.district_values(figure_id, year=year, period=period,
                                                            state=state).values()]
        else:
            values = list(self.by_place(figure_id, level, state=state, year=year, period=period).values())
        return sum(1 for v in values if OPS[op](v, threshold))

    def filtered_value(self, figure_id: str, where_id: str, op: str, threshold: float, *,
                       year=None, period=None) -> float | None:
        """`figure_id` over the districts whose `where_id` passes: a count as the average per
        district, a rate as total ÷ total over those districts."""
        chosen = {uid for uid, (_, _, v) in self.district_values(where_id, year=year, period=period).items()
                  if OPS[op](v, threshold)}
        if not chosen:
            return None
        if self.figures[figure_id].kind == "count":
            values = [v for uid, (_, _, v) in self.district_values(figure_id, year=year, period=period).items()
                      if uid in chosen]
            return sum(values) / len(values) if values else None
        return self.total(figure_id, year=year, period=period, only=chosen)

    def change(self, figure_id: str, state: str | None, year_a: str, year_b: str, period: str) -> tuple:
        return (self.total(figure_id, state=state, year=year_a, period=period),
                self.total(figure_id, state=state, year=year_b, period=period))

    def per_population(self, figure_id: str, state: str | None, *, year: str, per: int = 1000) -> float | None:
        """A Website count per `per` people (Census 2011): a live feed's own state value over the
        state's population, otherwise the districts that have the count over theirs."""
        if state is not None and figure_id in self.figures and self._has_state_values(figure_id):
            value = self._state_value(figure_id, state, year)
            people = self._scope(self._rows(POPULATION, None, None), state)["value"].sum()
            return float(value / people * per) if value is not None and people else None
        counts = self._scope(self._rows(figure_id, year, None), state)
        people = self._rows(POPULATION, None, None)[["unique_id", "value"]]
        both = counts.merge(people, on="unique_id", suffixes=("_num", "_den"))
        den = both["value_den"].sum()
        return float(both["value_num"].sum() / den * per) if den else None
