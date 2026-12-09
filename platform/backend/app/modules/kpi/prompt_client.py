"""Ask with a prompt: a natural-language KPI request + the dataset's schema in, a
structured set of KPI computations plus a narrative out.

The model (gpt-oss through `app/llm`, like Nima) never touches the data: it is given
the schema, a small profile summary and a sample of rows, and returns *which*
computations to run (`analytics.service.run_computation`'s fixed vocabulary). The
backend executes them itself, so every number is deterministic and auditable. The
reply is JSON asked for in the prompt and validated against the models below
(`app.llm.jsonreply.json_reply`; never `response_format`).
"""
import json
from typing import Literal

from pydantic import BaseModel, Field

from app.llm import client as llm
from app.llm.jsonreply import json_reply

# Mirrors the vocabulary of app.modules.analytics.service.run_computation.
# The fields a computation's `type` does not use default to null: gpt-oss
# leaves them out as often as it writes null.
AGG_FUNCTIONS = ("sum", "mean", "count", "min", "max", "median", "nunique")


class Computation(BaseModel):
    type: Literal["aggregate", "top_n", "correlation", "describe"]
    group_by: str | None = Field(default=None, description="aggregate: column to group on.")
    agg: Literal[AGG_FUNCTIONS] | None = Field(default=None,   # type: ignore[valid-type]
        description="aggregate: which aggregation to apply."
    )
    metric: str | None = Field(default=None, description="aggregate: numeric column to aggregate.")
    column: str | None = Field(default=None, description="top_n / describe: the column to use.")
    n: int | None = Field(default=None, description="top_n: how many rows to return.")
    ascending: bool | None = Field(default=None, description="top_n: true for the smallest values.")
    column_a: str | None = Field(default=None, description="correlation: first column.")
    column_b: str | None = Field(default=None, description="correlation: second column.")


class Kpi(BaseModel):
    name: str
    description: str
    computation: Computation


class KpiProposal(BaseModel):
    narrative: str = Field(
        description="2-4 sentence plain-language summary of the key insight(s)."
    )
    kpis: list[Kpi] = Field(description="Up to 8 KPIs, each with a runnable computation.")


SYSTEM_PROMPT = (
    "You propose KPIs over an Indian public-health dataset. Return a small set "
    "of KPIs that answer the user's request, each backed by one concrete, "
    "executable computation.\n\n"
    "Rules:\n"
    "- Column names must match the given schema exactly, character for character.\n"
    "- Choose numeric columns for `metric`, `column_a`/`column_b` and for "
    "aggregations other than count/nunique.\n"
    "- Set the fields your chosen computation type uses and leave the rest null.\n"
    "- At most 8 KPIs. Prefer a few meaningful ones over many trivial ones.\n"
    "- Columns suffixed `_census` come from the census (denominators, population); "
    "`_hmis` columns are health-service measures. A rate usually means an `_hmis` "
    "measure against a `_census` denominator."
)


PURPOSE = "kpi_prompt"


def propose_kpis(prompt: str, profile: dict, sample_rows: list[dict]) -> dict:
    """Raises llm.LlmUnavailable (no key, no answer) or ValueError (JSON that didn't fit)."""
    columns_summary = [
        {
            "name": c["name"],
            "dtype": c["dtype"],
            "null_pct": c["null_pct"],
            "unique_count": c["unique_count"],
            "sample_values": c["sample_values"],
        }
        for c in profile["columns"]
    ]

    user_content = (
        f"Dataset has {profile['row_count']} rows and {profile['column_count']} columns.\n\n"
        f"Columns:\n{json.dumps(columns_summary, indent=2, default=str)}\n\n"
        f"Sample rows:\n{json.dumps(sample_rows, indent=2, default=str)}\n\n"
        f"User's KPI request: {prompt}"
    )

    proposal = json_reply(llm.get_client(),
                          [{"role": "system", "content": SYSTEM_PROMPT},
                           {"role": "user", "content": user_content}],
                          KpiProposal, reasoning="medium", purpose=PURPOSE, max_tokens=8000)

    # Dropping the nulls keeps the executor seeing only the keys a computation
    # actually uses, exactly as the old hand-built tool schema delivered them.
    return {
        "narrative": proposal.narrative,
        "kpis": [
            {
                "name": k.name,
                "description": k.description,
                "computation": {
                    key: value
                    for key, value in k.computation.model_dump().items()
                    if value is not None
                },
            }
            for k in proposal.kpis
        ],
    }
