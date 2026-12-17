"""Match Sambodhi's template indicators (constants/kpi_catalog.tsv) to a survey's figures.

Rules first (this module), then the assistant for what's left (`assistant_matches`). Both go
through `rule_ok`: the same kind of number (% / per-N rate / count, read from the names since
187 indicators carry no unit) and no clash of survey rounds (an NFHS-4 indicator never takes a
figure from an NFHS-5 file). A plain year in the name does not block: the match carries a
`year_note`. The model only pairs names; it never sees a value.
Spec: docs/superpowers/specs/2026-12-17-dynamic-kpis-design.md §5.4.
"""
from __future__ import annotations

import difflib
import logging
import re
from dataclasses import dataclass, field

from pydantic import BaseModel, Field

from app.llm import client as llm
from app.llm.jsonreply import json_reply
from app.modules.kpi.template_store import Match

log = logging.getLogger(__name__)

SAME_KIND_SCORE = 0.85      # names this alike match when both kinds are known and agree
UNKNOWN_KIND_SCORE = 0.95   # ...near-exact when either kind can't be read
TIE_MARGIN = 0.02           # two figures this close to the best: no clear match, none taken

_IDENTITY = re.compile(r"^\s*(state|district|block|sub[- ]?district|village|ward|town)s?"
                       r"(\s*(name|/\s*ut))?\s*$", re.I)
_PER = re.compile(r"\bper\s*(1|10|100)[,\d]*\b|\bper\s*(thousand|lakh|million)\b", re.I)
_PCT = re.compile(r"%|\bper\s*cent|\bpercent(age)?\b|\bproportion\b", re.I)
_COUNT = re.compile(r"\b(number|no|count|total)\b\.?", re.I)
_ROUND = re.compile(r"\bnfhs\s*[- ]?\s*(\d)\b", re.I)
_CENSUS = re.compile(r"\bcensus\s*[- ]?\s*(20\d\d|19\d\d)\b", re.I)
_RANGE = re.compile(r"\b((?:19|20)\d\d)\s*[-–]\s*(\d{2,4})\b")
_YEAR = re.compile(r"\b(?:19|20)\d\d\b")
_NOISE = re.compile(
    r"\bnfhs\s*[- ]?\s*\d\b|\bcensus\s*[- ]?\s*\d{4}\b|\bhmis\b|\breference period\b.*$|"
    r"\bpercentage of\b|\bpercent of\b|\bnumber of\b|\bno\.? of\b|\btotal\b", re.I)
_STOP = {"of", "the", "in", "a", "an", "and", "to", "for", "by", "who", "during", "at", "on",
         "level", "district", "state", "overall", "india", "with", "from", "is", "are", "as"}


@dataclass
class Candidate:
    """A survey figure as matching sees it: names and kind only, never a value."""
    figure_id: str
    key: str                       # the Dashboard's stable figure key
    label: str                     # its readable name (meaning label)
    unit: str
    kind: str                      # count | rate
    context: str = ""              # table / file / site name: carries "NFHS-5" etc.
    years: set[str] = field(default_factory=set)


def unit_kind(text: str) -> str | None:
    """"pct", "per" (a rate per 1,000 / lakh…), "count", or None when the name doesn't say."""
    if _PER.search(text):
        return "per"
    if _PCT.search(text):
        return "pct"
    if _COUNT.search(text):
        return "count"
    return None


def _candidate_kind(c: Candidate) -> str | None:
    unit = (c.unit or "").strip().lower()
    if unit == "%" or unit == "pp":
        return "pct"
    if unit.startswith("per"):
        return "per"
    if not unit and c.kind == "count":
        return "count"
    return unit_kind(c.label)


def rounds(text: str) -> set[str]:
    """Survey rounds a text names: {"NFHS-5"}, {"Census 2011"}…"""
    out = {f"NFHS-{m.group(1)}" for m in _ROUND.finditer(text)}
    out |= {f"Census {m.group(1)}" for m in _CENSUS.finditer(text)}
    return out


def _ranges(text: str) -> list[tuple[str, str]]:
    """(as written, normalised) for each year or year range in a text."""
    out, used = [], []
    for m in _RANGE.finditer(text):
        start, end = m.group(1), m.group(2)
        end = start[:4 - len(end)] + end if len(end) < 4 else end
        out.append((m.group(0).replace(" ", ""), f"{start}-{end}"))
        used.append(m.span())
    for m in _YEAR.finditer(text):
        if not any(a <= m.start() < b for a, b in used):
            out.append((m.group(0), m.group(0)))
    return out


def written_year(text: str) -> str | None:
    """The first year or year range of a text as written ("2019-20")."""
    found = _ranges(text.replace("\n", " "))
    return found[0][0] if found else None


def years(text: str) -> set[str]:
    """Years a text names, normalised: "2019-20" -> "2019-2020", "2021" -> "2021"."""
    return {norm for _, norm in _ranges(text)}


def _same_year(a: str, b: str) -> bool:
    return a == b or a.split("-")[0] == b or b.split("-")[0] == a


def clean_name(name: str) -> str:
    """The words that name the thing: survey, round, year, unit and filler words removed."""
    text = re.sub(r"\([^)]*\)", " ", name.replace("\n", " "))
    text = _NOISE.sub(" ", text)
    text = re.sub(r"[^a-z0-9]+", " ", text.lower())
    words = [w for w in text.split() if w not in _STOP and not w.isdigit()]
    return " ".join(words)


def is_identity(entry: dict) -> bool:
    """State / District / Block name rows: places, not figures; never matched."""
    return bool(_IDENTITY.match(entry["name"].replace("\n", " ")))


def rule_ok(entry: dict, candidate: Candidate) -> bool:
    """The checks every match passes, rule or assistant: kinds don't clash, rounds don't clash."""
    if is_identity(entry):
        return False
    want, have = unit_kind(entry["name"]), _candidate_kind(candidate)
    if want and have and want != have:
        return False
    named = rounds(f"{entry['name']} {entry.get('template_source') or ''}")
    found = rounds(f"{candidate.label} {candidate.context}")
    nfhs_named = {r for r in named if r.startswith("NFHS")}
    nfhs_found = {r for r in found if r.startswith("NFHS")}
    return not (nfhs_named and nfhs_found and not (nfhs_named & nfhs_found))


def year_note(entry: dict, candidate: Candidate) -> str | None:
    """"Template asks for 2019-20; this value is for 2023-2024" when the figure has other years."""
    asked = _ranges(entry["name"].replace("\n", " "))
    if not asked or not candidate.years:
        return None
    if any(_same_year(norm, y) for _, norm in asked for y in candidate.years):
        return None
    latest = max(candidate.years, key=lambda y: (y.split("-")[0], y))
    return f"Template asks for {asked[0][0]}; this value is for {latest}"


def score(entry: dict, candidate: Candidate) -> float:
    a, b = clean_name(entry["name"]), clean_name(candidate.label)
    if not a or not b:
        return 0.0
    return difflib.SequenceMatcher(None, a, b).ratio()


def rule_matches(entries: list[dict], candidates: list[Candidate]) -> list[Match]:
    """One Match per entry with a clear best figure by name (thresholds above)."""
    out: list[Match] = []
    for entry in entries:
        if is_identity(entry):
            continue
        scored = sorted(((score(entry, c), c) for c in candidates if rule_ok(entry, c)),
                        key=lambda sc: -sc[0])
        if not scored:
            continue
        best, top = scored[0]
        known = unit_kind(entry["name"]) is not None and _candidate_kind(top) is not None
        if best < (SAME_KIND_SCORE if known else UNKNOWN_KIND_SCORE):
            continue
        if len(scored) > 1 and scored[1][0] >= best - TIE_MARGIN:
            continue
        evidence = "same name and unit" if best >= UNKNOWN_KIND_SCORE else "similar name, same unit"
        out.append(Match(entry["id"], top.key, "rule", evidence, year_note=year_note(entry, top)))
    return out


# --- the assistant: pairs names the rules left open ------------------------------------

PURPOSE = "kpi_template_match"
MAX_PER_CALL = 60
MAX_FIGURES = 150
SYSTEM = (
    "You pair indicators from a public-sector report template with figures one survey has. "
    "Pair an indicator with a figure only when the figure measures the same thing: the same "
    "concept and the same kind of number (a percentage with a percentage, a count with a count, "
    "a rate per 1,000 with a rate per 1,000). Never pair on a shared word alone. A figure may "
    "fill several indicators; an indicator takes at most one figure. Leave an indicator out "
    "when no figure clearly measures it. You see names only, never values; never write numbers "
    "or values. Answer with the numbers shown (I<n> for indicators, F<n> for figures) and a "
    "short reason (under 15 words).")


class _Pair(BaseModel):
    indicator: int
    figure: int
    reason: str = Field(default="", max_length=200)


class _Reply(BaseModel):
    matches: list[dict] = []


def _figure_line(i: int, c: Candidate) -> str:
    return f"F{i} | {c.label} | {c.unit or '-'} | {c.context or '-'}"


def _indicator_line(i: int, e: dict) -> str:
    name = " ".join(e["name"].split())
    definition = " ".join((e.get("definition") or "").split())[:160]
    return f"I{i} | {name} | {definition or '-'}"


def assistant_matches(entries: list[dict], candidates: list[Candidate]) -> tuple[list[Match], int, bool] | None:
    """(matches, model calls, every call answered), or None when the assistant can't be used
    (no key, timeout, bad JSON on the first call). Every answer is checked: indices in range,
    `rule_ok`, one figure per indicator."""
    entries = [e for e in entries if not is_identity(e)]
    candidates = candidates[:MAX_FIGURES]
    if not entries or not candidates:
        return [], 0, True
    try:
        client = llm.get_client()
    except Exception as exc:  # noqa: BLE001 - no key: no assistant matches
        log.info("kpi_template_match: no assistant (%s)", exc)
        return None
    figures_text = "\n".join(_figure_line(i, c) for i, c in enumerate(candidates))
    out: list[Match] = []
    calls = 0
    for start in range(0, len(entries), MAX_PER_CALL):
        chunk = entries[start:start + MAX_PER_CALL]
        user = ("Indicators (I<n> | name | definition):\n"
                + "\n".join(_indicator_line(i, e) for i, e in enumerate(chunk))
                + "\n\nFigures (F<n> | name | unit | source):\n" + figures_text)
        try:
            calls += 1
            reply = json_reply(client, [{"role": "system", "content": SYSTEM},
                                        {"role": "user", "content": user}],
                               _Reply, reasoning="low", purpose=PURPOSE, max_tokens=4000)
        except Exception as exc:  # noqa: BLE001 - timeout, bad JSON: what came back so far stays
            log.warning("kpi_template_match: the assistant could not match indicators: %s", exc)
            return (out, calls, False) if out else None
        taken: set[str] = set()
        for item in reply.matches:
            try:
                pair = _Pair.model_validate(item)
            except Exception:  # noqa: BLE001 - one bad answer never spoils the rest
                continue
            if not (0 <= pair.indicator < len(chunk) and 0 <= pair.figure < len(candidates)):
                continue
            entry, cand = chunk[pair.indicator], candidates[pair.figure]
            if entry["id"] in taken or not rule_ok(entry, cand):
                continue
            taken.add(entry["id"])
            out.append(Match(entry["id"], cand.key, "assistant", pair.reason.strip() or "suggested by the assistant",
                             year_note=year_note(entry, cand)))
    return out, calls, True


def recipe_columns(formula: dict | None) -> list[str]:
    """The merged columns a template recipe (kpi_catalog.FORMULAS entry) reads."""
    if not formula:
        return []
    out: list[str] = []
    for key in ("column", "numerator", "denominator", "denominator_minuend", "denominator_subtrahend",
                "minuend", "subtrahend"):
        if formula.get(key):
            out.append(formula[key])
    out.extend(formula.get("columns") or [])
    return list(dict.fromkeys(out))
