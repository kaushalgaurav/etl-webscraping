"""One short check of a data answer before it is sent: does it answer every part of the
question, and does it say the cautions its data carried? (2026-12-08: "by what %" went
unanswered; a recording change was ranked as a real jump.) Numbers are not judged here:
the number guard does that.

Never blocks an answer: an unreadable or failed check lets the answer through.
"""
import json
import logging
import re

from app.llm.client import LlmUnavailable
from app.llm.jsonreply import strip_fences

log = logging.getLogger(__name__)

REVIEW = """You check an assistant's answer before it is sent. Don't judge whether its numbers are \
right (that is checked elsewhere). Mark it NOT complete only for a clear, specific failure of one item \
below, and say which; when unsure, it is complete. Check only:
1. Does it answer every part of the question? For example "did it rise or fall, and by what %" \
needs both the direction and the % change; "which states, and by how much" needs both. Saying \
plainly that the data can't answer a part counts as answering it.
{caution_check}{figure_check}{m}. If the question compares groups of places (e.g. high vs low, one set of districts against \
another), an answer giving only each group's overall figure and their difference is NOT complete: \
it also needs the spread inside the groups (the typical district, how many districts fall below a \
level, the weakest districts) and a sentence on what it means. Say exactly that if it is missing.
{l}. If it says the data doesn't have something (a figure, a year, a place), do the look-ups listed below \
back that up: searched with more than one wording, or a query that came back empty? If not, it is NOT \
complete: say "look again for <the thing>, with other words (e.g. population for a per-person rate)". \
If the figure is there for another year or period than the one asked, refusing is NOT complete: say \
"give it for the year it has, naming the year".
{n}. Does the answer itself (only the text between <answer> and </answer>) explain how it was worked \
out (queries, formulas, steps) when the user didn't ask how? If so, it is NOT complete: say "leave out how \
it was worked out".
{o}. Does any statement contradict the results below (which is bigger, how many, none or some, the \
order, a place a query picked out)? A query's own test (a > b) is exact. If so, NOT complete: say what \
the results show.
{p}. Does it give reasons or causes that nothing listed here shows (timing, rounding, \
duplicates, corrections)? If so, NOT complete: say "leave out reasons the data doesn't show".
{q}. If it says the data doesn't have what was asked, does it name the closest figure the data does \
have, with its value (e.g. hospital admissions when asked about discharges)? If a look-up found one and \
it doesn't, NOT complete: say "give the closest figure the data has".
{earlier}
Question: {question}

<answer>
{answer}
</answer>
{cautions}{figures}{rows}{lookups}
Reply with JSON only: {{"complete": true or false, "missing": "what is missing, in a few words, \
or empty"}}"""
FOLLOW_UP = ("Your answer is not right yet: {missing}. If that needs another figure or number, get it "
             "with the tools (work it out inside the query). Then reply with the whole answer, not only "
             "the changed part, and don't mention this check.")
SECONDS = 20  # the check and a second answer need about this much of the turn's time
ROWS_CHARS = 2500  # the result rows the check sees (2026-12-09: "2.23 million is below 1.73 million")


def result_rows(results: list[dict]) -> str:
    """The latest results' rows, short: what the answer's statements must agree with."""
    lines: list[str] = []
    for result in results[-4:]:
        for row in (result.get("rows") or [])[:25]:
            lines.append(json.dumps(row, ensure_ascii=False, default=str))
    text, out = "", []
    for line in lines:
        if len(text) + len(line) + 1 > ROWS_CHARS:
            break
        out.append(line)
        text = "\n".join(out)
    return text


def cautions(results: list[dict]) -> list[str]:
    out: list[str] = []
    for result in results:
        for caution in result.get("cautions") or []:
            if caution not in out:
                out.append(caution)
    return out


def _earlier(past: list[dict]) -> str:
    """The previous question and answer, so a follow-up ("and by what %?") reads right."""
    users = [m for m in past if m.get("role") == "user"]
    answers = [m for m in past if m.get("role") == "assistant" and m.get("content")]
    if not users:
        return ""
    text = f"\nThe previous question: {str(users[-1].get('content'))[:400]}"
    if answers:
        text += f"\nIts answer: {str(answers[-1].get('content'))[:400]}"
    return text + "\n"


def figures_used(results: list[dict]) -> list[str]:
    """The figures the answering look-ups read (only those that returned rows)."""
    out: list[str] = []
    for result in results:
        if result.get("rows"):
            for label in result.get("figures_used") or []:
                if label not in out:
                    out.append(label)
    return out


_SNAKE = re.compile(r"\b[a-z][a-z0-9]*(?:_[a-z0-9]+)+\b")
_SQL = re.compile(r"\bSELECT\b[\s\S]{1,400}?\bFROM\b")
# the data's own table names in words ("the state figures table", "the web table")
_TABLE_WORDS = re.compile(r"\b(?:state[ _]figures|web|hmis|places|figures)\s+tables?\b", re.IGNORECASE)
_FORMULA = re.compile(r"\b(?:SUM|AVG|COUNT|MEDIAN|NULLIF|COALESCE)\s*\(")  # written in capitals, as in SQL


def internal_names(answer: str, question: str, internal: list[str]) -> list[str]:
    """Names from the assistant's own look-ups (tables, columns, aliases) that the answer repeats
    and the user didn't write (2026-12-09: the model check mistook the look-ups for the answer
    and sent back 13 of 21 clean answers). Checked by code, not by the model."""
    known = {w for text in internal for w in _SNAKE.findall(text or "")}
    asked = set(_SNAKE.findall((question or "").lower()))
    found = [w for w in dict.fromkeys(_SNAKE.findall(answer or "")) if w in known and w not in asked]
    if _TABLE_WORDS.search(answer or "") and "table" not in (question or "").lower():
        found.append("table names")
    if (_SQL.search(answer or "") or _FORMULA.search(answer or "")) and not _SQL.search(question or ""):
        found.append("SQL")
    return found


def missing(client, question: str, answer: str, notes: list[str], past: list[dict],
            used: list[str] = (), lookups: list[str] = (), internal: list[str] = (),
            rows: str = "") -> str | None:
    """What the answer leaves out or gets wrong in kind, or None when it is fine (or the check failed)."""
    names = internal_names(answer, question, list(internal))
    named = (f"it names internal columns or code ({', '.join(names[:6])}): say what they are in plain "
             "words, and leave out how it was worked out") if names else None
    gap = _model_gap(client, question, answer, notes, past, used, lookups, rows)
    return "; ".join(g for g in (named, gap) if g) or None


def _model_gap(client, question: str, answer: str, notes: list[str], past: list[dict],
               used: list[str], lookups: list[str], rows: str = "") -> str | None:
    checks = ["2. Does it say, in plain words, each caution below that bears on what it states?\n" if notes else "",
              "{k}. Do the figures it was worked out from (listed below) measure what the question asks "
              "about? A different measure with a similar name (for example health accounts when the "
              "question asks about cards) makes the answer wrong: say which figure it should use.\n"
              if used else ""]
    k = 2 + bool(notes)
    checks[1] = checks[1].format(k=k)
    prompt = REVIEW.format(
        earlier=_earlier(past), question=question, answer=answer,
        caution_check=checks[0], figure_check=checks[1], m=k + bool(used), l=k + bool(used) + 1,
        n=k + bool(used) + 2, o=k + bool(used) + 3, p=k + bool(used) + 4, q=k + bool(used) + 5,
        rows=f"\nResults the answer must agree with:\n{rows}\n" if rows else "",
        lookups="\nLook-ups the assistant did internally (never shown to the user; not part of the answer):\n" + "\n".join(f"- {x}" for x in lookups[-12:]) + "\n" if lookups else "",
        cautions="\nCautions the data carried:\n" + "\n".join(f"- {n}" for n in notes) + "\n" if notes else "",
        figures="\nFigures it was worked out from:\n" + "\n".join(f"- {u}" for u in used) + "\n" if used else "")
    try:
        reply = client.chat([{"role": "user", "content": prompt}], tools=None, reasoning="low",
                            purpose="answer_review", max_tokens=700)
        verdict = json.loads(strip_fences(reply.content))
    except (LlmUnavailable, ValueError) as exc:
        log.info("answer review skipped: %s", exc)
        return None
    if not isinstance(verdict, dict) or verdict.get("complete") is not False:
        return None
    return str(verdict.get("missing") or "").strip() or "a part of the question is not answered"
