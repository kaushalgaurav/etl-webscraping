"""The KPIs page's survey-own lists: every figure a survey has (`GET /kpi/indicators`) and its
key figures (`GET /kpi/dashboard` → `key_figures`), from any source.

Built on the Dashboard's figure list (`dashboard.context`), its meaning (labels, themes:
person > dictionary > assistant > default) and its own numbers (`suggestions.views`: All India,
or the survey's only state; the default period, else the latest period with a value), so a
figure has the same name and number here as on the Dashboard. No model runs here.
Spec: docs/superpowers/specs/2026-12-17-dynamic-kpis-design.md §5.1-5.2.
"""
from __future__ import annotations

from sqlalchemy.orm import Session

from app.modules.dashboard import context as dashboard_context
from app.modules.dashboard import meaning
from app.modules.dashboard import service as dashboard_service
from app.modules.dashboard_report import added_kpis, fmt
from app.modules.dashboard_report import figures as figs
from app.modules.dashboard_report.figures import Figure, uploaded_file
from app.modules.kpi import suggestions

OTHER_THEME = "Other"
_BASE_WORDS = {"__rpt_pop7_both_census": "Population aged 7 and above",
               "__rpt_pop7_females_census": "Females aged 7 and above",
               "__rpt_pop7_males_census": "Males aged 7 and above"}


def source_text(f: Figure) -> str:
    """Where a figure comes from, in words: Census 2011 | HMIS | Website: <site> | Uploaded file: <name>."""
    if (name := uploaded_file(f.site)) is not None:
        return f"Uploaded file: {name}"
    if f.site:
        return f"Website: {f.site}"
    if f.group == "Census":
        return "Census 2011"
    return f.group


def _column_words(column: str, labels: dict[str, str]) -> str:
    if column in labels:
        return labels[column]
    if column in _BASE_WORDS:
        return _BASE_WORDS[column]
    for suffix in ("_census", "_hmis"):
        column = column.removesuffix(suffix)
    return column.replace("_", " ").strip().capitalize()


def formula_text(f: Figure, labels: dict[str, str], names: dict[str, str]) -> str:
    """How a figure is worked out, in words. `labels`: column -> readable label of the plain
    figure holding it; `names`: figure id -> label (for a difference of two figures)."""
    if f.difference:
        a, b = f.difference
        return f"{names.get(a, a)} − {names.get(b, b)}"
    spec = f.spec or {}
    if not (f.named or f.derived or f.added) or not spec:
        return f"As reported by {source_text(f)}"
    agg = spec.get("aggregation")
    num = _column_words(spec.get("numerator", ""), labels)
    if agg == "ratio_of_sums":
        return added_kpis.formula_words(num, _column_words(spec["denominator"], labels),
                                        int(spec.get("scale") or 1))
    if agg == "mean":
        return f"{num}, as reported (places combined by average)"
    return f"Total of {num}"


def _visible(db: Session, survey_id: int, ctx) -> list[Figure]:
    hidden = set(dashboard_service.load_config(db, survey_id, ctx.figures).get("hidden_figures") or [])
    return [f for f in ctx.figures if f.id not in hidden]


def _definitions(db: Session, survey_id: int) -> dict[str, str]:
    """Added KPIs' written definitions by figure id."""
    return {added_kpis.figure_id(r): r.definition for r in (added_kpis.added_rows(db, survey_id) or [])}


def figure_rows(db: Session, survey_id: int, figures: list[Figure]) -> list[dict]:
    """One row per figure (spec §5.1 fields), in the order given. Raises SummaryError when
    the survey has nothing merged."""
    ctx = dashboard_context.get_context(db, survey_id)
    ms = meaning.load(db, survey_id, ctx.figures)
    names = {f.id: ms[f.id].label for f in ctx.figures}
    labels = {f.columns[0]: names[f.id] for f in ctx.figures
              if len(f.columns) == 1 and not (f.named or f.derived or f.added)}
    definitions = _definitions(db, survey_id)
    found = suggestions.views(ctx, [f for f in figures if not f.difference]) if figures else {}
    rows = []
    for f in figures:
        m = ms[f.id]
        view = found.get(f.id)
        value = view[1] if view else None
        row = {"figure_id": f.id, "key": m.key, "name": m.label, "theme": m.theme or OTHER_THEME,
               "unit": f.unit, "kind": m.kind, "direction": m.direction, "source": source_text(f),
               "formula": formula_text(f, labels, names),
               "meaning": definitions.get(f.id) or (f.note if f.named else None) or None,
               "value": value,
               "value_text": fmt.value(value, f.unit) if value is not None else None,
               "scope_text": suggestions.scope_text(ctx, view[0]) if view else None,
               "available": value is not None}
        if value is None:
            row["reason"] = ("Worked out from two other figures; see them on the Dashboard."
                             if f.difference else "No value in any period of this survey's data.")
        if value is not None and fmt.is_percent(f.unit) and value > 100:
            row["data_quality_flag"] = ("Over 100%: the count and its base come from sources that "
                                        "count differently; treat as an indication, not a share.")
        rows.append(row)
    return rows


def key_figures(db: Session, survey_id: int) -> list[dict]:
    """The Dashboard KPIs tab's rows: the Dashboard's cards (Configure's, else its default
    six), then the other named figures, derived rates and added KPIs, each once; hidden
    figures left out. Raises SummaryError when the survey has nothing merged."""
    ctx = dashboard_context.get_context(db, survey_id)
    config = dashboard_service.load_config(db, survey_id, ctx.figures)
    hidden = set(config.get("hidden_figures") or [])
    visible = [f for f in ctx.figures if f.id not in hidden]
    ids = {f.id for f in visible}
    cards = [c for c in (config.get("cards") or figs.default_cards(visible)) if c in ids][:figs.MAX_CARDS]
    order = list(dict.fromkeys(
        cards + [f.id for f in visible if f.named] + [f.id for f in visible if f.derived]
        + [f.id for f in visible if f.added]))
    by_id = {f.id: f for f in visible}
    return figure_rows(db, survey_id, [by_id[i] for i in order])


def indicators(db: Session, survey_id: int, theme: str | None = None,
               source: str | None = None) -> dict:
    """`GET /kpi/indicators`: every visible figure, by theme. `themes` counts all of them (for
    the filter); `indicators` is filtered by `theme` / `source` (a prefix, e.g. "Website")."""
    ctx = dashboard_context.get_context(db, survey_id)
    rows = figure_rows(db, survey_id, _visible(db, survey_id, ctx))
    themes: dict[str, int] = {}
    for r in rows:
        themes[r["theme"]] = themes.get(r["theme"], 0) + 1
    if theme:
        rows = [r for r in rows if r["theme"].lower() == theme.lower()]
    if source:
        rows = [r for r in rows if r["source"].lower().startswith(source.lower())]
    return {"survey_id": survey_id, "themes": themes, "indicators": rows}
