"""The web of links between a sector's figures, as a table panel (spec §5.11): the portal's chart box
has no arrow diagram. One row per link, with fixed wording, grouped by the step of what it leads to."""
from __future__ import annotations

from app.modules.sectors import dashboard, formulas
from app.modules.sectors.assistant import STEPS
from app.modules.sectors.whatif import pattern_words, short_names

COLUMNS = [{"key": "step", "label": "Step"}, {"key": "from", "label": "From"}, {"key": "to", "label": "To"},
           {"key": "kind", "label": "Kind"}, {"key": "text", "label": "How they are linked"}]


def web(build: dashboard.Build) -> dict:
    model = build.model
    figs = model.get("figures", {})
    arrows = [a for a in model.get("arrows", []) if a["from"] in figs and a["to"] in figs]
    short = short_names(build, {k for a in arrows for k in (a["from"], a["to"])})
    rows = []
    for a in arrows:
        if a["kind"] == "pattern":
            step = figs[a["to"]].get("step")
            rows.append({"step": (step or "not sure").capitalize(), "from": short[a["from"]], "to": short[a["to"]],
                         "kind": "Pattern", "kind_key": "pattern", "from_keys": [a["from"]], "to_key": a["to"],
                         "text": pattern_words(figs, a, short[a["from"]], short[a["to"]])
                         + f" Seen at {a['places']} places over {a['years']} years.",
                         "_order": STEPS.index(step) if step in STEPS else len(STEPS)})
            continue
        start, end, froms = short[a["from"]], short[a["to"]], [a["from"]]
        if a["kind"] == "ratio":
            if a["role"] != "numerator":
                continue                                    # both counts are told in the numerator's row
            base = model["ratios"][a["to"]]["denominator"]
            froms.append(base)
            times = "" if a["k"] == 1 else f" × {a['k']:,}"
            text = f"{end} = {start} ÷ {short[base]}{times}."
            start = f"{start}, {short[base]}"
        elif a["kind"] in ("product", "weighted"):
            f = model["formulas"][a["to"]]
            if a["from"] != f["inputs"][0]:
                continue                                    # one row tells the whole formula
            froms, start = list(f["inputs"]), ", ".join(short[i] for i in f["inputs"])
            text = f"{end} = {formulas.words(f, short)}."
        elif a["kind"] == "sum":
            text = f"{start} is one of the parts that add up to {end}."
        else:
            text = f"{start} is part of {end}: when it changes, the bigger figure changes by the same amount."
        held = f"{a['rows_holding']:,} of {a['rows_tested']:,}" if a["rows_holding"] != a["rows_tested"] else f"{a['rows_tested']:,}"
        step = figs[a["to"]].get("step")
        rows.append({"step": (step or "not sure").capitalize(), "from": start, "to": end, "kind": "Exact",
                     "kind_key": a["kind"], "text": f"{text} Checked on {held} rows.", "from_keys": froms, "to_key": a["to"],
                     "_order": STEPS.index(step) if step in STEPS else len(STEPS)})
    rows.sort(key=lambda r: (r.pop("_order"), r["kind"], r["to"], r["kind_key"], r["from"]))
    panel = dashboard._panel("web.links", "links", "How the figures are linked", "exact links hold on the files' own numbers; patterns are what usually went together, not proof",
                             figures=sorted({k for r in rows for k in (*r["from_keys"], r["to_key"])}), rows=rows, size="full")
    panel["columns"] = COLUMNS
    return {"panel": panel, "note": None if rows else "No links between figures were found in this data's files.",
            "meta": {"build_id": build.id, "built_at": build.finished_at, "build_status": build.status}}
