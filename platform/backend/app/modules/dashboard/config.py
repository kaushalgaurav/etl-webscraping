"""One dashboard configuration per survey (spec §12): hidden figures, headline and
cards, panel overrides (hidden, pinned, chart type) and dismissed findings, plus a
person's corrections to a figure's meaning (stored in dash_figure_meta with
*_how = "person"). Saved against a version; an old version gets 409.

Everything stored uses stable figure keys (meaning.stable_key), so a renamed
Website table keeps its settings; the API speaks figure ids and this module
translates both ways."""
from __future__ import annotations

import logging
from dataclasses import dataclass, field

from sqlalchemy.exc import OperationalError, ProgrammingError
from sqlalchemy.orm import Session

from app.models import DashConfig, DashFigureMeta
from app.modules.dashboard import context, meaning
from app.modules.dashboard_report import figures as figs

log = logging.getLogger(__name__)

DIRECTIONS = ("up", "down", "neutral")
KINDS = ("count", "rate")
FIGURE_FIELDS = ("label", "direction", "theme", "kind")
MAX_LENGTH = {"label": 255, "theme": 120}     # dash_figure_meta column sizes


class ConfigConflict(Exception):
    def __init__(self, message: str, version: int):
        super().__init__(message)
        self.version = version


class ConfigError(ValueError):
    """A patch the dashboard can't apply (422)."""


@dataclass
class Config:
    version: int = 0
    hidden_figures: set[str] = field(default_factory=set)     # stable keys
    headline: str | None = None                                # stable key
    cards: list[str] = field(default_factory=list)            # stable keys
    panels: dict[str, dict] = field(default_factory=dict)
    dismissed: set[str] = field(default_factory=set)          # "<type>:<stable keys joined by +>"
    updated_by: str | None = None

    def stored(self) -> dict:
        return {"hidden_figures": sorted(self.hidden_figures), "headline": self.headline,
                "cards": list(self.cards), "panels": self.panels, "dismissed": sorted(self.dismissed)}


def _from_row(row: DashConfig | None) -> Config:
    if row is None:
        return Config()
    c = row.config or {}
    return Config(version=row.version, hidden_figures=set(c.get("hidden_figures") or []),
                  headline=c.get("headline"), cards=list(c.get("cards") or []),
                  panels=dict(c.get("panels") or {}), dismissed=set(c.get("dismissed") or []),
                  updated_by=row.updated_by)


def _row(db: Session, survey_id: int) -> DashConfig | None:
    return db.query(DashConfig).filter(DashConfig.survey_id == survey_id).first()


def load(db: Session, survey_id: int) -> Config:
    try:
        return _from_row(_row(db, survey_id))
    except (ProgrammingError, OperationalError) as exc:
        db.rollback()
        log.warning("dash_config is missing (migration c91d2e7a5f30 not applied?): %s", exc)
        return Config()


def version(db: Session, survey_id: int) -> int:
    return load(db, survey_id).version


# --- ids <-> stable keys -------------------------------------------------------------

def key_maps(db: Session, survey_id: int, figures: list[figs.Figure]) -> tuple[dict[str, str], dict[str, str]]:
    """(figure id -> stable key, stable key -> figure id)."""
    web = meaning.table_fields(db, survey_id)
    to_key = {f.id: meaning.stable_key(f, web) for f in figures}
    return to_key, {k: i for i, k in to_key.items()}


def for_view(cfg: Config, to_id: dict[str, str]) -> dict:
    """The config in figure ids, as service.view uses it."""
    def ids(keys):
        return [to_id[k] for k in keys if k in to_id]

    def dismissed(entry: str) -> str | None:
        type_, _, keys = entry.partition(":")
        parts = keys.split("+")
        return f"{type_}:{'+'.join(to_id[k] for k in parts)}" if all(k in to_id for k in parts) else None

    return {"version": cfg.version, "hidden_figures": ids(cfg.hidden_figures),
            "headline": to_id.get(cfg.headline) if cfg.headline else None,
            "cards": ids(cfg.cards) or None, "panels": cfg.panels,
            "dismissed": [d for d in (dismissed(x) for x in cfg.dismissed) if d]}


def public(db: Session, survey_id: int, figures: list[figs.Figure]) -> dict:
    cfg = load(db, survey_id)
    _, to_id = key_maps(db, survey_id, figures)
    return {**for_view(cfg, to_id), "updated_by": cfg.updated_by}


# --- saving ------------------------------------------------------------------------

def _figure_key(fid: str, to_key: dict[str, str]) -> str:
    if fid not in to_key:
        raise ConfigError(f"Unknown figure {fid!r}.")
    return to_key[fid]


def _check_figure_patch(fid: str, change: dict) -> None:
    if "direction" in change and change["direction"] not in (*DIRECTIONS, None):
        raise ConfigError(f"Direction of {fid!r} must be up, down or neutral.")
    if "kind" in change and change["kind"] not in (*KINDS, None):
        raise ConfigError(f"Kind of {fid!r} must be count or rate.")
    for name, most in MAX_LENGTH.items():
        if isinstance(change.get(name), str) and len(change[name].strip()) > most:
            raise ConfigError(f"The {name} of {fid!r} can be at most {most} characters.")
    unknown = set(change) - set(FIGURE_FIELDS) - {"hidden"}
    if unknown:
        raise ConfigError(f"Unknown setting(s) for {fid!r}: {', '.join(sorted(unknown))}.")


def _write_meta(db: Session, survey_id: int, key: str, change: dict) -> None:
    row = (db.query(DashFigureMeta)
           .filter(DashFigureMeta.survey_id == survey_id, DashFigureMeta.figure_key == key).first())
    if row is None:
        row = DashFigureMeta(survey_id=survey_id, figure_key=key)
        db.add(row)
    for name in FIGURE_FIELDS:
        if name not in change:
            continue
        value = change[name]
        if value in (None, ""):          # clearing a person's correction
            if getattr(row, f"{name}_how") == "person":
                setattr(row, name, None)
                setattr(row, f"{name}_how", None)
        else:
            setattr(row, name, str(value).strip())
            setattr(row, f"{name}_how", "person")


def save(db: Session, survey_id: int, patch: dict, based_on_version: int, updated_by: str | None,
         figures: list[figs.Figure]) -> Config:
    row = _row(db, survey_id)
    current = row.version if row else 0
    if based_on_version != current:
        raise ConfigConflict(f"The dashboard settings changed (now version {current}); reload and try again.",
                             current)
    cfg = _from_row(row)
    to_key, _ = key_maps(db, survey_id, figures)

    for fid, change in (patch.get("figures") or {}).items():
        change = change or {}
        _check_figure_patch(fid, change)
        key = _figure_key(fid, to_key)
        if "hidden" in change:
            (cfg.hidden_figures.add if change["hidden"] else cfg.hidden_figures.discard)(key)
        if any(n in change for n in FIGURE_FIELDS):
            _write_meta(db, survey_id, key, change)
    if "headline" in patch:
        cfg.headline = _figure_key(patch["headline"], to_key) if patch["headline"] else None
    if "cards" in patch:
        cards = list(patch["cards"] or [])
        if len(cards) > figs.MAX_CARDS:
            raise ConfigError(f"At most {figs.MAX_CARDS} cards.")
        cfg.cards = [_figure_key(c, to_key) for c in cards]
    for key, change in (patch.get("panels") or {}).items():
        merged = {**cfg.panels.get(key, {}), **{k: v for k, v in (change or {}).items()
                                                  if k in ("hidden", "pinned", "chart")}}
        cfg.panels[key] = {k: v for k, v in merged.items() if v not in (None, False)}
        if not cfg.panels[key]:
            del cfg.panels[key]
    for entry, change in (patch.get("findings") or {}).items():
        type_, _, ids = entry.partition(":")
        if not ids:
            raise ConfigError(f"Finding {entry!r} must be '<type>:<figure ids>'.")
        stable = f"{type_}:{'+'.join(_figure_key(i, to_key) for i in ids.split('+'))}"
        (cfg.dismissed.add if (change or {}).get("dismissed") else cfg.dismissed.discard)(stable)

    if row is None:
        row = DashConfig(survey_id=survey_id, version=0, config={})
        db.add(row)
    row.version = current + 1
    row.config = cfg.stored()
    row.updated_by = updated_by
    db.commit()
    context.invalidate(survey_id)
    return _from_row(row)
