"""Report insights: fixed-rule sentences computed from Dashboard candidates.

No model is called here. Every sentence is a fixed template; every number
written in a sentence is listed in `numbers` (`findings._Text`). Flagged values
never appear in comparisons or rankings (`Candidate.rankable`).
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from app.modules.dashboard import findings as fd
from app.modules.dashboard import projection, rules, stats, trust
from app.modules.dashboard.scope import Scope
from app.modules.dashboard_report import fmt
from app.modules.dashboard_report.summary import change_of

INDICATOR_BLOCKS = 12
PER_INDICATOR = 3
OVERALL_MAX = 6
FOCUS_PLACES = 5
FOCUS_INDICATORS = 3
FOCUS_WEIGHTS = (0.5, 0.3, 0.2)
FOCUS_MIN_SCORE = 0.2
FOCUS_MIN_REASONS = 2

_HEX_RUN = re.compile(r"[0-9a-fA-F]{12,}")
_UUID = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")
_FIELD_ID = re.compile(r"^field_", re.IGNORECASE)


@dataclass
class Insight:
    type: str
    sentence: str
    numbers: list[dict]
    score: float
    figures: list[str]

    def public(self) -> dict:
        return {
            "type": self.type,
            "sentence": self.sentence,
            "numbers": self.numbers,
            "figures": self.figures,
        }


def readable(label: str) -> bool:
    """False for raw feed ids (12+ consecutive hex chars, UUIDs, or `field_...`)."""
    s = str(label or "").strip()
    if not s:
        return False
    return not (_HEX_RUN.search(s) or _UUID.search(s) or _FIELD_ID.match(s))


def _ordinal(n: int) -> str:
    if 11 <= (n % 100) <= 13:
        return f"{n}th"
    return f"{n}{ {1: 'st', 2: 'nd', 3: 'rd'}.get(n % 10, 'th') }"


def _is_flagged_scalar(c: fd.Candidate, value: float | None, place: str | None = None) -> bool:
    if not stats.is_number(value):
        return True
    if place is not None:
        return place not in c.rankable
    if c.figure.unit == "%" and value > trust.OVER:
        return True
    if c.meaning.kind == "count" and value < 0:
        return True
    return False


def _level_insight(c: fd.Candidate, scope: Scope) -> Insight | None:
    val = rules.scope_value(c.values, scope, c.fid)
    if not stats.is_number(val):
        return None
    t = fd._Text()
    flagged = _is_flagged_scalar(c, val, scope.district if scope.district else None)
    sentence = f"{t.value(val, c.figure.unit, scope.name)} in {scope.name}"

    if scope.district:
        parent = c.values.overall.get(c.fid)
        parent_name = scope.state
        siblings = c.rankable
        my_place = scope.district
        unit_word = "districts"
    elif scope.state:
        parent = c.values.parent.get(c.fid)
        parent_name = "India"
        sib_raw = c.values.parent_places.get(c.fid, {}) or {}
        sib_pf = trust.place_flags(c.meaning, c.figure.unit, sib_raw)
        siblings = trust.rankable(sib_raw, sib_pf)
        my_place = scope.state
        unit_word = "states"
    else:
        parent, parent_name, siblings, my_place, unit_word = None, None, {}, None, "states"

    if c.meaning.kind == "rate" and parent_name and stats.is_number(parent):
        parent_flagged = _is_flagged_scalar(c, parent)
        if not flagged and not parent_flagged:
            if c.directed:
                gap, _ = fd._gap(c, val, parent, t)
                sentence += f", {gap} {'above' if val >= parent else 'below'} {parent_name}"
            else:
                sentence += f", against {t.value(parent, c.figure.unit, parent_name)} for {parent_name}"

    if c.directed and not flagged and my_place and len(siblings) >= rules.MIN_PLACES and my_place in siblings:
        ordered = rules.best_first(siblings, c.meaning.direction)
        rank = 1 + [p for p, _ in ordered].index(my_place)
        rank_text = t.num(_ordinal(rank), rank, "rank")
        total_text = t.count(len(siblings), "places")
        sentence += f" ({rank_text} of {total_text} {unit_word})"

    return Insight("level", sentence + ".", t.numbers, 1.0, [c.fid])


def _change_insight(c: fd.Candidate, scope: Scope, previous_label: str | None) -> Insight | None:
    if any(f.type == "no_period" for f in c.flags) or c.values.prev_mode.get(c.fid) is None:
        return None
    if scope.district:
        if scope.district not in c.rankable:
            return None
        val = c.rankable[scope.district]
        prev = (c.values.previous_places.get(c.fid) or {}).get(scope.district)
    else:
        val = c.values.overall.get(c.fid)
        prev = c.values.previous.get(c.fid)
        if _is_flagged_scalar(c, val):
            return None
    if not (stats.is_number(val) and stats.is_number(prev)):
        return None
    if (c.figure.unit == "%" and prev > trust.OVER) or (c.meaning.kind == "count" and prev < 0):
        return None

    delta = change_of(val, prev, c.figure.change_kind)
    if delta is None or round(delta, 1) == 0:
        return None

    t = fd._Text()
    chg_text = t.num(fmt.change(delta, c.figure.unit, c.figure.change_kind), round(delta, 1), "change")
    when = f"since {previous_label}" if previous_label else "since the previous period"
    prev_text = t.value(prev, c.figure.unit, "previous")
    if c.directed:
        better = (delta > 0) == (c.meaning.direction == "up")
        verb = "Improved" if better else "Got worse"
    else:
        verb = "Up" if delta > 0 else "Down"
    sentence = f"{verb} {chg_text} {when} ({prev_text})."
    score = min(1.0, abs(val - prev) / (abs(prev) or 1.0))
    return Insight("change", sentence, t.numbers, score, [c.fid])


def _spread_insight(c: fd.Candidate) -> Insight | None:
    if c.meaning.kind == "rate":
        if len(c.rankable) < rules.MIN_PLACES:
            return None
        if c.directed:
            ordered = rules.best_first(c.rankable, c.meaning.direction)
            best_p, best_v = ordered[0]
            worst_p, worst_v = ordered[-1]
        else:
            ordered = sorted(c.rankable.items(), key=lambda kv: (kv[1], kv[0]))
            worst_p, worst_v = ordered[0]
            best_p, best_v = ordered[-1]
        if best_v == worst_v:
            return None
        t = fd._Text()
        w_text = t.value(worst_v, c.figure.unit, worst_p)
        b_text = t.value(best_v, c.figure.unit, best_p)
        if c.figure.change_kind == "pp" or worst_v != 0:
            gap, _ = fd._gap(c, best_v, worst_v, t)
            sentence = f"Ranges from {w_text} in {worst_p} to {b_text} in {best_p}, a {gap} gap."
        else:
            sentence = f"Ranges from {w_text} in {worst_p} to {b_text} in {best_p}."
        return Insight("spread", sentence, t.numbers, 0.6, [c.fid])

    if c.meaning.kind == "count":
        vals = {p: v for p, v in c.rankable.items() if v >= 0}
        if len(vals) < rules.MIN_PLACES:
            return None
        total = sum(vals.values())
        if total <= 0:
            return None
        top_p, top_v = max(vals.items(), key=lambda kv: (kv[1], kv[0]))
        share = top_v / total * 100
        t = fd._Text()
        share_text = t.num(f"{share:.1f}%", round(share, 1), "share")
        return Insight("spread", f"{top_p} has the largest share ({share_text}).", t.numbers, 0.6, [c.fid])
    return None


def _detector_insights(c: fd.Candidate, scope: Scope) -> list[Insight]:
    out: list[Insight] = []
    for detector in (fd.stands_out, fd.concentration, fd.people_affected, fd.data_warning, fd.turning_point):
        for f in detector(c, scope):
            nums = [n for n in f.numbers if n["text"] in f.sentence]
            out.append(Insight(f.type, f.sentence, nums, f.score, list(f.figures)))
    return out


def _slope_text(slope: float, unit: str, change_kind: str) -> str:
    if (unit or "").strip() == "%" or change_kind == "pp":
        return fmt.change(slope, unit, "pp")
    r = round(float(slope), 2) + 0.0
    sign = "+" if r > 0 else ""
    return f"{sign}{fmt.value(r, unit)}"


def _projection_data(c: fd.Candidate, trend: list[tuple[str, str, float | None]],
                     *, latest: bool) -> tuple[Insight, dict] | None:
    if not latest or c.figure.census_only or c.figure.undated or any(f.type == "no_period" for f in c.flags):
        return None
    pts = [(k.split("|")[0], float(v)) for k, _, v in trend if stats.is_number(v)]
    proj = projection.project(pts, c.figure.unit)
    if proj is None:
        return None

    used = pts[-proj.n:]
    target_year = proj.labels[0]
    target_val, target_lo, target_hi = proj.values[0], proj.low[0], proj.high[0]

    t = fd._Text()
    slope_str = _slope_text(proj.slope, c.figure.unit, c.figure.change_kind)
    slope_num = t.num(slope_str, round(proj.slope, 2 if c.figure.unit != "%" else 1), "slope")
    val_num = t.value(target_val, c.figure.unit, "projection")
    lo_num = t.value(target_lo, c.figure.unit, "low")
    hi_num = t.value(target_hi, c.figure.unit, "high")

    if not c.directed:
        verb = "would be about"
    else:
        bad = (proj.slope < 0) if c.meaning.direction == "up" else (proj.slope > 0)
        verb = "would fall to" if bad else "would reach"

    sentence = (f"At the current pace ({slope_num} a year), {c.label} {verb} {val_num} "
                f"in {target_year} (likely {lo_num}–{hi_num}).")

    insight = Insight("projection", sentence, t.numbers, 0.7, [c.fid])
    proj_dict = {
        "figure": c.fid,
        "label": c.label,
        "unit": c.figure.unit,
        "sentence": sentence,
        "numbers": t.numbers,
        "slope": round(proj.slope, 4),
        "r2": round(proj.r2, 4),
        "n": proj.n,
        "points": [{"label": lbl, "value": round(v, 4)} for lbl, v in used],
        "projected": [
            {"label": lbl, "value": round(v, 4), "low": round(lo, 4), "high": round(hi, 4)}
            for lbl, v, lo, hi in zip(proj.labels, proj.values, proj.low, proj.high)
        ],
    }
    return insight, proj_dict


def indicator_block(c: fd.Candidate, scope: Scope, trend: list[tuple[str, str, float | None]], *,
                    latest: bool, previous_label: str | None) -> dict | None:
    """Build one indicator's block (value, ≤3 insights, trend, optional projection).
    Returns None when the indicator's label is unreadable."""
    if not readable(c.label):
        return None
    val = rules.scope_value(c.values, scope, c.fid)
    level = _level_insight(c, scope)

    others: list[Insight] = []
    for item in (_change_insight(c, scope, previous_label), _spread_insight(c)):
        if item is not None:
            others.append(item)
    others.extend(_detector_insights(c, scope))
    proj_res = _projection_data(c, trend, latest=latest)
    proj_dict = None
    if proj_res is not None:
        proj_insight, proj_dict = proj_res
        others.append(proj_insight)

    # Keep the best insight per type, then pick top slots after `level`.
    by_type: dict[str, Insight] = {}
    for ins in others:
        prev_best = by_type.get(ins.type)
        if prev_best is None or ins.score > prev_best.score:
            by_type[ins.type] = ins
    ranked = sorted(by_type.values(), key=lambda i: (-round(i.score, 9), i.type, i.sentence))

    picked: list[Insight] = [level] if level is not None else []
    picked.extend(ranked[: PER_INDICATOR - len(picked)])

    return {
        "figure": c.fid,
        "label": c.label,
        "unit": c.figure.unit,
        "value": val,
        "value_text": fmt.value(val, c.figure.unit, short=True),
        "insights": [i.public() for i in picked],
        "trend": [{"label": lbl, "value": round(float(v), 4)} for _, lbl, v in trend if stats.is_number(v)],
        "projection": proj_dict,
    }
