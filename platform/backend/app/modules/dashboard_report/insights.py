"""The "Insights / decision support" bullets: fixed sentences filled by code.

No model writes any of this. Each rule is skipped when its data is missing.
Kinds: info (blue i), warn (amber !), up (green ▲), down (red ▼), note (grey).
"""
from __future__ import annotations

import pandas as pd

from app.modules.dashboard_report import fmt

OUTLIER_IQR = 3
MIN_FOR_OUTLIERS = 8


def _plural(n: int, word: str) -> str:
    if n == 1:
        return f"1 {word}"
    return f"{n} {'cities' if word == 'city' else word + 's'}"


def build(summary: dict, by_id: dict) -> list[dict]:
    out: list[dict] = []
    h = summary["headline"]
    unit, direction, label = h["unit"], h["direction"], h["label"]
    level = summary["scope"]["sub_level"]
    groups = [g for g in summary["groups"] if not fmt.missing(g["value"])]
    total = len(summary["groups"])
    v = lambda x: fmt.value(x, unit)  # noqa: E731
    is_rate = h.get("kind") == "rate"
    when = f" ({h['period_text']})" if h.get("period_text") else ""
    scope = summary["scope"]

    # 1. range
    if len(groups) >= 2:
        hi = max(groups, key=lambda g: g["value"])
        lo = min(groups, key=lambda g: g["value"])
        out.append({"kind": "info", "text": f"{label} ranges from {v(lo['value'])} in {lo['name']} to "
                                            f"{v(hi['value'])} in {hi['name']} across {_plural(len(groups), level)}{when}."})

    # 2. needs attention: only a rate ranks places fairly (a count just finds the biggest place)
    if len(groups) >= 2 and direction != "neutral" and is_rate:
        worst, best = groups[-1], groups[0]  # groups come sorted best first
        word = "lowest" if direction == "up" else "highest"
        out.append({"kind": "warn", "text": f"{worst['name']} needs attention: worst-performing {level} on "
                                            f"{label} ({word} at {v(worst['value'])}; best is {best['name']} at "
                                            f"{v(best['value'])}){when}."})

    # 2b. a count: how it is spread over the places
    if not is_rate and scope["type"] == "state" and len(groups) >= 2:
        out += _spread(groups, label, scope["name"], level)

    # 2c. a rate: the worst place against the state's own value
    worst_gap = _gap(groups, h, direction, scope) if is_rate else None
    if worst_gap:
        out.append(worst_gap)

    # 3. unusual values
    if len(groups) >= MIN_FOR_OUTLIERS:
        series = pd.Series([g["value"] for g in groups], dtype=float)
        q1, q3 = series.quantile(0.25), series.quantile(0.75)
        iqr = q3 - q1
        if iqr > 0:
            odd = [g for g in groups if g["value"] < q1 - OUTLIER_IQR * iqr or g["value"] > q3 + OUTLIER_IQR * iqr]
            if odd:
                names = ", ".join(f"{g['name']} {v(g['value'])}" for g in odd[:5])
                more = f" and {len(odd) - 5} more" if len(odd) > 5 else ""
                out.append({"kind": "warn", "text": f"{_plural(len(odd), level)} with unusual {label} values "
                                                    f"(more than {OUTLIER_IQR}× the interquartile range from the "
                                                    f"middle half): {names}{more}. Check for reporting errors."})

    # 4. movers
    prev_label = summary.get("previous_label")
    movers = summary["movers"]
    if prev_label and (movers["up"] or movers["down"]):
        good, bad = ("rise", "fall") if direction == "neutral" else ("improvement", "decline")
        parts = []
        if movers["up"]:
            m = movers["up"][0]
            parts.append(f"largest {good} in {m['name']} ({fmt.change(m['change'], unit, _kind(h))})")
        if movers["down"]:
            m = movers["down"][0]
            parts.append(f"largest {bad} in {m['name']} ({fmt.change(m['change'], unit, _kind(h))})")
        out.append({"kind": "info", "text": f"Versus {prev_label}: {', '.join(parts)}."})

    # 5. missing
    missing = total - len(groups)
    if total and missing:
        out.append({"kind": "info", "text": f"{missing} of {_plural(total, level)} have no {label} value "
                                            "for this selection (not reported or no valid base)."})

    # 6. state vs India: only for a rate (a state's count is always "below the national")
    if is_rate and summary["scope"]["type"] == "state" and not fmt.missing(h.get("value")) and not fmt.missing(h.get("india")):
        diff = h["value"] - h["india"]
        side = "above" if diff > 0 else "below" if diff < 0 else "equal to"
        better = None if direction == "neutral" or diff == 0 else ((diff > 0) == (direction == "up"))
        rank = h.get("rank")
        rank_text = f"; ranks {rank['rank']} of {rank['of']} states" if rank else ""
        out.append({"kind": "info" if better is None else "up" if better else "warn",
                    "text": f"{summary['scope']['name']}'s {label} is {v(h['value'])}, {side} the national "
                            f"{v(h['india'])}{rank_text}."})

    # 7. each card's change
    for card in summary["cards"]:
        if card["change"] is None or card["verdict"] is None or card["verdict"] == "same":
            continue
        verb = {"better": "improved", "worse": "worsened", "up": "rose", "down": "fell"}[card["verdict"]]
        kind = {"better": "up", "worse": "down", "up": "info", "down": "info"}[card["verdict"]]
        against = prev_label or "the previous period"
        out.append({"kind": kind, "text": f"{card['label']} {verb}: {card['change_text']} versus {against}."})

    # 8. quality flags and the headline's definition
    for card in summary["cards"]:
        if card.get("flag"):
            out.append({"kind": "warn", "text": f"{card['label']} is {card['value_text']}. {card['flag']}"})
    unmatched = (summary.get("meta") or {}).get("unmatched") or []
    if unmatched:
        n = len(unmatched)
        names = ", ".join(unmatched[:10]) + (f" and {n - 10} more" if n > 10 else "")
        verb = "is" if n == 1 else "are"
        out.append({"kind": "warn", "text": f"{n} place{'' if n == 1 else 's'} in the source {verb} not in the "
                                            f"district list and {verb} left out: {names}."})
    out.append({"kind": "note", "text": h["definition"]})
    return out


def _spread(groups: list[dict], label: str, state: str, level: str) -> list[dict]:
    values = sorted(((g["name"], g["value"]) for g in groups if g["value"] and g["value"] > 0),
                    key=lambda x: -x[1])
    total = sum(v for _, v in values)
    if not values or total <= 0:
        return []
    top, top_value = values[0]
    out = [{"kind": "info", "text": f"{top} holds {top_value / total * 100:.0f}% of {state}'s {label} "
                                    f"({fmt.value(top_value, '')} of {fmt.value(total, '')})."}]
    if len(values) >= 5:
        running, k = 0.0, 0
        for _, value in values:
            running += value
            k += 1
            if running >= total / 2:
                break
        if k <= len(values) // 2:
            names = ", ".join(name for name, _ in values[:k])
            out.append({"kind": "info", "text": f"{k} of {_plural(len(values), level)} hold "
                                                f"{running / total * 100:.0f}% of {label}: {names}."})
    return out


def _gap(groups: list[dict], h: dict, direction: str, scope: dict) -> dict | None:
    if direction == "neutral" or scope["type"] != "state" or len(groups) < 2 or fmt.missing(h.get("value")):
        return None
    worst = groups[-1]  # groups come sorted best first
    diff = worst["value"] - h["value"]
    if diff == 0 or (diff > 0) != (direction == "down"):
        return None
    return {"kind": "warn", "text": f"{worst['name']} is at {fmt.value(worst['value'], h['unit'])}, worse than "
                                    f"{scope['name']}'s {fmt.value(h['value'], h['unit'])} (a gap of "
                                    f"{fmt.value(abs(diff), h['unit'])})."}


def _kind(h: dict) -> str:
    return "pp" if h["unit"] in ("%", "pp") else "pct"
