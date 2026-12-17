"""Refuse a query that falls into a known trap, before it runs, saying how to fix it.

Checked on DuckDB's parse tree (`engine.parse`), following column aliases through
WITH blocks and sub-queries:

1. A rate combined over places by AVG / SUM / MEDIAN, when the dashboard combines it
   as total ÷ total (HMIS percentages with a formula, Census rates, Website ÷ Census
   rates). Allowed per district (GROUP BY district).
2. Aggregating `hmis` across periods: HMIS periods are cumulative within a year, so
   adding (or counting) Apr–Jun and the full year double counts. Needs
   `period = '…'` or GROUP BY period.
3. Ranking, filtering or best/worst on a figure with flagged values (a % over 100, a
   negative count) without leaving them out (`<figure>_flag IS NULL`). Totals keep them.
4. A live feed's state value made by summing its districts: the source's own state
   value is in `state_figures`.
5. state_figures joined to a district table and added up in the same step (each state value
   counted once per district).
6. AVG over places of a ratio worked out per place (`a / b`, or a column holding one): an
   average of rates under another name.
"""
import re

import pandas as pd

from app.modules.agent.query.engine import QueryRefused, nodes, parse
from app.modules.agent.query.view import SurveyView, TABLE_FIGURE_TABLES

TOTALLING = {"avg", "mean", "sum", "fsum", "sumkahan"}        # make one value for a group
TYPICAL = {"median", "quantile_cont", "quantile_disc"}         # describe the spread of its places
COMBINING = TOTALLING | TYPICAL
AGGREGATES = COMBINING | {"count", "min", "max", "arg_max", "arg_min", "max_by", "min_by", "count_star",
                          "first", "last", "any_value", "mode", "stddev", "variance"}
BEST_WORST = {"min", "max", "arg_max", "arg_min", "max_by", "min_by"}
LINKS = {"corr", "covar_pop", "covar_samp"}  # a link across places: impossible values sway it (0.14 vs 0.04)
COMPARE = {"COMPARE_GREATERTHAN", "COMPARE_LESSTHAN", "COMPARE_GREATERTHANOREQUALTO",
           "COMPARE_LESSTHANOREQUALTO", "COMPARE_BETWEEN", "COMPARE_EQUAL", "COMPARE_NOTEQUAL",
           "COMPARE_IN", "COMPARE_NOT_IN"}
PLACE_GROUPS = {"district", "district_id"}


def _type(node: dict) -> str:
    kind = node.get("type")
    return kind if isinstance(kind, str) else ""  # a constant's "type" is a dict


def _column(node: dict) -> str | None:
    if node.get("class") == "COLUMN_REF" and node.get("column_names"):
        return str(node["column_names"][-1]).lower()
    return None


def _own(select: dict):
    """The nodes of one SELECT, not of the SELECTs nested inside it."""
    stack = [v for k, v in select.items() if k not in ("cte_map",)]
    while stack:
        item = stack.pop()
        if isinstance(item, dict):
            if item.get("type") == "SELECT_NODE":
                continue
            yield item
            stack.extend(item.values())
        elif isinstance(item, list):
            stack.extend(item)


def _divides_columns(node) -> bool:
    """The expression divides one column expression by another (a per-row ratio)."""
    for n in nodes(node):
        if n.get("class") == "FUNCTION" and n.get("function_name") in ("/", "divide"):
            sides = n.get("children") or []
            if len(sides) == 2 and all(any(_column(x) for x in nodes(side)) for side in sides):
                return True
    return False


class _Query:
    def __init__(self, sql: str):
        self.tree = parse(sql)
        self.selects = [n for n in nodes(self.tree) if n.get("type") == "SELECT_NODE"]
        self.aliases: dict[str, set[str]] = {}
        for select in self.selects:
            for item in select.get("select_list") or []:
                if isinstance(item, dict) and item.get("alias"):
                    refs = {c for n in nodes(item) if (c := _column(n))}
                    self.aliases.setdefault(str(item["alias"]).lower(), set()).update(refs)
        self.ratio_aliases = {str(item["alias"]).lower() for select in self.selects
                              for item in select.get("select_list") or []
                              if isinstance(item, dict) and item.get("alias") and _divides_columns(item)}
        self.tables = {str(n.get("table_name")).lower() for n in nodes(self.tree) if n.get("type") == "BASE_TABLE"}
        self.columns = {c for n in nodes(self.tree) if (c := _column(n))}

    def resolve(self, names: set[str]) -> set[str]:
        """Column names behind aliases (x AS y), followed a few levels deep."""
        out, todo = set(names), list(names)
        for _ in range(5):
            nxt = []
            for name in todo:
                for ref in self.aliases.get(name, ()):
                    if ref not in out:
                        out.add(ref)
                        nxt.append(ref)
            todo = nxt
        return out

    def refs(self, node) -> set[str]:
        return self.resolve({c for n in nodes(node) if (c := _column(n))})

    @staticmethod
    def functions(select: dict, names: set[str]):
        """Calls of `names` in `select`, window aggregates (`SUM(x) OVER (...)`) included."""
        for node in _own(select):
            if node.get("class") in ("FUNCTION", "AGGREGATE", "WINDOW") and \
                    str(node.get("function_name", "")).lower() in names:
                yield node

    def grouped_by(self, select: dict) -> set[str]:
        """Columns every group of `select` is split by. ROLLUP / CUBE / GROUPING SETS also make
        groups split by less (state totals, a grand total), so only what all of them share counts."""
        exprs = select.get("group_expressions") or []
        sets = select.get("group_sets") or []
        if not sets:
            return self.refs(exprs)
        shared = None
        for members in sets:
            refs = self.refs([exprs[i] for i in members if isinstance(i, int) and i < len(exprs)])
            shared = refs if shared is None else shared & refs
        return shared or set()

    def groups(self, select: dict, fn: dict) -> set[str]:
        """What one aggregate is worked out per: a window's PARTITION BY, else the GROUP BY."""
        if fn.get("class") == "WINDOW":
            return self.refs(fn.get("partitions") or [])
        return self.grouped_by(select)

    def aggregate_groups(self, select: dict) -> set[str] | None:
        """Columns every aggregate of `select` is split by; None when it has no aggregate."""
        shared = None
        for fn in self.functions(select, AGGREGATES):
            g = self.groups(select, fn)
            shared = g if shared is None else shared & g
        return shared


def _check_ratio_averages(q: _Query) -> None:
    """AVG over places of a ratio worked out per place (a / b, or a column holding one) is an
    average of rates, whatever the ratio is called: not the group's rate."""
    for select in q.selects:
        for fn in q.functions(select, {"avg", "mean"}):
            if q.groups(select, fn) & PLACE_GROUPS:
                continue
            children = fn.get("children") or []
            if any(_divides_columns(c) for c in children) or q.refs(children) & q.ratio_aliases:
                raise QueryRefused(
                    "AVG of a ratio worked out for each place averages their rates: it is not the group's "
                    "rate (small places count as much as big ones). For a group use SUM(numerator) / "
                    "SUM(denominator); for the typical place use MEDIAN(...).")


def _rates_by_total(view: SurveyView) -> dict[str, str]:
    return {f.name.lower(): f.combine for f in view.figures
            if f.kind == "rate" and (f.combine.startswith("SUM(") or f.combine.startswith("(SUM("))}


def _check_rates(view: SurveyView, q: _Query) -> None:
    rates = _rates_by_total(view)
    for select in q.selects:
        for fn in q.functions(select, TOTALLING):  # MEDIAN = the typical district, allowed (named so)
            if q.groups(select, fn) & PLACE_GROUPS:
                continue
            for ref in q.refs(fn.get("children") or []) & set(rates):
                raise QueryRefused(
                    f"{ref} is a rate: {fn['function_name'].upper()} over places gives the wrong answer. "
                    f"For a group of places use {rates[ref]} (or list it per district).")


def _pinned(where) -> dict[str, set]:
    """Columns the WHERE fixes to one value with AND-joined `col = c` or `col IN (c)`.
    Anything under OR / NOT / EXISTS fixes nothing."""
    out: dict[str, set] = {}
    stack = [where] if where else []
    while stack:
        node = stack.pop()
        if not isinstance(node, dict):
            continue
        kind = _type(node)
        if kind == "CONJUNCTION_AND":
            stack.extend(node.get("children") or [])
        elif kind == "COMPARE_EQUAL":
            sides = [node.get("left") or {}, node.get("right") or {}]
            col = next((c for s_ in sides if (c := _column(s_))), None)
            const = [s_ for s_ in sides if s_.get("class") == "CONSTANT"]
            if col and const:
                out.setdefault(col, set()).add(str((const[0].get("value") or {}).get("value")))
        elif kind == "COMPARE_IN":
            children = node.get("children") or []
            if len(children) == 2 and (col := _column(children[0])) and children[1].get("class") == "CONSTANT":
                out.setdefault(col, set()).add(str((children[1].get("value") or {}).get("value")))
    return {c: v for c, v in out.items() if len(v) == 1}


def _own_tables(select: dict) -> set[str]:
    return {str(n.get("table_name")).lower() for n in _own(select) if _type(n) == "BASE_TABLE"}


def _null(node) -> bool:
    return not node or (node.get("class") == "CONSTANT" and (node.get("value") or {}).get("is_null"))


def _case_pins(fn: dict) -> list[dict[str, set]] | None:
    """For `SUM(CASE WHEN year = 'y' [AND period = 'p'] THEN x END)`: what each WHEN fixes.
    None when the aggregate's argument is not such a CASE (or has an ELSE value)."""
    children = fn.get("children") or []
    if len(children) != 1 or children[0].get("class") != "CASE" or not _null(children[0].get("else_expr")):
        return None
    pins = [_pinned(check.get("when_expr")) for check in children[0].get("case_checks") or []]
    return pins if pins and all("year" in p for p in pins) else None


def _cases_fix_years(view: SurveyView, q: _Query, select: dict, pinned: dict, grouped: set,
                     periods: bool = True) -> bool:
    """Every aggregate of `select` reads one year (and, with `periods` (hmis), one period where
    that year has several) through its own CASE: a change between years worked out in one
    query. Tables without periods (web, uploads) need the year only."""
    aggregates = list(q.functions(select, AGGREGATES))
    if not aggregates:
        return False
    for fn in aggregates:
        pins = _case_pins(fn)
        if pins is None:
            return False
        if not periods:
            continue
        for p in pins:
            in_year = view.hmis_periods.get(next(iter(p["year"])), [])
            if len(in_year) > 1 and "period" not in p and "period" not in pinned and "period" not in grouped:
                return False
    return True


def _filter_pins(q: _Query, select: dict) -> dict[str, set]:
    """What every aggregate of `select` fixes with its own FILTER (WHERE ...)."""
    shared = None
    for fn in q.functions(select, AGGREGATES):
        pins = _pinned(fn.get("filter") or fn.get("filter_expr"))
        shared = pins if shared is None else {k: v for k, v in shared.items() if pins.get(k) == v}
    return shared or {}


def _check_periods(view: SurveyView, q: _Query) -> None:
    if not any(True for s_ in q.selects for _ in q.functions(s_, AGGREGATES)):
        return
    # A block that adds up is judged on its own grouping; a block that only picks rows is judged on
    # how the blocks above it add them up (rows flow upwards).
    own = {id(s_): q.aggregate_groups(s_) for s_ in q.selects}
    flowing = set().union(*(g for g in own.values() if g is not None))

    def grouped_for(select):
        g = own[id(select)]
        return flowing if g is None else g

    def pinned_for(select):
        return {**_filter_pins(q, select), **_pinned(select.get("where_clause"))}
    for table in TABLE_FIGURE_TABLES:
        if table not in q.tables or table not in view.tables:
            continue
        frame = view.tables[table]
        years = sorted(frame["year"].dropna().astype(str).unique()) if "year" in frame.columns else []
        if len(years) <= 1:
            continue
        for select in q.selects:
            if table not in _own_tables(select) or not any(True for _ in q.functions(select, AGGREGATES)):
                continue
            pinned, grouped = pinned_for(select), grouped_for(select)
            year = next(iter(pinned["year"])) if "year" in pinned else None
            if year is None and "year" not in grouped and \
                    not _cases_fix_years(view, q, select, pinned, grouped, periods=False):
                raise QueryRefused(
                    f"{table} holds several years ({', '.join(years)}); adding or counting across them mixes "
                    "years. Pick one: WHERE year = '…' (with AND), GROUP BY year, or for a change between "
                    "years SUM(CASE WHEN year = '…' THEN <figure> END) for each year.")
    if "hmis" not in q.tables:
        return
    years = sorted(view.hmis_periods)
    for select in q.selects:
        if "hmis" not in _own_tables(select):
            continue
        pinned, grouped = pinned_for(select), grouped_for(select)
        year = next(iter(pinned["year"])) if "year" in pinned else None
        if year is None and "year" not in grouped and _cases_fix_years(view, q, select, pinned, grouped):
            continue
        if len(years) > 1 and year is None and "year" not in grouped:
            raise QueryRefused(
                f"hmis holds several years ({', '.join(years)}); adding or counting across them mixes "
                "years. Pick one: WHERE year = '…' (with AND), GROUP BY year, or for a change between "
                "years SUM(CASE WHEN year = '…' THEN <figure> END) for each year.")
        periods = view.hmis_periods.get(year) if year else None
        several = periods if periods and len(periods) > 1 else \
            next((p for p in view.hmis_periods.values() if len(p) > 1), None) if year is None else None
        if several and "period" not in pinned and "period" not in grouped:
            raise QueryRefused(
                f"HMIS periods are cumulative within a year ({year or 'e.g.'}: {', '.join(several)}), so "
                "adding or counting across them double counts. Pick one with AND: WHERE period = "
                "'Full year (Apr–Mar)', or GROUP BY period.")


def _ordered_refs(q: _Query) -> set[str]:
    """Columns that order, filter or pick best/worst: ORDER BY (also by position), window
    orders, range comparisons, MIN/MAX-style functions."""
    found: set[str] = set()
    for select in q.selects:
        items = select.get("select_list") or []
        for node in _own(select):
            if _type(node) == "ORDER_MODIFIER" or node.get("class") == "WINDOW":
                for order in node.get("orders") or []:
                    expr = order.get("expression") or {}
                    value = (expr.get("value") or {}).get("value") if expr.get("class") == "CONSTANT" else None
                    if isinstance(value, int) and 1 <= value <= len(items):
                        found |= q.refs(items[value - 1])
                    else:
                        found |= q.refs(expr)
    for node in nodes(q.tree):
        if _type(node) in COMPARE and _type(node) not in ("COMPARE_EQUAL", "COMPARE_NOTEQUAL",
                                                          "COMPARE_IN", "COMPARE_NOT_IN"):
            found |= q.refs({k: v for k, v in node.items() if k in ("left", "right", "children")})
    for select in q.selects:
        for fn in q.functions(select, BEST_WORST | LINKS):
            found |= q.refs(fn.get("children") or [])
    return found


def _null_tested(q: _Query) -> set[str]:
    return {c for n in nodes(q.tree) if _type(n) == "OPERATOR_IS_NULL"
            for child in n.get("children") or [] if (c := _column(child))}


def _check_flags(view: SurveyView, q: _Query) -> None:
    flagged = {f.name.lower(): f.flag_column for f in view.figures if f.flag_column}
    cleared = _null_tested(q)
    # looking for the values over 100% themselves is no ranking that hides them (2026-12-09)
    cleared |= {f.flag_column.lower() for f in _over_100(view, q)}
    for name in _ordered_refs(q) & set(flagged):
        if flagged[name].lower() not in cleared:
            raise QueryRefused(
                f"{name} has values the dashboard never ranks (over 100% or a negative count). For a "
                f"ranking, filter, best/worst or correlation, leave them out: WHERE {flagged[name]} IS NULL. "
                f"To find those values themselves: WHERE {flagged[name]} IS NOT NULL.")


def _check_live_states(view: SurveyView, q: _Query) -> None:
    live = {n.lower() for n in view.live_state_figures}
    if not live or "web" not in q.tables:
        return
    for select in q.selects:
        if q.grouped_by(select) & PLACE_GROUPS:
            continue
        for fn in q.functions(select, {"sum", "fsum", "sumkahan"}):
            for ref in q.refs(fn.get("children") or []) & live:
                if ref in _state_values_read(q):
                    continue  # set beside the state's own value: a comparison (2026-12-09, Gujarat)
                raise QueryRefused(
                    f"{ref} has the source's own state values: a state's or India's total comes from "
                    f"state_figures (WHERE figure = '{ref}'; India = SUM over states, counts only), not "
                    "a sum of its districts. To compare the two, read both in one query: SELECT (SELECT "
                    f"value FROM state_figures WHERE figure = '{ref}' AND state = '…') AS state_value, "
                    f"SUM({ref}) AS districts_sum FROM web WHERE state = '…'.")


def _state_values_read(q: _Query) -> set[str]:
    """Figures whose state_figures rows the query reads (`figure = '…'`)."""
    if "state_figures" not in q.tables:
        return set()
    return {str(v).lower() for select in q.selects
            for v in _pinned(select.get("where_clause")).get("figure", set())}


def _check_state_rates(view: SurveyView, q: _Query) -> None:
    if "state_figures" not in q.tables:
        return
    kinds = {f.name.lower(): f.kind for f in view.figures}
    for select in q.selects:
        if "state_figures" not in _own_tables(select) or "state" in q.grouped_by(select):
            continue
        if not any("value" in q.refs(fn.get("children") or []) for fn in q.functions(select, COMBINING)):
            continue
        figure = _pinned(select.get("where_clause")).get("figure")
        if not figure:
            raise QueryRefused("state_figures holds several figures: add up one figure at a time "
                               "(WHERE figure = '…').")
        name = next(iter(figure)).lower()
        if kinds.get(name) == "rate":
            raise QueryRefused(f"{name} is a rate: a state's rate can't be added or averaged across "
                               "states. List it per state instead.")


DISTRICT_TABLES = {"places", "hmis", *TABLE_FIGURE_TABLES}


def _check_state_joins(q: _Query) -> None:
    """state_figures (one row per state) joined to a district table repeats each state value once
    per district: adding up in that same step multiplies it."""
    for select in q.selects:
        own = _own_tables(select)
        if "state_figures" in own and own & DISTRICT_TABLES and any(True for _ in q.functions(select, AGGREGATES)):
            other = sorted(own & DISTRICT_TABLES)[0]
            raise QueryRefused(
                f"state_figures has one row per state and {other} one row per district: joined and added up "
                "in one step, each state value is counted once per district. Add up the district table by "
                f"state in its own WITH block first (WITH d AS (SELECT state, SUM(…) AS … FROM {other} "
                "GROUP BY state)), then join that to state_figures without adding up again.")


def check(view: SurveyView, sql: str) -> None:
    """Raises QueryRefused when `sql` falls into a known trap; otherwise returns."""
    q = _Query(sql)
    _check_rates(view, q)
    _check_ratio_averages(q)
    _check_periods(view, q)
    _check_flags(view, q)
    _check_live_states(view, q)
    _check_state_rates(view, q)
    _check_state_joins(q)


AVERAGE_NOTE = ("{label} has no true total: a value for a state or India here is the average of its "
                "districts' values. Say 'average of its districts' in the answer.")


TYPICAL_NOTE = ("{label}: a MEDIAN (or quantile) of district values is the typical district of a group, not "
                "the group's rate: call it 'the typical district' and give the group's own rate as total ÷ total.")


COUNTS_NOTE = ("Wording (for you, not to be told to the user): this is worked out from counts only, so a "
               "share or a change is a %: write '2.0%' or 'up 0.98%', never 'percentage points' (points are "
               "only for the gap between two rates).")

OVER_100_NOTE = ("{label}: a value over 100% means the count and its base don't cover the same people. Usual "
                 "reasons: people from other districts served here (a hospital town gets mothers and babies "
                 "from nearby districts), services or doses given outside the target group (catch-up doses), "
                 "or a base that is undercounted. Where the part can never exceed the whole (an operation "
                 "within all operations), it is a recording error. Say which fits, and how many places of "
                 "how many it is.")


_ABOVE = ("COMPARE_GREATERTHAN", "COMPARE_GREATERTHANOREQUALTO",   # column on the left
          "COMPARE_LESSTHAN", "COMPARE_LESSTHANOREQUALTO")         # column on the right


def _over_100(view: SurveyView, q: _Query) -> list:
    """% figures the query looks at above 100: `<flag> IS NOT NULL` or `<figure> > 100`."""
    by_flag = {f.flag_column.lower(): f for f in view.figures if f.flag_column and f.kind == "rate"}
    by_name = {f.name.lower(): f for f in view.figures if f.kind == "rate" and f.unit == "%"}
    found = []
    for n in nodes(q.tree):
        kind = _type(n)
        if kind == "OPERATOR_IS_NOT_NULL":
            found += [by_flag[c] for x in n.get("children") or [] if (c := _column(x)) in by_flag]
        elif kind in _ABOVE:
            # `x > 100` or, written backwards, `100 < x`
            side, bound = (n.get("left") or {}, n.get("right") or {}) if kind in _ABOVE[:2] else \
                (n.get("right") or {}, n.get("left") or {})
            value = (bound.get("value") or {}).get("value") if bound.get("class") == "CONSTANT" else None
            width = ((bound.get("value") or {}).get("type") or {}).get("type_info") or {}
            if isinstance(value, (int, float)) and width.get("scale"):
                value = value / 10 ** width["scale"]
            if not (isinstance(value, (int, float)) and value >= 100):
                continue
            raw = {c for x in nodes(side) if (c := _column(x))}
            # The figure itself, or its total worked out from both parts (SUM(x_num) / SUM(x_den)).
            # One part alone (`x_num > 1000`, `x_den >= 100`) is a size filter, not a % over 100.
            seen = {c for c in raw if not c.endswith(("_num", "_den"))}
            seen |= {c[:-4] for c in raw if c.endswith("_num") and f"{c[:-4]}_den" in raw}
            found += [by_name[c] for c in seen if c in by_name]
    return list({f.name: f for f in found}.values())


def figures_read(view: SurveyView, sql: str) -> list:
    """The catalogue figures a query reads: its columns (or a rate's parts), and the
    state_figures rows it names (`figure = '…'`)."""
    q = _Query(sql)
    constants = {str(v["value"]) for n in nodes(q.tree) if n.get("class") == "CONSTANT"
                 and isinstance(v := n.get("value"), dict) and v.get("value") is not None}
    out, seen = [], set()
    for f in view.figures:
        name = f.name.lower()
        read = (q.columns & {name, f"{name}_num", f"{name}_den"}) if f.table != "state_figures" \
            else ("state_figures" in q.tables and f.name in constants)
        if read and (f.table, f.name) not in seen:
            seen.add((f.table, f.name))
            out.append(f)
    return out


def notes(view: SurveyView, sql: str) -> list[str]:
    """What the answer must say about a query that is allowed to run: a figure's recording
    change between years or misleading name (`caution`), and an average standing in for a total."""
    from app.modules.agent.query.view import AVERAGE_ONLY
    q = _Query(sql)
    out = [f"{f.label}: {f.caution}" for f in figures_read(view, sql) if f.caution]
    average_only = {f.name.lower(): f.label for f in view.figures if f.combine == AVERAGE_ONLY}
    rates = {f.name.lower(): f.label for f in view.figures if f.kind == "rate"}
    averaged, typical = set(), set()
    for select in q.selects:
        if q.grouped_by(select) & PLACE_GROUPS:
            continue
        for fn in q.functions(select, TOTALLING):
            averaged |= q.refs(fn.get("children") or []) & set(average_only)
        for fn in q.functions(select, TYPICAL):
            typical |= q.refs(fn.get("children") or []) & set(rates)
    out += [AVERAGE_NOTE.format(label=average_only[name]) for name in sorted(averaged)]
    out += [TYPICAL_NOTE.format(label=rates[name]) for name in sorted(typical)]
    out += [OVER_100_NOTE.format(label=f.label) for f in _over_100(view, q)]
    out += _year_notes(view, q)
    return out


PART_YEAR_NOTE = "{base} is a part year ({note}); don't compare it with full years."
MIXED_YEARS_NOTE = "Calendar years (2019) and April–March years (2019-2020) are different periods."


def _year_notes(view: SurveyView, q: _Query) -> list[str]:
    """Cautions about the years a query can read: a part year, or calendar and April–March
    years side by side. A `year = '…'` filter in every SELECT narrows what is read."""
    from app.modules.web_warehouse import years as yr

    available: set[str] = set()
    for name in q.tables:
        frame = view.tables.get(name)
        if frame is not None and "year" in frame.columns:
            available |= {str(v) for v in frame["year"].dropna().unique()}
    if not available:
        return []
    pins = [_pinned(select.get("where_clause")).get("year") for select in q.selects]
    read = set.union(*pins) & available if pins and all(pins) else available
    out = [PART_YEAR_NOTE.format(base=yr.base_year(y), note=y[y.index("(") + 1:-1])
           for y in sorted(read) if yr.is_part_year(y)]
    if len({yr.year_kind(y) for y in read} - {None}) > 1:
        out.append(MIXED_YEARS_NOTE)
    return out


def wording(view: SurveyView, sql: str) -> list[str]:
    """How to word the result, for the model only: never a caution the user is told."""
    q = _Query(sql)
    read = figures_read(view, sql)
    divides = any(n.get("class") == "FUNCTION" and n.get("function_name") == "/" for n in nodes(q.tree))
    if read and divides and all(f.kind == "count" for f in read):
        return [COUNTS_NOTE]  # 2026-12-09: "AYUSH OPD rose 0.98 percentage points"
    return []


SMALL_BASE = 100  # a % from fewer cases than this can top or bottom a ranking by chance


def _small_in(frame: pd.DataFrame, column: str, pins: dict, rows: list[dict]) -> list[str] | None:
    """'Nalanda (Bihar): 35' for each result place whose `column` (a base) is under SMALL_BASE."""
    part = frame
    for key in ("year", "period"):
        if key in part.columns and len(pins.get(key, ())) == 1:
            part = part[part[key].astype(str) == next(iter(pins[key]))]
    if "year" in part.columns and part["year"].nunique() > 1:
        return None  # which year's base is meant is unclear
    bases = {(str(s), str(d)): b for s, d, b in zip(part["state"], part["district"], part[column]) if pd.notna(b)}
    small = []
    for row in rows:
        base = bases.get((str(row.get("state")), str(row.get("district"))))
        if base is not None and base < SMALL_BASE:
            small.append(f"{row['district']} ({row.get('state')}): {base:,.0f}")
    return small


def _small_note(label: str, small: list[str], column: str) -> str:
    return (f"{label}: {', '.join(small)} rest on small numbers (fewer than {SMALL_BASE} cases "
            f"in the base): a % from so few is unreliable. Say so, or leave them out with "
            f"{column} >= {SMALL_BASE}.")


def small_bases(view: SurveyView, sql: str, rows: list[dict]) -> list[str]:
    """For a query ranking or filtering places on a rate, or on a ratio it works out itself
    (`a / b` of two count columns): the places in its result whose rate rests on fewer than
    SMALL_BASE cases (2026-12-09: "best" low birth weight 0% = 0 of 35; 94.3 sterilisation
    deaths per 1,000 = 5 of 53)."""
    q = _Query(sql)
    if not rows or "district" not in rows[0]:
        return []
    ordered = _ordered_refs(q)
    pins: dict[str, set] = {}
    for select in q.selects:
        for column, values in _pinned(select.get("where_clause")).items():
            pins.setdefault(column, set()).update(values)
    out = []
    for f in figures_read(view, sql):
        frame = view.tables.get(f.table)
        den = f"{f.name}_den"
        if f.kind != "rate" or frame is None or den not in frame.columns or f.name.lower() not in ordered:
            continue
        if small := _small_in(frame, den, pins, rows):
            out.append(_small_note(f.label, small, den))
    counts = {f.name.lower(): f for f in view.figures if f.kind == "count" and f.table in DISTRICT_TABLES}
    seen = set()
    for n in nodes(q.tree):
        sides = n.get("children") or []
        if n.get("class") != "FUNCTION" or n.get("function_name") != "/" or len(sides) != 2:
            continue
        tops = {c for x in nodes(sides[0]) if (c := _column(x))}
        bottoms = {c for x in nodes(sides[1]) if (c := _column(x))}
        if len(bottoms) != 1 or not tops or not (tops | bottoms) & ordered:
            continue
        base = counts.get(next(iter(bottoms)))
        frame = view.tables.get(base.table) if base else None
        if base is None or base.name in seen or frame is None or base.name not in frame.columns:
            continue
        seen.add(base.name)
        if small := _small_in(frame, base.name, pins, rows):
            out.append(_small_note(f"Worked out per {base.label}", small, base.name))
    return out


def flagged_inside(view: SurveyView, sql: str, rows: list[dict]) -> list[str]:
    """For states compared on a rate's total ÷ total: a state whose value includes a district
    with a flagged value (over 100%) says so, and what it is without it (2026-12-09: Sikkim's
    hysterectomy share 58.8% = East District's 212 of 79 operations included; 29.3% without).
    Totals keep flagged values, like the dashboard's cards; the answer says what they hold."""
    q = _Query(sql)
    if not rows or "state" not in rows[0] or "district" in rows[0]:
        return []
    pins: dict[str, set] = {}
    for select in q.selects:
        for column, values in _pinned(select.get("where_clause")).items():
            pins.setdefault(column, set()).update(values)
    out = []
    for f in figures_read(view, sql):
        frame = view.tables.get(f.table)
        num, den = f"{f.name}_num", f"{f.name}_den"
        if (f.kind != "rate" or not f.flag_column or frame is None or num.lower() not in q.columns
                or den not in frame.columns or f.flag_column not in frame.columns):
            continue
        part = frame
        for key in ("year", "period"):
            if key in part.columns and len(pins.get(key, ())) == 1:
                part = part[part[key].astype(str) == next(iter(pins[key]))]
        if "year" in part.columns and part["year"].nunique() > 1:
            continue
        scale = float(m.group(1)) if (m := re.search(r"\*\s*(\d+)", f.combine)) else 100.0
        for row in rows[:20]:
            state = part[part["state"].astype(str) == str(row.get("state"))]
            bad = state[state[f.flag_column].notna() & state[num].notna()]
            if bad.empty:
                continue
            rest = state[state[f.flag_column].isna()]
            names = ", ".join(f"{d} ({v:,.1f})" for d, v in zip(bad["district"], bad[f.name]))
            without = (f" Without it, {row['state']} is {rest[num].sum() / rest[den].sum() * scale:,.1f}."
                       if rest[den].sum() else "")
            out.append(f"{f.label}: {row['state']}'s value includes {names}, a district whose own value is "
                       f"over 100%, which is not possible as a share of its base.{without} Say so beside "
                       f"{row['state']}, in those words.")
    return out


def listed_districts(view: SurveyView, sql: str, rows: list[dict]) -> list[str]:
    """A live figure's districts added up for a state: how many districts the source lists there
    against the state's Census 2011 districts, so a gap with the state's own value is explained by
    the data, not guessed (2026-12-09: Gujarat 47.1M vs 53.4M ABHAs, put down to timing and
    rounding; the source lists 25 of its districts)."""
    q = _Query(sql)
    live = {n.lower() for n in view.live_state_figures}
    summed = set()
    for select in q.selects:
        for fn in q.functions(select, {"sum", "fsum", "sumkahan"}):
            summed |= q.refs(fn.get("children") or []) & live
    web, places = view.tables.get("web"), view.tables.get("places")
    if not summed or web is None:
        return []
    states = {str(r["state"]) for r in rows if r.get("state")}
    for select in q.selects:
        states |= {str(v) for v in _pinned(select.get("where_clause")).get("state", set())}
    out = []
    for f in view.figures:
        if f.name.lower() not in summed or f.name not in web.columns:
            continue
        own = view.tables.get("state_figures")
        for state in sorted(states)[:5]:
            rows_ = web[(web["state"] == state) & web[f.name].notna()]
            listed, total = rows_["district"].nunique(), float(rows_[f.name].sum())
            census = places.loc[places["state"] == state, "district"].nunique() if places is not None else 0
            value = None
            if own is not None and not own.empty:
                mine = own[(own["figure"] == f.name) & (own["state"] == state)]
                if not mine.empty:
                    value = float(mine.sort_values("year")["value"].iloc[-1])
            gap = (f" The state's own value is {value - total:,.0f} more than its districts' sum: that is "
                   "what the source doesn't put under a listed district, mostly districts created since "
                   "2011 (they have no row of their own) or entries not linked to a district."
                   if value is not None and value > total else "")
            out.append(f"{f.label}, {state}: the source lists {listed} districts with a value (Census 2011 "
                       f"has {census}).{gap} Give that as the reason; don't add others the data doesn't "
                       "show (timing, rounding, corrections), and don't blame it on one missing district.")
    return out
