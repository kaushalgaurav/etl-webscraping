"""One build of one data of a sector (spec §5.3): reworked from all its own files, by itself. No other
data of the sector is read or touched.

It runs as job `sector_build` (app/modules/jobs/service.py) on the single forecast worker. Order:
read the files → unusual years → sums → the assistant's answers (names only) → contains and ratio
arrows → pattern arrows → estimates → save. Every number is written under the
job's id; only when the build is done does the data switch to it (one commit), and the previous
build's numbers are then deleted, so the dashboard never shows a half-finished build. A file that
can't be read is skipped with its reason; a step that fails leaves its part empty with a reason
(the build ends `partial`); a build fails only when no table at all could be read.
"""
from __future__ import annotations

import logging
from datetime import date

import pandas as pd
from sqlalchemy import insert

from app.core.log import get_logger
from app.models import Job
from app.models.sectors import SecData, SecFile, SecSector, SecValue
from app.modules.sectors import arrows, assistant, estimates, figures as figure_rules, national, patterns, reading, unusual, whatif
from app.modules.uploads import storage
from app.models.web_base import parse_key

log = get_logger(__name__)
CHUNK = 5000


def today() -> date:
    return date.today()


def _read(db, data: SecData, helper) -> tuple[list[SecFile], list[figure_rules.SourceFile], dict[int, dict]]:
    files = (db.query(SecFile).filter_by(data_id=data.id, status="uploaded")
             .order_by(SecFile.uploaded_at, SecFile.id).all())
    sources, unreadable = [], {}
    for order, f in enumerate(files):
        try:
            tables = reading.read_tables(f.name, storage.read_bytes(f), helper)
        except Exception as exc:  # noqa: BLE001 - one bad file never stops the others
            log.warning("sector data %s: could not read %s: %s", data.key, f.name, exc)
            tables = []
            unreadable[f.id] = {"tables": 0, "used": 0, "reason": f"could not be read ({type(exc).__name__})"}
        if not tables and f.id not in unreadable:
            unreadable[f.id] = {"tables": 0, "used": 0, "reason": "no table could be read from this file"}
        sources.append(figure_rules.SourceFile(f.name, order, tables))
    return files, sources, unreadable


def _place_summary(places: dict[str, dict]) -> dict:
    places = {n: p for n, p in places.items() if not p.get("made")}      # those the files name
    levels: dict[str, int] = {}
    for p in places.values():
        levels[p["level"]] = levels.get(p["level"], 0) + 1
    return {"count": len(places), "matched": sum(1 for p in places.values() if p["level"] != "other"),
            "not_matched": sorted(n for n, p in places.items() if p["level"] == "other"), "levels": levels}


def _years(values: pd.DataFrame) -> dict | None:
    v = values[values["period"].notna()].drop_duplicates("period").sort_values("start_year")
    if v.empty:
        return None
    return {"first": v["period"].iloc[0], "last": v["period"].iloc[-1], "count": int(len(v))}


def _on_map(places: dict[str, dict]) -> None:
    """A map is drawn when ≥ 60% of the places are Indian states or districts (spec §5.11)."""
    mappable = [p for p in places.values() if p["level"] in ("state", "district")]
    share = len(mappable) / max(1, len(places))
    for p in places.values():
        p["on_map"] = share >= 0.6 and p["level"] in ("state", "district")


def _warnings(tables: list[dict]) -> list[str]:
    """What people must know before they trust the dashboard: sheets that were not read, and what is
    missing in those that were. A sheet that only repeats another one is no news."""
    where = lambda t: f"{t['file']}, {t['sheet']}" if t["sheet"] else t["file"]  # noqa: E731
    out: dict[str, list[str]] = {}
    for t in tables:
        if t["used"]:
            for w in t["warnings"]:
                out.setdefault(w, []).append(where(t))
        elif t["reason"] and not t["reason"].startswith("a view of"):
            out.setdefault(f"Not read: {t['reason']}.", []).append(where(t))
    return [f"{', '.join(files[:3])}{f' and {len(files) - 3} more' if len(files) > 3 else ''}: {w}"
            for w, files in out.items()]


def _by_figure(learned: list[dict]) -> dict[str, list[dict]]:
    out: dict[str, list[dict]] = {}
    for a in learned:
        out.setdefault(a["to"], []).append(
            {"figure": a["from"], **{k: a[k] for k in ("scale", "strength", "low", "high", "widest")}})
    return out


def build_model(assembled, found, links, learned, result, notes: list[str]) -> dict:
    figs = assembled.figures
    ordered = assembled.values[assembled.values["period"].notna()].sort_values("start_year")
    periods = ordered.drop_duplicates(["figure_key", "period"]).groupby("figure_key")["period"].apply(list)
    counts = assembled.values.groupby(["figure_key", "place"]).size()
    flagged = assembled.values[assembled.values["unusual"].astype(bool)] if "unusual" in assembled.values else assembled.values.iloc[0:0]
    odd = {k: list(dict.fromkeys(zip(g["source"], g["period"]))) for k, g in flagged.groupby("figure_key")}
    for key, f in figs.items():
        f["periods"] = periods.get(key, [])
        mine = counts.get(key)
        f["top_place"] = ("India" if mine is not None and "India" in mine.index
                          else (mine.idxmax() if mine is not None and len(mine) else None))
        f["sum_of"] = links.totals.get(key)
        mine = odd.get(key, [])
        f["unusual"] = {"years": sorted({p for _s, p in mine}),
                        "note": found.of(mine[0][0]).note if found and mine else None}
        info = (result.figures.get(key) if result else None) or {}
        f["estimate"] = {k: info.get(k) for k in ("method", "winner", "misses", "points", "q", "miss_kind",
                                                  "pooled", "reason", "steps", "years", "less_certain")}
    _on_map(assembled.places)
    named = lambda k: figs[k]["name"] if k in figs else k  # noqa: E731
    summary = {
        "tables": [{k: t[k] for k in ("file", "sheet", "layout", "used", "reason", "period_from", "place_from",
                                      "roles", "notes")} for t in assembled.tables],
        "warnings": _warnings(assembled.tables),
        "figures": {"count": len(figs), "names": [f["name"] for f in list(figs.values())[:50]]},
        "places": _place_summary(assembled.places),
        "years": _years(assembled.values),
        "unusual": {"years": found.years if found else [], "note": found.note if found else None},
        "arrows": [{"from": named(a["from"]), "to": named(a["to"]), "kind": a["kind"],
                    "rows_tested": a["rows_tested"], "rows_holding": a["rows_holding"]} for a in links.arrows]
                  + [{"from": named(a["from"]), "to": named(a["to"]), "kind": "pattern", "rows_tested": a["rows"],
                      "rows_holding": None, "text": whatif.pattern_words(figs, a, named(a["from"]), named(a["to"]))}
                     for a in learned],
        "estimates": [{"figure": f["name"], "method": f["estimate"]["method"], "winner": f["estimate"]["winner"],
                       "typical_miss": (f["estimate"]["misses"] or {}).get(f["estimate"]["winner"])
                       if f["estimate"]["winner"] else None, "reason": f["estimate"]["reason"],
                       "less_certain": sorted(f["estimate"]["less_certain"] or {})}
                      for f in figs.values()],
        "notes": notes,
    }
    return {"figures": figs, "places": assembled.places, "arrows": [*links.arrows, *learned], "totals": links.totals,
            "contains": links.contains, "ratios": links.ratios, "formulas": links.formulas, "patterns": _by_figure(learned),
            "unusual": {"years": found.years if found else [], "note": found.note if found else None,
                        "directions": found.directions if found else {}},
            "summary": summary}


def _insert(db, job_id: str, rows: pd.DataFrame, kind: str) -> None:
    if rows.empty:
        return
    frame = rows.assign(job_id=job_id, kind=kind)
    cols = ["job_id", "figure_key", "place", "period", "start_year", "value", "low", "high", "kind",
            "unusual", "source", "method"]
    for c in cols:
        if c not in frame:
            frame[c] = None
    frame = frame[cols]
    for i in range(0, len(frame), CHUNK):            # a chunk at a time: millions of dicts at once won't fit
        part = frame.iloc[i:i + CHUNK].astype(object)
        part = part.where(part.notna(), None)
        part["unusual"] = part["unusual"].map(bool)
        db.execute(insert(SecValue.__table__), part.to_dict("records"))


def _switch(db, data: SecData, job_id: str | None, model: dict | None) -> None:
    """Show this build (or nothing) and drop the previous build's numbers, in the caller's commit."""
    old = data.current_job_id
    data.current_job_id, data.model, data.about = job_id, model, about(model)
    if old and old != job_id:
        db.query(SecValue).filter(SecValue.job_id == old).delete(synchronize_session=False)


def about(model: dict | None) -> dict | None:
    """What the sector's list says of a data, kept apart so the list never loads whole models."""
    if not model:
        return None
    s = model["summary"]
    years = s.get("years") or {}
    return {"figures": s["figures"]["count"], "places": s["places"]["count"], "first": years.get("first"),
            "last": years.get("last")}


GONE = {"status": "failed", "error": "This data no longer exists."}


def run(db, job: Job, data_key: str, progress) -> dict:
    """Build one data; returns the job's result ({status: succeeded | partial | failed, …})."""
    data = db.query(SecData).filter_by(external_id=parse_key(data_key)).first()
    sector = db.get(SecSector, data.sector_id) if data is not None else None
    if sector is None or data.deleted_at is not None:
        return GONE
    progress("reading files")
    cache = dict(sector.assistant_answers or {})
    helper = assistant.Reader(data.topic, cache)
    files, sources, unreadable = _read(db, data, helper)
    assembled = figure_rules.assemble(sources)
    for f in files:
        mine = [t for t in assembled.tables if t["file"] == f.name]
        f.read_result = unreadable.get(f.id) or {
            "tables": len(mine), "used": sum(1 for t in mine if t["used"]),
            "reason": None if any(t["used"] for t in mine) else
            ("; ".join(sorted({t["reason"] for t in mine if t["reason"]})) or None)}
    if not files:                        # every file deleted: the data is empty again
        _switch(db, data, None, None)
        db.commit()
        return {"status": "succeeded", "note": "no files"}
    if assembled.values.empty:
        # The previous dashboard stays only while every file behind it is still there: numbers from
        # a deleted or replaced file are never left on screen.
        live = {f.id for f in files}
        if any(fid not in live for fid in (data.model or {}).get("files", [])):
            _switch(db, data, None, None)
        db.commit()
        why = _warnings(assembled.tables)
        return {"status": "failed", "error": " ".join(["No table in these files could be read.", *why[:3]])}
    notes = list(assembled.notes)
    partial = False
    values = assembled.values.copy()

    found = None
    progress("finding unusual years")
    try:
        found = unusual.find(values)
        values["unusual"] = unusual.flags(values, found)
    except Exception as exc:  # noqa: BLE001
        log.exception("sector data %s: unusual years failed", data.key)
        notes.append(f"Unusual years could not be checked ({type(exc).__name__}).")
        values["unusual"], partial = False, True

    progress("finding links between figures")
    try:
        sums = arrows.find_sums(assembled.figures, values)
    except Exception as exc:  # noqa: BLE001
        log.exception("sector data %s: sums failed", data.key)
        notes.append(f"Links between figures could not be found ({type(exc).__name__}).")
        sums, partial = arrows.Sums(), True

    progress("classifying figures")
    figs = assembled.figures
    answered, unread = helper.complete, helper.unread
    try:
        picked = assistant.units(figs, values, data.topic, cache)
        for key, unit in picked.answers.items():         # shown only: a figure's key never changes
            figs[key]["unit"] = unit
        meanings = assistant.classify(figs, data.topic, cache)
        for key, m in meanings.answers.items():
            figs[key].update(m)
        answered = answered and picked.complete and meanings.complete
        unread += picked.unread + meanings.unread
    except Exception as exc:  # noqa: BLE001
        log.exception("sector data %s: classifying figures failed", data.key)
        notes.append(f"Figures could not be classified ({type(exc).__name__}).")
        partial, answered = True, False

    links = arrows.Links(totals=sums.totals, arrows=sums.arrows)
    try:
        pairs = arrows.contains_candidates(figs, values, sums)
        parts = assistant.part_of([p.question for p in pairs], data.topic, cache)
        ratios = arrows.find_ratios(figs, values, sums)
        links = arrows.link(figs, values, sums, [p for p in pairs if parts.answers.get(p.question)], ratios,
                            arrows.find_formulas(figs, values, sums, ratios))
        answered, unread = answered and parts.complete, unread + parts.unread
    except Exception as exc:  # noqa: BLE001
        log.exception("sector data %s: links between figures failed", data.key)
        notes.append(f"Some links between figures could not be found ({type(exc).__name__}).")
        partial, answered = True, False

    progress("looking for patterns")
    learned: list[dict] = []
    try:
        def known_ways(pairs: list[tuple[str, str]]) -> set[tuple[str, str]]:
            nonlocal answered, unread
            named = {(x, y): (figs[x]["name"], figs[y]["name"]) for x, y in pairs}
            ways = assistant.can_affect(list(named.values()), data.topic, cache)
            answered, unread = answered and ways.complete, unread + ways.unread
            return {p for p, names in named.items() if ways.answers.get(names)}

        learned, whole = patterns.find(figs, assembled.places, values, links, known_ways)
        if not whole:
            notes.append("This data has too many pairs of figures to test them all for patterns: the ones that move "
                         "most closely together were tested.")
    except Exception as exc:  # noqa: BLE001
        log.exception("sector data %s: patterns failed", data.key)
        notes.append(f"Patterns between figures could not be looked for ({type(exc).__name__}).")
        partial = True                                   # a fault of ours: asking again would not help
    if unread:
        notes.append(f"{unread} names could not be read by the assistant and are treated as not classified.")
    sector.assistant_answers = cache

    try:
        values = national.add(figs, assembled.places, values, links.totals)
    except Exception as exc:  # noqa: BLE001
        log.exception("sector data %s: India from its states failed", data.key)
        notes.append(f"India could not be worked out from the states ({type(exc).__name__}).")
        partial = True

    progress("estimating the coming years")
    result = None
    try:
        result = estimates.run(assembled.figures, values, sums.totals, today=today())
        notes += result.notes
        partial = partial or result.partial
    except Exception as exc:  # noqa: BLE001
        log.exception("sector data %s: estimates failed", data.key)
        notes.append(f"The estimates could not be made ({type(exc).__name__}).")
        partial = True

    progress("saving")
    assembled.values = values
    model = build_model(assembled, found, links, learned, result, notes)
    model["files"] = [f.id for f in files]
    model["missing_answers"] = not answered
    model["summary"]["classification"] = {"complete": answered, "note": None if answered else assistant.WAITING}
    db.refresh(data, ["deleted_at"])
    if data.deleted_at is not None:                  # deleted while it was being built
        db.commit()
        return GONE
    _insert(db, job.id, values, "actual")
    if result is not None:
        _insert(db, job.id, result.rows.assign(unusual=False, source=None), "estimate")
    _switch(db, data, job.id, model)
    db.commit()
    return {"status": "partial" if partial else "succeeded"}
