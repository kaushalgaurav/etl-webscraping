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


def _flagged_value_warning(c: fd.Candidate, val: float, scope: Scope) -> Insight:
    """The place's own value is flagged (over 100% / negative count): say so, state nothing about it."""
    t = fd._Text()
    shown = t.value(val, c.figure.unit, scope.name)
    if c.figure.unit == "%" and val > trust.OVER:
        why = f"above {t.num('100%', 100.0, 'limit')}"
    elif val < 0:
        why = "below zero"
    else:
        why = "flagged in the source data"
    sentence = f"{shown} in {scope.name} is {why}: kept as reported, not compared or ranked."
    return Insight("data_warning", sentence, t.numbers, 1.0, [c.fid])


def _level_insight(c: fd.Candidate, scope: Scope) -> Insight | None:
    val = rules.scope_value(c.values, scope, c.fid)
    if not stats.is_number(val):
        return None
    t = fd._Text()
    flagged = _is_flagged_scalar(c, val, scope.district if scope.district else None)
    if flagged:
        return _flagged_value_warning(c, val, scope)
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
    flagged_own = level is not None and level.type == "data_warning"
    proj_res = None if flagged_own else _projection_data(c, trend, latest=latest)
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


def _scope_val_and_prev(c: fd.Candidate, scope: Scope) -> tuple[float | None, float | None]:
    if scope.district:
        if scope.district not in c.rankable:
            return None, None
        val = c.rankable[scope.district]
        prev = (c.values.previous_places.get(c.fid) or {}).get(scope.district)
    else:
        val = c.values.overall.get(c.fid)
        prev = c.values.previous.get(c.fid)
        if _is_flagged_scalar(c, val):
            return None, None
    if not (stats.is_number(val) and stats.is_number(prev)):
        return val if stats.is_number(val) and not _is_flagged_scalar(c, val) else None, None
    if (c.figure.unit == "%" and prev > trust.OVER) or (c.meaning.kind == "count" and prev < 0):
        return val, None
    return val, prev


def _best_on_many(cands: list[fd.Candidate]) -> Insight | None:
    usable = sorted((c for c in cands if c.directed and len(c.rankable) >= rules.MIN_PLACES), key=lambda c: c.fid)
    if len(usable) < fd.MANY:
        return None
    best: dict[str, int] = {}
    have: dict[str, int] = {}
    top_cutoff = (1.0 - fd.BOTTOM_FIFTH) * 100
    for c in usable:
        scores = rules.percentile_scores(c.rankable, c.meaning.direction)
        for p, s in scores.items():
            have[p] = have.get(p, 0) + 1
            if s >= top_cutoff:
                best[p] = best.get(p, 0) + 1
    places = sorted(p for p, n in best.items() if n >= fd.MANY and n >= have[p] / 2)
    if not places:
        return None
    t = fd._Text()
    level = fd._level(usable[0].values, len(places))
    if len(places) <= 3:
        who = ", ".join(places[:-1]) + (" and " if len(places) > 1 else "") + places[-1]
        verb = "is" if len(places) == 1 else "are"
        sentence = f"{who} {verb} in the top fifth on {fd.MANY} or more indicators."
    else:
        sentence = (f"{t.count(len(places), level)} {level} are in the top fifth on "
                    f"{fd.MANY} or more indicators.")
    total_places = len(have) or 1
    size = min(1.0, len(places) / max(1.0, fd.BOTTOM_FIFTH * total_places))
    reach = fd._reach(usable[0], places)
    rel = min(fd._reliability(c, len(c.rankable)) for c in usable)
    return Insight("best_on_many", sentence, t.numbers, size * reach * rel, [c.fid for c in usable])


def _momentum(cands: list[fd.Candidate], scope: Scope, previous_label: str | None) -> Insight | None:
    directed_rows: list[tuple[fd.Candidate, float, float]] = []
    for c in cands:
        if not c.directed or any(f.type == "no_period" for f in c.flags) or c.values.prev_mode.get(c.fid) is None:
            continue
        val, prev = _scope_val_and_prev(c, scope)
        if val is None or prev is None:
            continue
        delta = change_of(val, prev, c.figure.change_kind)
        if delta is None:
            continue
        rel_mag = abs(val - prev) / (abs(prev) or 1.0)
        directed_rows.append((c, delta, rel_mag))

    if len(directed_rows) < 3:
        return None

    improved: list[tuple[fd.Candidate, float, float]] = []
    worsened: list[tuple[fd.Candidate, float, float]] = []
    for c, delta, rel_mag in directed_rows:
        if round(delta, 1) == 0:
            continue
        better = (delta > 0) == (c.meaning.direction == "up")
        (improved if better else worsened).append((c, delta, rel_mag))

    t = fd._Text()
    when = f"since {previous_label}" if previous_label else "since the previous period"
    n_total = len(directed_rows)
    if not improved and not worsened:
        sentence = (f"Of {t.count(n_total, 'indicators')} indicators with an earlier value, "
                    f"none changed {when}.")
    else:
        parts = []
        if improved:
            parts.append(f"{t.count(len(improved), 'improved')} improved")
        if worsened:
            parts.append(f"{t.count(len(worsened), 'worse')} got worse")
        head = (f"Of {t.count(n_total, 'indicators')} indicators with an earlier value, "
                f"{' and '.join(parts)} {when}")
        tails = []
        if improved:
            bc, bd, _ = max(improved, key=lambda x: (x[2], abs(x[1]), x[0].fid))
            b_txt = t.num(fmt.change(bd, bc.figure.unit, bc.figure.change_kind), round(bd, 1), bc.fid)
            tails.append(f"the biggest improvement was {bc.label} ({b_txt})")
        if worsened:
            wc, wd, _ = max(worsened, key=lambda x: (x[2], abs(x[1]), x[0].fid))
            w_txt = t.num(fmt.change(wd, wc.figure.unit, wc.figure.change_kind), round(wd, 1), wc.fid)
            tails.append(f"the biggest slip {wc.label} ({w_txt})")
        sentence = f"{head}; {', '.join(tails)}."
    changed_share = (len(improved) + len(worsened)) / n_total
    return Insight("momentum", sentence, t.numbers, 0.55 + 0.35 * changed_share, [c.fid for c, _, _ in directed_rows])


def _against_parent(cands: list[fd.Candidate], scope: Scope) -> Insight | None:
    if scope.is_india:
        return None
    parent_name = scope.state if scope.district else "India"
    my_name = scope.district if scope.district else scope.state
    ahead: list[fd.Candidate] = []
    behind: list[tuple[fd.Candidate, float, float, float]] = []
    compared: list[fd.Candidate] = []

    for c in cands:
        if c.meaning.kind != "rate" or not c.directed:
            continue
        if scope.district:
            if scope.district not in c.rankable:
                continue
            val = c.rankable[scope.district]
            ref = c.values.overall.get(c.fid)
        else:
            val = c.values.overall.get(c.fid)
            ref = c.values.parent.get(c.fid)
            if _is_flagged_scalar(c, val):
                continue
        if not (stats.is_number(val) and stats.is_number(ref)) or _is_flagged_scalar(c, ref):
            continue
        d = val - ref
        compared.append(c)
        if round(d, 1) == 0:
            continue
        better = (d > 0) == (c.meaning.direction == "up")
        if better:
            ahead.append(c)
        else:
            delta_disp = change_of(val, ref, c.figure.change_kind)
            if delta_disp is not None:
                behind.append((c, d, ref, delta_disp))

    if len(compared) < 2:
        return None

    t = fd._Text()
    n_total = len(compared)
    if ahead and behind:
        head = (f"{my_name} is ahead of {parent_name} on {t.count(len(ahead), 'ahead')} of "
                f"{t.count(n_total, 'indicators')} indicators and behind on {t.count(len(behind), 'behind')}")
    elif ahead:
        head = (f"{my_name} is ahead of {parent_name} on {t.count(len(ahead), 'ahead')} of "
                f"{t.count(n_total, 'indicators')} indicators")
    elif behind:
        head = (f"{my_name} is behind {parent_name} on {t.count(len(behind), 'behind')} of "
                f"{t.count(n_total, 'indicators')} indicators")
    else:
        head = f"{my_name} matches {parent_name} across {t.count(n_total, 'indicators')} indicators"

    if behind:
        fc, _, _, fdelta = max(behind, key=lambda x: (abs(x[1]) / (abs(x[2]) or 1.0), abs(x[1]), x[0].fid))
        gap_txt = t.num(fmt.change(fdelta, fc.figure.unit, fc.figure.change_kind), round(fdelta, 1), fc.fid)
        sentence = f"{head}; furthest behind on {fc.label} ({gap_txt})."
    else:
        sentence = f"{head}."
    return Insight("against_parent", sentence, t.numbers, 0.85, [c.fid for c in compared])


def _coverage_insight(cands: list[fd.Candidate]) -> Insight | None:
    with_sub = [c for c in cands if c.values.sub_places]
    if not with_sub:
        return None
    low = sum(1 for c in with_sub
              if sum(1 for p in c.values.sub_places if stats.is_number(c.places.get(p))) / len(c.values.sub_places)
              < trust.LOW_COVERAGE)
    if not low:
        return None
    t = fd._Text()
    level_word = "states" if with_sub[0].values.level == "state" else "districts"
    verb = "has" if low == 1 else "have"
    sentence = (f"{t.count(low, 'low_coverage')} of {t.count(len(with_sub), 'indicators')} "
                f"indicators {verb} values for fewer than half the {level_word}.")
    return Insight("coverage", sentence, t.numbers, 0.4 + 0.5 * (low / len(with_sub)),
                   [c.fid for c in with_sub])


def overall(cands: list[fd.Candidate], scope: Scope, previous_label: str | None,
            dismissed: set[str]) -> list[dict]:
    """Up to 6 cross-indicator overall insights, highest score first."""
    usable = [c for c in cands if readable(c.label)]
    if not usable:
        return []
    found: list[Insight] = []

    for f in fd.behind_on_many(usable, scope):
        if fd.dismiss_key(f) not in dismissed:
            nums = [n for n in f.numbers if n["text"] in f.sentence]
            found.append(Insight("behind_on_many", f.sentence, nums, f.score, list(f.figures)))

    best_many = _best_on_many(usable)
    if best_many is not None:
        found.append(best_many)

    mt = [f for f in fd.moves_together(usable, scope) if fd.dismiss_key(f) not in dismissed]
    mt.sort(key=lambda f: (-round(f.score, 9), f.key))
    for f in mt[:2]:
        nums = [n for n in f.numbers if n["text"] in f.sentence]
        found.append(Insight("moves_together", f.sentence, nums, f.score, list(f.figures)))

    for item in (_momentum(usable, scope, previous_label),
                 _against_parent(usable, scope),
                 _coverage_insight(usable)):
        if item is not None:
            found.append(item)

    found.sort(key=lambda i: (-round(i.score, 9), i.type, i.sentence))
    return [i.public() for i in found[:OVERALL_MAX]]


def _furthest_behind_for_place(cands: list[fd.Candidate], place: str,
                               scope: Scope) -> tuple[fd.Candidate, float, float] | None:
    best: tuple[float, fd.Candidate, float, float] | None = None
    for c in cands:
        if c.meaning.kind != "rate" or place not in c.rankable:
            continue
        val = c.rankable[place]
        ref = c.values.overall.get(c.fid)
        if not stats.is_number(ref) or _is_flagged_scalar(c, ref):
            continue
        d = val - ref
        if round(d, 1) == 0:
            continue
        is_behind = (d < 0) if c.meaning.direction == "up" else (d > 0)
        if not is_behind:
            continue
        rel = abs(d) / (abs(ref) or 1.0)
        if best is None or rel > best[0]:
            best = (rel, c, val, ref)
    return None if best is None else best[1:]


def _focus_places_and_district(cands: list[fd.Candidate], scope: Scope,
                               previous_label: str | None) -> tuple[list[dict], dict | None]:
    directed = sorted((c for c in cands if c.directed and len(c.rankable) >= rules.MIN_PLACES), key=lambda c: c.fid)
    min_needed = 1 if scope.district else fd.MANY
    if len(directed) < min_needed:
        return [], None

    of_map: dict[str, int] = {}
    behind_map: dict[str, int] = {}
    prev_map: dict[str, int] = {}
    worse_map: dict[str, int] = {}
    shortfall_shares: dict[str, list[float]] = {}

    for c in directed:
        scores = rules.percentile_scores(c.rankable, c.meaning.direction)
        for p, s in scores.items():
            of_map[p] = of_map.get(p, 0) + 1
            if s <= fd.BOTTOM_FIFTH * 100:
                behind_map[p] = behind_map.get(p, 0) + 1

        if not any(f.type == "no_period" for f in c.flags) and c.values.prev_mode.get(c.fid) is not None:
            deltas, prev = fd._deltas(c)
            for p, d in deltas.items():
                prev_map[p] = prev_map.get(p, 0) + 1
                if d != 0 and (d > 0) != (c.meaning.direction == "up") and fd._big_enough(c, d, prev[p]):
                    worse_map[p] = worse_map.get(p, 0) + 1

        if c.meaning.direction == "up" and c.figure.unit == "%" and c.base_places:
            short = fd._shortfall(c)
            total = sum(short.values())
            if total > 0:
                for p in scores:
                    shortfall_shares.setdefault(p, []).append(short.get(p, 0.0) / total)

    if scope.district:
        p = scope.district
        of = of_map.get(p, 0)
        if of == 0:
            return [], None
        behind = behind_map.get(p, 0)
        worse = worse_map.get(p, 0)
        with_prev = prev_map.get(p, 0)
        t = fd._Text()
        if behind > 0 and worse > 0:
            when = f" since {previous_label}" if previous_label else ""
            sentence = (f"{p} is in the bottom fifth of {scope.state}'s districts on "
                        f"{t.count(behind, 'behind')} of {t.count(of, 'of')} indicators "
                        f"and got worse on {t.count(worse, 'worse')}{when}")
        elif behind > 0:
            sentence = (f"{p} is in the bottom fifth of {scope.state}'s districts on "
                        f"{t.count(behind, 'behind')} of {t.count(of, 'of')} indicators")
        elif worse > 0:
            when = f" since {previous_label}" if previous_label else ""
            sentence = (f"{p} got worse on {t.count(worse, 'worse')} of "
                        f"{t.count(with_prev, 'of')} indicators among {scope.state}'s districts{when}")
        else:
            sentence = (f"{p} is not in the bottom fifth of {scope.state}'s districts "
                        f"on any of {t.count(of, 'of')} indicators")
        fb = _furthest_behind_for_place(directed, p, scope)
        if fb is not None:
            fc, fval, fref = fb
            sentence += (f"; furthest behind on {fc.label} "
                         f"({t.value(fval, fc.figure.unit, p)} against {t.value(fref, fc.figure.unit, scope.state)} "
                         f"for {scope.state})")
        return [], {"sentence": sentence + ".", "numbers": t.numbers}

    w_behind, w_worse, w_short = FOCUS_WEIGHTS
    items: list[dict] = []
    for p, of in of_map.items():
        behind = behind_map.get(p, 0)
        worse = worse_map.get(p, 0)
        with_prev = prev_map.get(p, 0)
        if behind < FOCUS_MIN_REASONS and worse < FOCUS_MIN_REASONS:
            continue
        shares = shortfall_shares.get(p)
        short_term = sum(shares) / len(shares) if shares else 0.0
        score = (w_behind * (behind / of)
                 + w_worse * (worse / with_prev if with_prev else 0.0)
                 + w_short * short_term)
        if score < FOCUS_MIN_SCORE:
            continue

        t = fd._Text()
        clauses = []
        if behind > 0:
            clauses.append(f"in the bottom fifth on {t.count(behind, 'behind')} of {t.count(of, 'of')} indicators")
        if worse > 0:
            when = f" since {previous_label}" if previous_label else ""
            clauses.append(f"worse on {t.count(worse, 'worse')}{when}")
        sentence = f"{p}: " + " and ".join(clauses)
        fb = _furthest_behind_for_place(directed, p, scope)
        if fb is not None:
            fc, fval, fref = fb
            sentence += (f"; furthest behind on {fc.label} "
                         f"({t.value(fval, fc.figure.unit, p)} against {t.value(fref, fc.figure.unit, scope.name)} "
                         f"for {scope.name})")
        items.append({
            "place": p,
            "score": round(score, 4),
            "behind": behind,
            "of": of,
            "worse": worse if with_prev else None,
            "sentence": sentence + ".",
            "numbers": t.numbers,
            "filter": rules.filter_for_place(directed[0].values, scope.state, p),
        })

    items.sort(key=lambda it: (-round(it["score"], 9), -it["behind"], -(it["worse"] or 0), it["place"]))
    return items[:FOCUS_PLACES], None


def _focus_indicators(cands: list[fd.Candidate], scope: Scope, previous_label: str | None) -> list[dict]:
    scored: list[tuple[float, str, dict]] = []
    parent_name = scope.state if scope.district else "India"

    for c in cands:
        if not c.directed:
            continue
        val = rules.scope_value(c.values, scope, c.fid)
        if _is_flagged_scalar(c, val, scope.district if scope.district else None):
            continue

        behind_gap = 0.0
        parent_val = None
        if not scope.is_india and c.meaning.kind == "rate":
            parent_val = c.values.overall.get(c.fid) if scope.district else c.values.parent.get(c.fid)
            if stats.is_number(parent_val) and not _is_flagged_scalar(c, parent_val):
                d = val - parent_val
                if round(d, 1) != 0 and ((d < 0) if c.meaning.direction == "up" else (d > 0)):
                    behind_gap = abs(d) / (abs(parent_val) or 1.0)

        worse_rel = 0.0
        worse_delta = None
        if not any(f.type == "no_period" for f in c.flags) and c.values.prev_mode.get(c.fid) is not None:
            _, prev = _scope_val_and_prev(c, scope)
            if prev is not None:
                delta = change_of(val, prev, c.figure.change_kind)
                if delta is not None and round(delta, 1) != 0:
                    if (delta < 0) if c.meaning.direction == "up" else (delta > 0):
                        worse_rel = abs(val - prev) / (abs(prev) or 1.0)
                        worse_delta = delta

        score = max(behind_gap, worse_rel)
        if score <= 0:
            continue

        t = fd._Text()
        clauses = []
        if behind_gap > 0 and parent_val is not None:
            gap_txt, _ = fd._gap(c, val, parent_val, t)
            clauses.append(f"{gap_txt} behind {parent_name}")
        if worse_delta is not None:
            chg_txt = t.num(fmt.change(worse_delta, c.figure.unit, c.figure.change_kind),
                            round(worse_delta, 1), "change")
            when = f" since {previous_label}" if previous_label else ""
            clauses.append(f"got worse ({chg_txt}){when}")

        if scope.district:
            sibs, my_place, unit_word = c.rankable, scope.district, "districts"
        elif scope.state:
            sib_raw = c.values.parent_places.get(c.fid, {}) or {}
            sibs = trust.rankable(sib_raw, trust.place_flags(c.meaning, c.figure.unit, sib_raw))
            my_place, unit_word = scope.state, "states"
        else:
            sibs, my_place, unit_word = {}, None, ""
        if my_place in sibs and len(sibs) >= rules.MIN_PLACES:
            ordered = rules.best_first(sibs, c.meaning.direction)
            if ordered[-1][0] == my_place:
                word = "lowest" if c.meaning.direction == "up" else "highest"
                clauses.append(f"the {word} of {t.count(len(sibs), 'places')} {unit_word}")

        joined = clauses[0] if len(clauses) == 1 else (
            f"{', '.join(clauses[:-1])} and {clauses[-1]}" if len(clauses) > 2 else " and ".join(clauses))
        scored.append((score, c.fid, {"figure": c.fid, "sentence": f"{c.label}: {joined}.", "numbers": t.numbers}))

    scored.sort(key=lambda x: (-round(x[0], 9), x[1]))
    return [item for _, _, item in scored[:FOCUS_INDICATORS]]


def focus(cands: list[fd.Candidate], scope: Scope, previous_label: str | None) -> dict:
    """Places (or the district itself) and indicators needing attention."""
    usable = [c for c in cands if readable(c.label)]
    places, district = _focus_places_and_district(usable, scope, previous_label)
    indicators = _focus_indicators(usable, scope, previous_label)
    return {"places": places, "indicators": indicators, "district": district}


PROJECTIONS_MAX = 4


def _without_duplicates(cands: list[fd.Candidate]) -> list[fd.Candidate]:
    """Drop a figure built on the same column or concept as an earlier one (a card and its HMIS
    column are one indicator): it would repeat the block and pair with itself in `overall`."""
    kept: list[fd.Candidate] = []
    for c in cands:
        if not any(fd.near_duplicate(k, c, None) for k in kept):
            kept.append(c)
    return kept


def build(cands: list[fd.Candidate], scope: Scope,
          trends: dict[str, list[tuple[str, str, float | None]]], *,
          latest: bool, previous_label: str | None, dismissed: set[str],
          main_indicator: str | None = None, has_full_periods: bool = True) -> dict:
    """Build the opt-in `insights` section of `dashboard.service.view()`."""
    readable_cands = [c for c in cands if readable(c.label)]
    unnamed = len(cands) - len(readable_cands)
    readable_cands = _without_duplicates(readable_cands)

    blocks: list[dict] = []
    projs: list[dict] = []
    for c in readable_cands:
        t = trends.get(c.fid, [])
        if len(blocks) < INDICATOR_BLOCKS:
            b = indicator_block(c, scope, t, latest=latest, previous_label=previous_label)
            if b is not None:
                blocks.append(b)
                if b["projection"] is not None:
                    projs.append(b["projection"])
        else:
            res = _projection_data(c, t, latest=latest)
            if res is not None:
                projs.append(res[1])

    projs.sort(key=lambda p: (
        p["figure"] != main_indicator if main_indicator else False,
        -(p["r2"] * p["n"]),
        p["figure"],
    ))

    notes: list[str] = []
    if unnamed > 0:
        notes.append(f"{unnamed} {'figure has' if unnamed == 1 else 'figures have'} "
                     "no readable name yet; rename them in Website tables.")
    if not latest and has_full_periods:
        notes.append("Projections are shown for the latest full period only.")

    return {
        "overall": overall(readable_cands, scope, previous_label, dismissed),
        "focus": focus(readable_cands, scope, previous_label),
        "indicators": blocks,
        "projections": projs[:PROJECTIONS_MAX],
        "notes": notes,
    }
