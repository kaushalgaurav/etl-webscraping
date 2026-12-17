"""Trust flags (spec §9): values that are kept in totals but never ranked, and
notes a card must carry."""
from __future__ import annotations

from dataclasses import dataclass

from app.modules.dashboard import stats
from app.modules.dashboard.meaning import Meaning
from app.modules.dashboard.scope import Scope
from app.modules.dashboard_report.figures import Figure
from app.modules.dashboard_report.summary import ScopeValues
from app.modules.merging import figure_kinds

OVER = 100.0
OUTLIER_Z = 3.5
LOW_COVERAGE = 0.5
NOT_RANKED = ("over_100", "negative")


@dataclass(frozen=True)
class Flag:
    type: str
    text: str
    places: tuple[str, ...] = ()

    def public(self) -> dict:
        return {"type": self.type, "text": self.text, "places": list(self.places)}


def _plural(n: int, word: str) -> str:
    return f"{n} {word}" if n == 1 else f"{n} {word}s"


def place_flags(meaning: Meaning, unit: str, places: dict[str, float | None]) -> dict[str, list[str]]:
    """place -> its flags ("over_100", "negative", "outlier"); places without flags are left out."""
    values = stats.clean(places)
    out: dict[str, list[str]] = {}
    for name, v in values.items():
        if unit == "%" and v > OVER:
            out.setdefault(name, []).append("over_100")
        if v < 0 and meaning.kind == "count":
            out.setdefault(name, []).append("negative")
    usable = {k: v for k, v in values.items() if k not in out}
    for name, z in stats.mad_z(usable).items():
        if abs(z) >= OUTLIER_Z:
            out.setdefault(name, []).append("outlier")
    return out


def rankable(values: dict[str, float | None], flags: dict[str, list[str]]) -> dict[str, float]:
    """Values that may be ranked: no None, no over_100, no negative (outliers kept)."""
    return {k: v for k, v in stats.clean(values).items()
            if not any(f in NOT_RANKED for f in flags.get(k, ()))}


def _unmatched_in_scope(unmatched: list[dict], scope: Scope) -> list[str]:
    if scope.state is None:
        return sorted({u["name"] for u in unmatched})
    return sorted({u["name"] for u in unmatched if u.get("state") == scope.state})


def figure_flags(meaning: Meaning, figure: Figure, values: ScopeValues, scope: Scope,
                 unmatched: list[dict]) -> list[Flag]:
    places = values.places.get(figure.id, {}) or {}
    flags = place_flags(meaning, figure.unit, places)
    out: list[Flag] = []
    over = sorted(k for k, f in flags.items() if "over_100" in f)
    if over:
        out.append(Flag("over_100", f"Includes {_plural(len(over), 'value')} above 100%", tuple(over)))
    negative = sorted(k for k, f in flags.items() if "negative" in f)
    if negative:
        out.append(Flag("negative", f"{_plural(len(negative), 'value')} below zero, left out", tuple(negative)))
    if values.sub_places:
        have = sum(1 for p in values.sub_places if stats.is_number(places.get(p)))
        if have / len(values.sub_places) < LOW_COVERAGE:
            out.append(Flag("low_coverage", f"{have} of {len(values.sub_places)} places reported"))
    if meaning.reported_only:
        text = "Reported by facilities only."
        if meaning.reference and meaning.reference.get("label"):
            text += f" Official estimate: {meaning.reference['label']}."
        out.append(Flag("reported_only", text))
    no_change = values.prev_mode.get(figure.id) is None
    if figure.undated or (figure.period_type == "running_total" and no_change):
        out.append(Flag("no_period", figure.period_text or "Running total; no change shown."))
    if figure_kinds.is_table_group(figure.group) and unmatched:
        names = _unmatched_in_scope(unmatched, scope)
        if names:
            out.append(Flag("unmatched_places",
                            f"{_plural(len(names), 'place')} in the sources not in the district list",
                            tuple(names)))
    return out
