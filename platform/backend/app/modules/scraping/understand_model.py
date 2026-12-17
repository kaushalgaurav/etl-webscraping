"""The assistant fills only the Save choices the rules left open (spec §6.3).

It proposes column names and values; every answer is checked against the table by
`understand.check_choice` and dropped if it doesn't fit. It never produces a number. No key, the
setting off, an error or the cap all leave the choice open ("needs a choice"): reading never fails.
"""
from __future__ import annotations

import json
import logging
from collections.abc import Callable

import pandas as pd
from pydantic import BaseModel

from app.core.config import settings
from app.llm import client as llm_client
from app.llm.jsonreply import json_reply
from app.modules.scraping import understand

log = logging.getLogger(__name__)

# what each open need can be answered with
ANSWERS = {"place_column": ["place_column"], "state": ["state_column"],
           "year": ["year_column"], "columns": ["columns"], "indicator_column": ["indicator_column"]}
SYSTEM = (
    "You help read a table from an Indian health or demographic report. Some choices could not be "
    "settled by rules. Answer using only column names that appear in the table's headings. "
    "place_column is the "
    "district column; state_column the column of states; year_column the column of years; columns "
    "the list of numeric figure columns; indicator_column the column naming what each row's values "
    "are (a long table repeats each place once per indicator). Leave out any choice you are not sure of. Never write a "
    "number.")


class Answer(BaseModel):
    choices: dict[str, str | list[str] | None] = {}


def _ask(df: pd.DataFrame, title: str, proposal: dict) -> Answer | None:
    open_fields = [f for need in proposal["needs"] for f in ANSWERS.get(need, [])]
    payload = {"title": title, "headings": [str(c) for c in df.columns],
               "sample_rows": json.loads(df.head(10).to_json(orient="values", force_ascii=False)),
               "already_chosen": {k: v["value"] for k, v in proposal["choices"].items()},
               "answer_these": open_fields}
    messages = [{"role": "system", "content": SYSTEM},
                {"role": "user", "content": json.dumps(payload, default=str)}]
    try:
        return json_reply(llm_client.get_client(), messages, Answer, reasoning="low",
                          purpose="save_choices", max_tokens=1500)
    except (llm_client.LlmUnavailable, ValueError) as exc:
        log.info("save choices skipped: %s", exc)
        return None
    except Exception:  # noqa: BLE001 - reading never fails because of the model
        log.warning("save choices failed", exc_info=True)
        return None


def _apply(df: pd.DataFrame, proposal: dict, answer: Answer) -> dict:
    choices, needs = dict(proposal["choices"]), list(proposal["needs"])
    out_years = list(proposal.get("years") or [])
    for need in list(needs):
        for field in ANSWERS.get(need, []):
            value = answer.choices.get(field)
            if value in (None, "", []) or field in choices:
                continue   # a choice the rules already made can't settle what they left open
            evidence = understand.check_choice(df, field, value)
            if not evidence:
                continue
            if field == "columns" and "years_in_headings" not in choices and \
                    sum(understand.years.read_year(c) is not None for c in value) >= 2:
                continue  # year headings are years, not one figure per year (the admin chooses)
            choices[field] = {"value": value, "how": "assistant", "evidence": evidence}
            if field == "year_column":
                out_years = understand._distinct_years(understand._values(df[value]),
                                                       proposal.get("part_note"))
            needs.remove(need)
            break
    if "place_column" in choices and not ({"state_column", "state_name"} & set(choices)) \
            and "state" not in needs:
        needs.append("state")  # a district column found now still needs its state (review 2026-12-16)
    return {**proposal, "choices": choices, "needs": needs, "years": out_years}


def complete(findings: list, read_table: Callable[[object], pd.DataFrame], deadline=None) -> int:
    """Fill open choices of the findings' proposals; returns the number of model calls made."""
    if not settings.scrape_suggest_choices:
        return 0
    calls = 0
    for finding in findings:
        proposal = (finding.signals or {}).get("proposal")
        if finding.suggested != "keep" or not proposal or not proposal.get("needs"):
            continue
        if calls >= settings.scrape_suggest_choices_max or (deadline and deadline.expired()):
            break
        try:
            df = read_table(finding)
        except Exception:  # noqa: BLE001
            log.warning("could not read a table for the assistant", exc_info=True)
            continue
        calls += 1
        answer = _ask(df, finding.title, proposal)
        if answer is None:
            continue
        finding.signals = {**finding.signals, "proposal": _apply(df, proposal, answer)}
    return calls
