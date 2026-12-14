"""Loading a survey for reports (also the dashboard's Context) and the /options and
/summary answers. The PDF job lives in `reports.py`."""
from __future__ import annotations

from dataclasses import replace
import re

from sqlalchemy.orm import Session

from app.models import Dataset
from app.modules.dashboard_report import added_kpis
from app.modules.dashboard_report import figures as figs
from app.modules.dashboard_report import frame as fr
from app.modules.dashboard_report import webinfo
from app.modules.upload_warehouse import unmatched as upload_unmatched
from app.modules.web_warehouse import unmatched
from app.modules.dashboard_report.summary import Context, SummaryError, build
from app.modules.live_feeds import state_dashboard
from app.modules.merging import figure_kinds, survey, web_join

INDIA = "All India"


def load_context(db: Session, survey_id: int) -> Context:
    try:
        df = fr.prepare(survey.load_dashboard(db, survey_id))
    except survey.SurveyMergeError:
        df = None
    state_df = state_dashboard.load(db, survey_id)
    if not state_df.empty:
        state_df = state_df.copy()
        state_df[fr.STATE] = state_df["state_name"].map(fr.canonical_state)
        state_df["year"] = state_df["year"].astype(str)
    if df is None and state_df.empty:
        raise SummaryError(f"Survey {survey_id} has no merged data yet. Merge it first (Merge Data).")
    columns = list(df.columns if df is not None else []) + list(state_df.columns)
    labels = web_join.column_labels(db, survey_id, columns)
    kinds = state_dashboard.column_kinds(db, survey_id)
    info = webinfo.table_info(db, survey_id, columns)
    figures = figs.catalog(df, state_df, labels, kinds, info)
    if df is not None:
        figures += added_kpis.figures(db, survey_id, figures, set(df.columns[df.notna().any()]))
    if df is not None:
        slices = relabel_undated(fr.slices(df), figures, has_main=fr.has_hmis(df))
        sources, dims = fr.sources(df), fr.dimensions(df)
        filled = set(df.columns[df.notna().any()])
    else:
        years = sorted(set(state_df["year"].dropna()), key=lambda y: (fr._year_start(y), y))
        slices = [fr.Slice(y, y, y, None, {"year": y}) for y in years]
        sources, dims, filled = [], {}, set()
    merged = (db.query(Dataset.created_at)
              .filter(Dataset.table_name == survey.DASHBOARD_TABLE, Dataset.survey_id == survey_id)
              .order_by(Dataset.created_at.desc()).first())
    merged_at = merged[0].strftime("%d %b %Y") if merged and merged[0] else None
    both = {(u["name"], u.get("state")): u
            for u in unmatched.unmatched_places(db, survey_id) + upload_unmatched.unmatched_places(db, survey_id)}
    return Context(survey_id=survey_id, df=df, state_df=state_df, figures=figures, slices=slices,
                   sources=sources, dims=dims, merged_at=merged_at, filled=filled,
                   unmatched=sorted(both.values(), key=lambda e: (e["name"], e.get("state") or "")))


def relabel_undated(slices: list[fr.Slice], figures: list[figs.Figure], *, has_main: bool) -> list[fr.Slice]:
    """A Website-only survey whose figures all come from sources without a period
    (live feeds read "as published") is labelled by when it was read, never as a
    financial year's value. Keys stay the same (callers store them)."""
    web = [f for f in figures if figure_kinds.is_table_group(f.group) and not f.derived]
    if has_main or not web or not all(f.undated and f.period_text for f in web) or not slices:
        return slices
    day = max(_day(f.period_text) for f in web)
    latest = slices[-1]
    return ([replace(s, label=f"Published during {s.year or s.label}") for s in slices[:-1]]
            + [replace(latest, label=f"Latest published ({day.strftime('%d %b %Y')})")])


def _day(period_text: str):
    from datetime import datetime
    return datetime.strptime(" ".join(period_text.split()[-3:]), "%d %b %Y")


def options(ctx: Context) -> dict:
    cards = figs.default_cards(ctx.figures)
    default = fr.default_slice(ctx.slices)
    return {
        "survey_id": ctx.survey_id,
        "periods": [s.public() for s in reversed(ctx.slices)] or [fr.all_data_slice().public()],
        "default_period": default.key,
        "places": ctx.places(),
        "figures": [f.public() for f in ctx.figures],
        "default_cards": cards,
        "default_headline": figs.default_headline(ctx.figures, cards),
        "max_cards": figs.MAX_CARDS,
    }


def summary(ctx: Context, period: str | None, place: str | None, cards: list[str] | None,
            headline: str | None) -> dict:
    return build(ctx, period, None if place in (None, "", INDIA) else place, cards, headline)


def slug(name: str) -> str:
    text = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
    return text or "place"
