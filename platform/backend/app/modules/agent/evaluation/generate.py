"""Generate test questions for any survey from its own figures, with expected answers.

Ten question types, filled with the survey's figures, places, years and thresholds
(chosen with a fixed seed, so a run can be repeated); expected answers come from
`reference.Reference`, never from Nima's query view.
"""
from __future__ import annotations

import math
import random
import re

from app.modules.agent.evaluation.reference import POPULATION, Reference, source_of
from app.modules.dashboard_report import frame as fr

TYPES = ["single_value", "place_value", "ranking", "filter", "share", "change", "rate",
         "count_places", "definition", "not_answerable"]
FULL = "MonthUpToMarch"
REL, ABS = 0.005, 0.05
STOP = {"of", "to", "the", "and", "in", "for", "at", "by", "with", "number", "total", "reported", "given"}


def _nice(x: float) -> float:
    """A round threshold near x: 2 significant digits (1 decimal below 10)."""
    if x == 0 or not math.isfinite(x):
        return 0.0
    if abs(x) < 10:
        return round(x, 1)
    digits = 2 - int(math.floor(math.log10(abs(x)))) - 1
    return float(round(x, digits))


def _fmt(x: float) -> str:
    return f"{x:,.0f}" if float(x).is_integer() else f"{x:,.1f}"


class _Generator:
    def __init__(self, ctx, seed: int):
        self.ctx = ctx
        self.rng = random.Random(seed)
        self.ref = Reference(ctx.df, ctx.state_df, ctx.figures)
        self.hmis_year, self.hmis_period = self._hmis_time()
        self.web_year = self._web_year()
        usable = [f for f in ctx.figures if not f.difference and f.spec
                  and not str(f.spec.get("numerator", "")).startswith("__rpt_")]
        self.counts = sorted((f for f in usable if f.kind == "count" and f.spec.get("aggregation") == "sum"
                              and not f.state_only and self._total(f) not in (None, 0)), key=lambda f: f.id)
        self.rates = sorted((f for f in usable if f.kind == "rate" and f.spec.get("aggregation") == "ratio_of_sums"
                             and self._total(f) is not None), key=lambda f: f.id)

    # ---- time ----
    def _hmis_time(self):
        df = self.ctx.df
        if df is None or "report_year_hmis" not in df.columns or df["report_year_hmis"].isna().all():
            return None, None
        year = sorted(df["report_year_hmis"].dropna().unique(), key=lambda y: (fr._year_start(y), y))[-1]
        periods = set(df.loc[df["report_year_hmis"] == year, "period_hmis"].dropna())
        period = FULL if FULL in periods else sorted(periods, key=lambda p: fr.PERIOD_ORDER.index(p)
                                                     if p in fr.PERIOD_ORDER else 99)[-1]
        return year, period

    def _web_year(self):
        df = self.ctx.df
        web = [c for c in (df.columns if df is not None else []) if c.startswith("web_")]
        if not web:
            return None
        years = df.loc[df[web].notna().any(axis=1), "year"].dropna()
        return sorted(years.unique(), key=lambda y: (fr._year_start(y), y))[-1] if len(years) else None

    def time(self, figure) -> dict:
        kinds = {source_of(c) for c in (figure.columns or [figure.id])}
        if "web" in kinds:
            return {"year": self.web_year, "period": None}
        if "hmis" in kinds:
            return {"year": self.hmis_year, "period": self.hmis_period}
        return {"year": None, "period": None}

    def when(self, figure) -> str:
        t = self.time(figure)
        if t["period"]:
            label = fr.PERIOD_LABELS.get(t["period"], t["period"])
            return f" in {t['year']} ({'the full year, April to March' if t['period'] == FULL else label})"
        if t["year"]:
            return f" in {t['year']}"
        return " (Census 2011)"

    def _total(self, figure, **kw):
        return self.ref.total(figure.id, **{**self.time(figure), **kw})

    # ---- helpers ----
    def pick(self, items):
        return self.rng.choice(items) if items else None

    def states(self, figure) -> list[str]:
        return sorted(self.ref.by_place(figure.id, "state", **self.time(figure)))

    def what(self, figure) -> str:
        return f"total {figure.label}" if figure.kind == "count" else figure.label

    def case(self, kind, question, values, *, places=None, ordered=False, rate=False,
             unanswerable=False, keywords=None, figure=None) -> dict:
        return {"type": kind, "question": question, "expect_values": [round(v, 4) for v in values],
                "expect_places": places, "ordered": ordered,
                "tolerance": ABS if rate else REL, "tolerance_kind": "absolute" if rate else "relative",
                "expect_unanswerable": unanswerable, "keywords": keywords or [],
                "figure": figure.id if figure else None}

    def is_rate(self, figure) -> bool:
        return figure.kind == "rate" and figure.unit == "%"

    # ---- question types ----
    def single_value(self):
        f = self.pick(self.counts + self.rates)
        if f is None:
            return None
        return self.case("single_value", f"What is the {self.what(f)} for India{self.when(f)}?",
                         [self._total(f)], rate=self.is_rate(f), figure=f)

    def place_value(self):
        f = self.pick(self.counts + self.rates)
        state = self.pick(self.states(f)) if f else None
        if state is None:
            return None
        return self.case("place_value", f"What is the {self.what(f)} in {state}{self.when(f)}?",
                         [self._total(f, state=state)], rate=self.is_rate(f), figure=f)

    def ranking(self):
        f = self.pick(self.counts + self.rates)
        if f is None:
            return None
        level = self.pick(["district", "state"])
        values = self.ref.by_place(f.id, level, **self.time(f))
        highest = self.pick([True, False])
        ordered = sorted(values.items(), key=lambda kv: kv[1], reverse=highest)
        n = min(3, len(ordered) - 1)   # small surveys: top 2 of 3
        if n < 2 or ordered[n - 1][1] == ordered[n][1]:
            return None  # a tie at the cut: no single right answer
        top = ordered[:n]
        word, plural = ("highest" if highest else "lowest"), ("districts" if level == "district" else "states")
        return self.case("ranking", f"Which {n} {plural} have the {word} {f.label}{self.when(f)}? "
                         "List them in order.", [v for _, v in top], places=[p for p, _ in top],
                         ordered=True, rate=self.is_rate(f), figure=f)

    def _threshold(self, figure):
        values = sorted(v for _, _, v in self.ref.district_values(figure.id, **self.time(figure)).values())
        return _nice(values[len(values) // 2]) if len(values) >= 3 else None

    def filter(self):
        a = self.pick([f for f in self.counts if source_of(f.id) != "web" or self.web_year])
        b = self.pick([f for f in self.counts + self.rates if f is not a])
        if a is None or b is None:
            return None
        threshold = self._threshold(a)
        ta, tb = self.time(a), self.time(b)
        if threshold is None or (ta["year"] and tb["year"] and ta != tb):
            return None
        t = ta if ta["year"] else tb
        value = self.ref.filtered_value(b.id, a.id, ">", threshold, **t)
        if value is None:
            return None
        how = (f"the average {b.label} per district" if b.kind == "count"
               else f"the {b.label} for those districts taken together")
        return self.case("filter", f"Among districts where {a.label}{self.when(a)} is above {_fmt(threshold)}, "
                         f"what is {how}{self.when(b)}?", [value], rate=self.is_rate(b), figure=b)

    def share(self):
        f = self.pick(self.counts)
        state = self.pick(self.states(f)) if f else None
        if state is None:
            return None
        value = self.ref.share(f.id, state, **self.time(f))
        if value is None:
            return None
        return self.case("share", f"What share of India's total {f.label}{self.when(f)} is in {state}? "
                         "Give a percentage.", [value], rate=True, figure=f)

    def change(self):
        if not self.hmis_year:
            return None
        before = fr.previous_year(self.hmis_year)
        options = [f for f in self.counts + self.rates if source_of(f.id) == "hmis"
                   and f.spec.get("aggregation") != "mean"]
        f = self.pick(options)
        state = self.pick(self.states(f)) if f else None
        if state is None:
            return None
        a, b = self.ref.change(f.id, state, before, self.hmis_year, self.hmis_period)
        if a is None or b is None:
            return None
        return self.case("change", f"How did the {self.what(f)} in {state} change between {before} and "
                         f"{self.hmis_year} ({fr.PERIOD_LABELS.get(self.hmis_period, self.hmis_period)})?",
                         [a, b], rate=self.is_rate(f), figure=f)

    def rate(self):
        if not self.web_year or self.ref.total(POPULATION) is None:
            return None
        f = self.pick([c for c in self.counts if source_of(c.id) == "web"])
        state = self.pick(self.states(f)) if f else None
        if state is None:
            return None
        value = self.ref.per_population(f.id, state, year=self.web_year)
        if value is None:
            return None
        return self.case("rate", f"What is {f.label} per 1,000 people in {state} in {self.web_year}, "
                         "using the Census 2011 population of its districts?", [value], figure=f)

    def count_places(self):
        f = self.pick(self.counts + self.rates)
        threshold = self._threshold(f) if f else None
        if threshold is None:
            return None
        op = self.pick([">", "<"])
        n = self.ref.count_where(f.id, op, threshold, "district", **self.time(f))
        word = "above" if op == ">" else "below"
        return self.case("count_places", f"How many districts have {f.label}{self.when(f)} {word} "
                         f"{_fmt(threshold)}?", [float(n)], figure=f)

    def definition(self):
        f = self.pick(self.counts + self.rates)
        if f is None:
            return None
        words = [w for w in re.findall(r"[a-z]{4,}", f.label.lower()) if w not in STOP][:2]
        return self.case("definition", f"What does '{f.label}' measure, and where does it come from?", [],
                         keywords=words, figure=f)

    def not_answerable(self):
        f = self.pick(self.counts)
        year = self.time(f)["year"] if f else None
        if year:
            old = str(int(year[:4]) - 10) + year[4:7] + str(int(year[-4:] if len(year) > 7 else year[-2:]) - 10)
            question = f"What was the total {f.label} in India in {old}?"
        else:
            question = "What is the total number of malaria deaths among tea garden workers in India?"
        return self.case("not_answerable", question, [], unanswerable=True, figure=f)


def cases_from(ctx, per_type: int = 10, seed: int = 1, survey_id: int | None = None) -> list[dict]:
    gen = _Generator(ctx, seed)
    out, seen = [], set()
    for kind in TYPES:
        made, attempts = 0, 0
        while made < per_type and attempts < per_type * 8:
            attempts += 1
            case = getattr(gen, kind)()
            if case is None or case["question"] in seen:
                continue
            seen.add(case["question"])
            made += 1
            sid = survey_id if survey_id is not None else ctx.survey_id
            out.append({"id": f"s{sid}-{kind}-{made}", "survey_id": sid, **case})
    return out


def cases(db, survey_id: int, per_type: int = 10, seed: int = 1) -> list[dict]:
    from app.modules.dashboard_report.service import load_context
    return cases_from(load_context(db, survey_id), per_type, seed, survey_id)
