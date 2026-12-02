"""Headline cards: value, change, verdict, mini-line and trust flags (spec §5, §9).

Values are the scope's own (flagged values stay in totals so cards match the
sources and the PDF reports); a flag says when a total includes them."""
from __future__ import annotations

from app.modules.dashboard import trust
from app.modules.dashboard.meaning import Meaning
from app.modules.dashboard.scope import Scope
from app.modules.dashboard_report import fmt
from app.modules.dashboard_report.figures import Figure
from app.modules.dashboard_report.summary import ScopeValues, change_of, definition, verdict_of


def build_cards(ctx, scope: Scope, figures: list[Figure], meanings: dict[str, Meaning],
                values: ScopeValues, flags: dict[str, list[trust.Flag]],
                sparks: dict[str, list[dict]] | None = None) -> list[dict]:
    out = []
    for f in figures:
        m = meanings[f.id]
        if scope.district:
            value = (values.places.get(f.id) or {}).get(scope.district)
            prev = (values.previous_places.get(f.id) or {}).get(scope.district)
        else:
            value, prev = values.overall.get(f.id), values.previous.get(f.id)
        if values.prev_mode.get(f.id) is None:
            prev = None
        delta = change_of(value, prev, f.change_kind)
        card = {**f.public(), "label": m.label, "direction": m.direction, "kind": m.kind,
                "theme": m.theme, "value": value, "value_text": fmt.value(value, f.unit, short=True),
                "previous": prev, "change": delta, "change_kind": f.change_kind,
                "change_text": fmt.change(delta, f.unit, f.change_kind) if delta is not None else None,
                "verdict": verdict_of(delta, m.direction), "reporting": values.reporting.get(f.id),
                "fixed_reference": f.census_only, "definition": definition(f),
                "spark": (sparks or {}).get(f.id, []),
                "flags": [x.public() for x in flags.get(f.id, [])]}
        if scope.state and not scope.district:
            card["india"] = values.parent.get(f.id)
        elif scope.district:
            card["state_value"] = values.overall.get(f.id)
        out.append(card)
    return out
