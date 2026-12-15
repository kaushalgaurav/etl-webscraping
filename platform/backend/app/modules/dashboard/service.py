"""What the /dashboards endpoints do. No model is called here: AI suggestions are
prepared after a merge (job `dashboard_prepare`) and read from dash_figure_meta."""
from __future__ import annotations

import csv
import hashlib
import io
import json
import math
from datetime import datetime

from sqlalchemy.exc import OperationalError, ProgrammingError
from sqlalchemy.orm import Session

from app.constants import district_crosswalk
from app.core.log import get_logger
from app.models import DashPrepareRun
from app.modules.dashboard import config as cfg
from app.modules.dashboard import filters as filter_options
from app.modules.dashboard import findings as fd
from app.modules.dashboard import insights as ins
from app.modules.dashboard import meaning, rules, stats, trust
from app.modules.dashboard.cards import build_cards
from app.modules.dashboard.charts import APEXCHARTS_VERSION
from app.modules.dashboard.charts.map import LEAFLET_VERSION
from app.modules.dashboard.context import get_context, latest_merge
from app.modules.dashboard.scope import FilterError, Filters, Scope, resolve
from app.modules.dashboard_report import figures as figs
from app.modules.dashboard_report import frame as fr
from app.modules.dashboard_report import geo
from app.modules.dashboard_report import languages as report_languages
from app.modules.dashboard_report.summary import IST, Context, ScopeValues, scope_values

log = get_logger(__name__)
SECTIONS = ("findings", "cards", "act", "explore", "ahead", "notes")
OPT_IN = ("insights",)
MAX_CANDIDATES = 40
TOP_FINDINGS = 5


class PanelError(ValueError):
    """An unknown panel key or chart type (422)."""


# --- configuration ---------------------------------------------------------------

def load_config(db: Session, survey_id: int, figures: list[figs.Figure]) -> dict:
    """The survey's dashboard config in figure ids (dash_config stores stable keys)."""
    _, to_id = cfg.key_maps(db, survey_id, figures)
    return cfg.for_view(cfg.load(db, survey_id), to_id)


def arrange(panels: list[dict], config: dict) -> list[dict]:
    """Hidden panels dropped, pinned panels first (order otherwise kept)."""
    settings = config.get("panels") or {}
    shown = [p for p in panels if not (settings.get(p["key"]) or {}).get("hidden")]
    return sorted(shown, key=lambda p: not (settings.get(p["key"]) or {}).get("pinned"))


def get_config(db: Session, survey_id: int) -> dict:
    ctx = get_context(db, survey_id)
    return cfg.public(db, survey_id, ctx.figures)


def patch_config(db: Session, survey_id: int, patch: dict) -> dict:
    """Raises cfg.ConfigConflict (409) or cfg.ConfigError (422)."""
    ctx = get_context(db, survey_id)
    body = {k: v for k, v in patch.items() if k not in ("based_on_version", "updated_by")}
    cfg.save(db, survey_id, body, int(patch.get("based_on_version") or 0), patch.get("updated_by"),
             ctx.figures)
    return cfg.public(db, survey_id, ctx.figures)


def chart_overrides(config: dict) -> dict[str, str]:
    return {k: v["chart"] for k, v in (config.get("panels") or {}).items() if (v or {}).get("chart")}


# --- shared steps --------------------------------------------------------------------

def filters(db: Session, survey_id: int, flt: Filters) -> dict:
    """Raises SummaryError (nothing merged) or FilterError (unknown filter)."""
    ctx = get_context(db, survey_id)
    ms = meaning.load(db, survey_id, ctx.figures)
    shown = _visible(ctx, load_config(db, survey_id, ctx.figures))
    out = filter_options.options(ctx, flt, themes=meaning.themes(ms), figures=shown,
                                 labels={f.id: ms[f.id].label for f in shown})
    out["languages"] = report_languages.public()
    return out


def _visible(ctx: Context, config: dict) -> list[figs.Figure]:
    hidden = set(config.get("hidden_figures") or [])
    return [f for f in ctx.figures if f.id not in hidden]


def _cards_and_headline(figures: list[figs.Figure], config: dict,
                        meanings: dict[str, meaning.Meaning] | None = None,
                        theme: str | None = None) -> tuple[list[str], str | None]:
    """Configure's (or the default) cards and headline. With a theme, only that
    theme's figures: the chosen cards inside it, else the default rule run on them."""
    if theme is not None:
        themed = [f for f in figures if meanings is not None and _theme_ok(meanings[f.id], theme)]
        if not themed:
            raise FilterError(f"No figures in the {theme} theme.")
        ids = {f.id for f in themed}
        chosen = [c for c in (config.get("cards") or figs.default_cards(figures)) if c in ids]
        cards = (chosen or figs.default_cards(themed))[:figs.MAX_CARDS]
        headline = config.get("headline") if config.get("headline") in ids else figs.default_headline(themed, cards)
        return cards, headline
    ids = {f.id for f in figures}
    cards = [c for c in (config.get("cards") or figs.default_cards(figures)) if c in ids][:figs.MAX_CARDS]
    headline = config.get("headline") if config.get("headline") in ids else figs.default_headline(figures, cards)
    return cards, headline


def _theme_ok(m: meaning.Meaning, theme: str | None) -> bool:
    return theme is None or m.theme == theme


def _candidate_figures(figures: list[figs.Figure], meanings: dict[str, meaning.Meaning],
                       must: list[str], theme: str | None) -> list[figs.Figure]:
    """Cards + indicator first, then up to 40 figures: dictionary matches first."""
    by_id = {f.id: f for f in figures}
    chosen = [by_id[i] for i in dict.fromkeys(must) if i in by_id]
    rest = [f for f in figures if f.id not in {c.id for c in chosen} and not f.difference
            and _theme_ok(meanings[f.id], theme)]
    rest.sort(key=lambda f: (meanings[f.id].how.get("direction") != "dictionary", not f.named, f.id))
    return (chosen + rest)[:MAX_CANDIDATES]


def _with_bases(ctx: Context, figures: list[figs.Figure], meanings: dict[str, meaning.Meaning]) -> list[figs.Figure]:
    by_id = ctx.by_id
    extra = [by_id[meanings[f.id].base] for f in figures
             if meanings[f.id].base in by_id and meanings[f.id].base not in {x.id for x in figures}]
    return figures + list({f.id: f for f in extra}.values())


def _sparks_and_trends(ctx: Context, scope: Scope, figures: list[figs.Figure],
                       values: ScopeValues) -> dict[str, list[tuple[str, str, float | None]]]:
    """Per figure: [(period key, label, value)] over distinct periods up to the current one."""
    level = "district" if scope.is_india and scope.level == "district" else None
    out: dict[str, list] = {f.id: [] for f in figures}
    varying = [f for f in figures if not f.census_only and not f.undated]
    for s in rules.distinct_slices(ctx, scope.period):
        sv = values if s.key == scope.period.key else scope_values(ctx, s, scope.state, varying, level)
        for f in varying:
            out[f.id].append((s.key, s.label, rules.scope_value(sv, scope, f.id)))
    return out


def _level(scope: Scope) -> str | None:
    return "district" if scope.is_india and scope.level == "district" else None


def _unmatched(ctx: Context, scope: Scope) -> list[dict]:
    if scope.state is None:
        return list(ctx.unmatched)
    return [u for u in ctx.unmatched if u.get("state") in (scope.state, None)]


def _prepared(db: Session, survey_id: int) -> bool:
    try:
        latest = latest_merge(db, survey_id)
        run = (db.query(DashPrepareRun).filter(DashPrepareRun.survey_id == survey_id)
               .order_by(DashPrepareRun.id.desc()).first())
    except (ProgrammingError, OperationalError):
        db.rollback()
        return False
    return bool(run and run.status == "succeeded" and run.merged_dataset_id == latest)


class _State:
    """Everything one request computes, shared by view / panel / export."""

    def __init__(self, db: Session, survey_id: int, flt: Filters):
        self.db, self.survey_id = db, survey_id
        self.ctx = get_context(db, survey_id)
        self.config = load_config(db, survey_id, self.ctx.figures)
        self.figures = _visible(self.ctx, self.config)
        self.meanings = meaning.load(db, survey_id, self.ctx.figures)
        self.scope = resolve(self.ctx, flt)
        self.cards, self.headline = _cards_and_headline(self.figures, self.config, self.meanings, flt.theme)
        indicator = flt.indicator or self.headline
        if indicator not in {f.id for f in self.figures}:
            raise FilterError(f"Unknown indicator {indicator!r}.")
        if not _theme_ok(self.meanings[indicator], flt.theme):
            raise FilterError(f"{self.meanings[indicator].label} is not in the {flt.theme} theme.")
        self.indicator = indicator
        self.filters = Filters(period=self.scope.period.key, state=self.scope.state,
                               district=self.scope.district, level=self.scope.level,
                               theme=flt.theme, indicator=indicator)
        self.unmatched = _unmatched(self.ctx, self.scope)

    def explore(self, overrides: dict[str, str] | None = None, others: list[rules.Other] | None = None):
        by_id = self.ctx.by_id
        fig = by_id[self.indicator]
        inp = rules.inputs_for(self.ctx, self.scope, fig, self.meanings[fig.id], self.unmatched, others)
        return rules.explore_panels(inp, {**chart_overrides(self.config), **(overrides or {})})


def _candidates(st: _State, figures: list[figs.Figure], sv: ScopeValues,
                trends: dict[str, list]) -> list[fd.Candidate]:
    out = []
    for f in figures:
        m = st.meanings[f.id]
        places = sv.places.get(f.id, {}) or {}
        pf = trust.place_flags(m, f.unit, places)
        base = sv.places.get(m.base) if m.base else None
        out.append(fd.Candidate(
            figure=f, meaning=m, values=sv, rankable=trust.rankable(places, pf),
            base_places=trust.rankable(base, {}) if base else None,
            flags=trust.figure_flags(m, f, sv, st.scope, st.unmatched), place_flags=pf,
            trend=[(label, v) for _, label, v in trends.get(f.id, [])],
            base_label=st.meanings[m.base].label if m.base in st.meanings else "",
            scope_state=st.scope.state))
    return out


def validate(db: Session, survey_id: int, flt: Filters) -> None:
    """Check the filters as view() would (period, place, theme, indicator) without
    computing any value. Raises SummaryError (nothing merged) or FilterError."""
    _State(db, survey_id, flt)


def view(db: Session, survey_id: int, flt: Filters, sections: list[str] | None = None,
         overrides: dict[str, str] | None = None) -> dict:
    """`overrides`: panel key -> chart type for this answer only (the /panel chart switch)."""
    wanted = set(sections or SECTIONS)
    unknown = wanted - set(SECTIONS + OPT_IN)
    if unknown:
        raise FilterError(f"Unknown section(s): {', '.join(sorted(unknown))}.")
    st = _State(db, survey_id, flt)
    ctx, scope = st.ctx, st.scope
    cand_figs = _candidate_figures(st.figures, st.meanings, st.cards + [st.indicator], flt.theme)
    sv = scope_values(ctx, scope.period, scope.state, _with_bases(ctx, cand_figs, st.meanings), _level(scope))
    trends = _sparks_and_trends(ctx, scope, cand_figs, sv) if wanted & {"cards", "findings", "insights"} else {}
    cands = _candidates(st, cand_figs, sv, trends)
    if not any(rules.scope_value(sv, scope, c.fid) is not None or stats.clean(c.places) for c in cands):
        raise FilterError(f"No values for {scope.name} in {scope.period.label}; pick another period or place.")
    by_fid = {c.fid: c for c in cands}

    out: dict = {"survey_id": survey_id, "filters": st.filters.to_dict(),
                 "scope": {"type": "district" if scope.district else "state" if scope.state else "india",
                           "name": scope.name, "state": scope.state, "district": scope.district,
                           "level": scope.level, "sub_level": scope.sub_level},
                 "period": scope.period.public(), "sections": {}}
    prev = fr.previous_slice(ctx.slices, scope.period)
    out["previous_period"] = prev.public() if prev else None
    dismissed = set(st.config.get("dismissed") or [])

    if "findings" in wanted:
        out["findings"] = [f.public() for f in fd.rank(fd.detect(cands, scope, dismissed), TOP_FINDINGS)]
    if "cards" in wanted:
        card_figs = [ctx.by_id[c] for c in st.cards]
        sparks = {fid: [{"period": k, "label": label, "value": v} for k, label, v in pts]
                  for fid, pts in trends.items() if len([p for p in pts if p[2] is not None]) >= 2}
        out["cards"] = build_cards(ctx, scope, card_figs, st.meanings, sv,
                                   {c: by_fid[c].flags for c in st.cards if c in by_fid}, sparks)
    if "act" in wanted:
        out["sections"]["act"] = arrange([p.public() for p in fd.act_panels(cands, scope)], st.config)
    if "explore" in wanted:
        others = [rules.Other(c.figure, c.meaning, c.places, rules.scope_value(sv, scope, c.fid), c.place_flags)
                  for c in cands if c.fid != st.indicator]
        out["sections"]["explore"] = arrange([p.public() for p in st.explore(overrides, others)], st.config)
    est_status, estimates = _estimates(st, cand_figs) if wanted & {"ahead", "insights"} else ("none", {})
    if "ahead" in wanted:
        out["sections"]["ahead"], out["ahead"] = _ahead(st, est_status, estimates)
    if "notes" in wanted:
        out["notes"] = _notes(st, cands)
    if "insights" in wanted:
        out["insights"] = ins.build(cands, scope, trends, estimates=estimates, estimates_status=est_status,
                                    previous_label=prev.label if prev else None,
                                    dismissed=dismissed, main_indicator=st.indicator)
        if est_status == "outdated":
            from app.modules.forecast import display
            note = display.outdated_note(st.db, st.survey_id, st.scope)
            if note:
                out["insights"]["notes"].append(note)
    maps = sorted({m for sec in out["sections"].values() for p in sec for m in p.get("maps", [])})
    shown = [c.fid for c in cands]
    out["meta"] = {"prepared": _prepared(db, survey_id),
                   "meaning_pending": [f for f in shown if st.meanings[f].how.get("direction") == "default"],
                   "merged_at": ctx.merged_at, "config_version": st.config.get("version", 0),
                   "generated_at": datetime.now(IST).strftime("%d %b %Y, %I:%M %p IST"),
                   "charts": {"apexcharts": APEXCHARTS_VERSION, "leaflet": LEAFLET_VERSION}, "maps": maps,
                   "sources": sorted({f.group for f in cand_figs if f.group != "Other"}),
                   "files": figs.uploaded_files(cand_figs)}
    out = finite(out)                  # missing = null: never NaN or infinity
    json.dumps(out, allow_nan=False)
    return out


def _estimates(st: _State, cand_figs: list[figs.Figure]):
    """(status, {figure id: FigureEstimate}) for the scope's place: stored, never computed here."""
    from app.modules.forecast import display
    try:
        return display.for_scope(st.db, st.ctx, st.survey_id, st.scope, cand_figs, st.meanings)
    except Exception:  # noqa: BLE001 - a view never fails because of estimates
        log.exception("estimates not shown for survey %s", st.survey_id)
        st.db.rollback()
        return "none", {}


def _ahead(st: _State, status: str, found: dict) -> tuple[list[dict], dict]:
    """"Looking ahead": up to six panels, selected indicator first."""
    from app.modules.forecast import display, estimate
    panels = [display.panel(found[f]) for f in display.order(found, st.indicator, st.cards)]
    notes = {"older_period": lambda: [estimate.OLDER_YEAR_NOTE],
             "outdated": lambda: [n for n in [display.outdated_note(st.db, st.survey_id, st.scope)] if n]}
    info = {"status": status, "footnote": estimate.FOOTNOTE, "notes": notes.get(status, list)()}
    return arrange(panels, st.config), info


def finite(obj):
    """The same structure with every NaN / infinite float replaced by None."""
    if isinstance(obj, float):
        return obj if math.isfinite(obj) else None
    if isinstance(obj, dict):
        return {k: finite(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [finite(v) for v in obj]
    return obj


def _notes(st: _State, cands: list[fd.Candidate]) -> list[dict]:
    notes, seen = [], set()
    for c in cands:
        for flag in c.flags:
            if flag.type in ("over_100", "negative", "low_coverage", "reported_only"):
                key = (flag.type, c.fid)
                if key in seen:
                    continue
                seen.add(key)
                notes.append({"type": flag.type, "figure": c.fid, "text": f"{c.label}: {flag.text}",
                              "places": list(flag.places)})
    if st.unmatched:
        names = sorted({u["name"] for u in st.unmatched})
        notes.append({"type": "unmatched_places",
                      "text": f"{len(names)} place{'s' if len(names) != 1 else ''} in the sources "
                              "not in the district list", "places": names})
    if st.ctx.merged_at:
        notes.append({"type": "merged", "text": f"Merged on {st.ctx.merged_at}", "places": []})
    return notes


def panel(db: Session, survey_id: int, key: str, flt: Filters, chart: str | None) -> dict:
    if not key.startswith(("explore.", "act.")):
        raise PanelError(f"Unknown panel {key!r}.")
    type_ = key.split(".", 1)[1]
    if chart is not None and chart != type_ and chart not in rules.ALTERNATIVES.get(type_, []):
        raise PanelError(f"Panel {key!r} can't be drawn as {chart!r}; "
                         f"choose from {rules.ALTERNATIVES.get(type_, []) or 'nothing else'}.")
    sections = ["explore"] if key.startswith("explore.") else ["act"]
    switch = {key: chart} if chart and chart != type_ else None
    data = view(db, survey_id, flt, sections, overrides=switch)
    found = [p for p in data["sections"].get(sections[0], []) if p["key"] == key]
    if not found:
        raise PanelError(f"Panel {key!r} doesn't apply to these filters.")
    out = found[0]
    if key == "explore.map" and out["type"] == "ranking":
        out["replaces"] = ["explore.ranking"]       # hide that box: the map now shows the ranking
    return out


def figures(db: Session, survey_id: int) -> list[dict]:
    ctx = get_context(db, survey_id)
    ms = meaning.load(db, survey_id, ctx.figures)
    return [{"id": f.id, "key": ms[f.id].key, "label": ms[f.id].label, "group": f.group, "unit": f.unit,
             "theme": ms[f.id].theme, "direction": ms[f.id].direction, "kind": ms[f.id].kind,
             "how": ms[f.id].how, "base": ms[f.id].base, "reported_only": ms[f.id].reported_only}
            for f in ctx.figures]


def export_csv(db: Session, survey_id: int, flt: Filters) -> bytes:
    st = _State(db, survey_id, flt)
    table = next((p for p in st.explore() if p.type == "table"), None)
    buf = io.StringIO()
    writer = csv.writer(buf)
    label = st.meanings[st.indicator].label
    writer.writerow(["place", label, "previous", "change", "rank", "flags"])
    for r in (table.rows if table else None) or []:
        writer.writerow([r["place"], r["value"], r["previous"] if r["previous"] is not None else "",
                         r["change"] if r["change"] is not None else "", r["rank"] or "",
                         "; ".join(r["flags"])])
    return ("﻿" + buf.getvalue()).encode("utf-8")


# --- map outlines ----------------------------------------------------------------

def _state_of_map(name: str) -> str | None | bool:
    """None for India's states, the state's name for its districts, False if unknown."""
    if name == "in-states":
        return None
    parts = name.split("-")
    if len(parts) == 3 and parts[0] == "in" and parts[2] == "districts" and parts[1].isdigit():
        wanted = int(parts[1])
        for _, entry in district_crosswalk._all_entries():
            if int(entry["state_id"]) == wanted:
                return entry["state"]
    return False


MAP_TOLERANCE = {"in-states": 0.02}     # degrees (~2 km); one state's districts keep 0.003
MAP_DEFAULT_TOLERANCE = 0.003


def map_geojson(name: str) -> dict:
    """Outlines as GeoJSON in longitude/latitude (WGS84) for Leaflet's `L.geoJSON`;
    feature names are the place names in a map panel's `areas`. Census 2011 shapes."""
    state = _state_of_map(name)
    if state is False:
        raise PanelError(f"Unknown map {name!r}.")
    shapes = geo._shapes()
    entries = [e for _, e in district_crosswalk._all_entries()]
    if state is not None:
        sid = next(e["state_id"] for e in entries if e["state"] == state)
        entries = [e for e in entries if e["state_id"] == sid]
    tol = MAP_TOLERANCE.get(name, MAP_DEFAULT_TOLERANCE)
    areas: dict[str, list] = {}
    for e in entries:
        rings = shapes["districts"].get(f"{e['state_id']}-{e['district_id']}")
        for ring in rings or []:
            pts = geo._simplify([tuple(p) for p in ring], tol)
            if len(pts) < 4:
                continue
            pts = [[round(x, 3), round(y, 3)] for x, y in pts]
            if pts[0] != pts[-1]:
                pts.append(pts[0])
            areas.setdefault(e["district"] if state else e["state"], []).append([pts])
    if len(areas) < 2:
        raise PanelError(f"No outlines for map {name!r}.")
    features = [{"type": "Feature", "properties": {"name": n},
                 "geometry": {"type": "MultiPolygon", "coordinates": polys}}
                for n, polys in sorted(areas.items())]
    return {"type": "FeatureCollection", "features": features, "source": shapes.get("source", "")}


def map_etag(name: str) -> str:
    stamp = f"{name}:{geo.SHAPES.stat().st_mtime_ns}"
    return hashlib.sha1(stamp.encode()).hexdigest()[:16]


def start_prepare(db: Session, survey_id: int) -> dict:
    """Queue a dashboard_prepare run (202). Raises SummaryError when nothing is merged."""
    from app.modules.dashboard.prepare import JOB_TYPE
    from app.modules.jobs import service as jobs
    get_context(db, survey_id)
    job = jobs.enqueue(db, JOB_TYPE, payload={"survey_id": survey_id})
    return {"job_id": job.id}
