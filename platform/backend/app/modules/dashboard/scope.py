"""Filters a viewer sends, and the scope they resolve to (spec §11)."""
from __future__ import annotations

from dataclasses import asdict, dataclass, fields

from app.modules.dashboard_report import frame as fr
from app.modules.dashboard_report.summary import Context

INDIA = "All India"
LEVELS = ("state", "district")


class FilterError(ValueError):
    """A filter the survey's data doesn't have (unknown period, state, district...)."""


@dataclass(frozen=True)
class Filters:
    period: str | None = None
    state: str | None = None
    district: str | None = None
    level: str | None = None
    theme: str | None = None
    indicator: str | None = None

    @classmethod
    def from_dict(cls, d: dict | None) -> "Filters":
        d = d or {}
        names = {f.name for f in fields(cls)}
        return cls(**{k: (str(v) if v not in (None, "") else None) for k, v in d.items() if k in names})

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass(frozen=True)
class Scope:
    period: fr.Slice
    state: str | None
    district: str | None
    level: str        # "state" | "district": the places shown on maps and rankings
    name: str         # "All India" | state | "<district>, <state>"
    sub_level: str    # level of the places shown inside the scope

    @property
    def is_india(self) -> bool:
        return self.state is None


def data_states(ctx: Context) -> set[str]:
    """Every state with a district row or a state-level row."""
    return set(ctx.places())


def districts_of(ctx: Context, state: str) -> list[str]:
    if ctx.df is None or fr.DISTRICT not in ctx.df.columns:
        return []
    rows = ctx.df[ctx.df[fr.STATE] == state]
    return sorted({d for d in rows[fr.DISTRICT].dropna().unique() if d})


def one_state(ctx: Context) -> str | None:
    """The state when every row (district and state-level) is in one state (spec §11)."""
    states = data_states(ctx)
    return next(iter(states)) if len(states) == 1 else None


def has_district_level(ctx: Context) -> bool:
    return ctx.df is not None and fr.DISTRICT in ctx.df.columns and ctx.df[fr.DISTRICT].notna().any()


def resolve(ctx: Context, filters: Filters) -> Scope:
    period = fr.find_slice(ctx.slices, filters.period)
    if period is None:
        raise FilterError(f"Unknown period {filters.period!r}.")
    state = filters.state
    if state == INDIA:
        state = None
    elif state is None:
        state = one_state(ctx) if filters.district is None else None
    if state is not None and state not in data_states(ctx):
        raise FilterError(f"Unknown state {state!r}.")
    district = filters.district
    if district is not None:
        if state is None:
            raise FilterError("Pick the district's state too.")
        if district not in districts_of(ctx, state):
            raise FilterError(f"{district!r} is not a district of {state} in this survey.")
    level = filters.level
    if level is not None and level not in LEVELS:
        raise FilterError(f"Unknown level {level!r} (state or district).")
    if level == "district" and not has_district_level(ctx):
        raise FilterError("This survey has no district values.")
    if state is not None:
        level = "district"
    level = level or "state"
    name = f"{district}, {state}" if district else (state or INDIA)
    return Scope(period=period, state=state, district=district, level=level, name=name, sub_level=level)
