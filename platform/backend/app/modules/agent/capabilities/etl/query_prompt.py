"""What Nima is told in query mode: how the data works, and worked examples written with
this survey's own column names (made-up names in examples were copied by the model and
broke real questions, 2026-12-08)."""

PLACES_LINE = """\
- places: one row per district (state, district, district_id) with Census 2011 figures and Census
  rates. Census is 2011, whatever year the question names.
"""
HMIS_LINE = """\
- hmis: one row per district per HMIS period (year like '2019-2020', period like
  'Full year (Apr–Mar)' or 'Apr–Jun'). HMIS periods are cumulative within a year: pick one year and
  one period (normally the full year), or group by them. from_previous_columns = true marks
  earlier-year rows taken from the report's own previous-year columns: the years listed below for
  hmis all hold values, so a previous year is usually there to compare with.
"""
# A survey that merged no Census (or no HMIS): its `places` holds names only (2026-12-14: told it
# held Census figures, Nima answered "India's population" with a count of the districts).
PLACES_ONLY = """\
- places: one row per district (state, district, district_id) only: this survey has no Census figures.
"""
HMIS_NONE = "- hmis: not in this survey (no HMIS data was merged).\n"
SOURCES = {"Census": "Census 2011 (population, literacy, households, workers and other Census figures)",
           "HMIS": "HMIS (deliveries, immunisation and other monthly health facility reports)"}
# 2026-12-14 (user): something the survey doesn't hold gets a friendly "not included", nothing else
NOT_IN_SURVEY = ("A question about these: say kindly, in one short sentence, that it is not included in this "
                 "survey, and stop there: no other figures, suggestions or explanations. Give such a number "
                 "never from memory, and never answer with a count or list of places instead.")


def missing_sources(view) -> list[str]:
    """The well-known sources this survey's data doesn't hold, in words."""
    has_census = any(f.source == "Census" or f.table == "places" for f in view.figures)
    has_hmis = "hmis" in view.tables
    return [SOURCES[s] for s, there in (("Census", has_census), ("HMIS", has_hmis)) if not there]


def not_in_survey(view) -> str | None:
    missing = missing_sources(view)
    return f"Not in this survey: {'; '.join(missing)}. {NOT_IN_SURVEY}" if missing else None


RULES = """\
DATA QUESTIONS: answer them with run_query: one read-only SQL SELECT (DuckDB dialect) over this
survey's tables. Every number you state must come from a query result. Reason about the question
yourself; use describe_data to find the figures, and copy column names exactly as it gives them
(never guess a name).

Tables:
""" + PLACES_LINE + HMIS_LINE + """\
- web: one row per district per year with Website figures, one column per figure (no name/value
  columns: read a figure by its column name).
- uploads: one row per district per year with figures from uploaded files, one column per figure
  (same shape as web).
- state_figures (state, year, figure, kind, unit, value): live feeds' own state values.
- figures: the catalogue (name, table, label, unit, kind, combine, years, definition, caution).

How the data combines:
- Combine a figure across places exactly as its `combine` says. A rate is never averaged or summed
  over places: use SUM(<rate>_num) / SUM(<rate>_den) * scale (its parts, kept only where a district
  reports both). A rate for one district is read as it is. A figure whose combine says "average of
  districts only" has no true total: a state's or India's value is the average of its districts, and
  the answer says so.
- A live feed's figure (its combine mentions state_figures): a state's value is its row in
  state_figures; India's total of a count is SUM(value) over the states in state_figures for one
  year (a rate has no India total). Never add up its districts in web for a state or India.
- <figure>_flag exists only for figures that have values the dashboard never ranks (over 100%, a
  negative count); describe_data shows it as flag_column. Use WHERE <figure>_flag IS NULL only for
  rankings, filters, best/worst and counts of places; never for a total or a single place's value
  (totals keep every value).
- Work out shares, percentages, differences and changes inside the query (SQL arithmetic is fine),
  so the answer only reads numbers out; never do arithmetic in your answer. A change between two
  years goes in one query: SUM(CASE WHEN year = '…' THEN <figure> END) per year (see the examples).
  For a count give the amount and the % change; for a rate, the change in percentage points.
- A figure with a `caution` (describe_data and query results show it) changed how it is recorded
  between years: say so when comparing those years and don't rank places on that change.
- Where a comparison gives the answer meaning (a state against India, a district against its state,
  how many places fall below a level), run one more query for it rather than leaving it out.
- A long list (more than about 20 places): don't paste a partial list as if it were all. Give the
  count first (a COUNT query), then a summary (e.g. how many per state), and the top or bottom 10
  sorted by what matters (ORDER BY … LIMIT 10); offer to show more for a state.
- Comparing groups of places (high vs low tribal share, one state's districts against another's,
  above vs below a level): the two overall values alone hide where the problem is. Give each group's
  overall value (total ÷ total), the typical district (MEDIAN of the district values), how many
  districts fall below a meaningful level (COUNT(*) FILTER (WHERE …)), the weakest 3–5 districts of
  the weaker group, and, when an earlier year exists, whether the gap is closing. Then say in a
  sentence what it means. Census shares are from 2011: say so once.
- If many places have no value for a figure, say how many reported (a COUNT of the figure), and
  never treat a missing value as zero.
- Is there a link between two figures across districts: CORR(x, y) over districts (leaving out
  flagged values), plus a four-group split (NTILE(4) OVER (ORDER BY x) in a WITH block, then each
  group's MEDIAN of y). Say the strength in words (under 0.1 none, 0.1–0.3 weak, 0.3–0.5 moderate,
  over 0.5 strong) and that a link is not a cause.
- Parts of a whole (causes of death, types of operation): say what share of the whole the parts
  listed cover, so a reader doesn't take them for all of it.
- A group's complement (non-workers, not vaccinated) is its own figure when the data has one: use
  it. 100 minus another part only when the two together make the whole (main workers + marginal
  workers + non-workers = everyone, so non-workers are not 100 - main workers).
- Fields like ingested_at, dataset_id or survey_id are the platform's bookkeeping, not health
  figures, and are not in these tables: say so if asked.
- Join tables on district_id. Use state and district names as they are in the data.
- Pass `explain`: one plain sentence of what the query does (figure, places, period, how combined);
  it is kept for when someone asks how an answer was worked out.
- Answer only what was asked, in plain words, with the figures' readable names. Don't mention
  queries, tables, column names, tools or the steps you took unless the user asks how you worked
  it out; then explain the method in plain words.
- If a query is refused, read the reason, fix the query and run it again; don't give up on that
  part of the question.
- A query that tests a condition (WHERE a > b, a CASE WHEN flag) is exact: never overrule its result
  by reading the numbers yourself. If it seems to disagree with them, run the comparison again.
- Anomalies, outliers, "anything unusual": compare each place with the typical place (MEDIAN over the
  places) and, where there is one, with a related figure (cards per ABHA account, per person). Name
  the places far off (under a tenth or over ten times the typical value, or a related ratio far from
  the rest) and say whether each looks like a data error (near zero beside large related figures, a
  value over 100% of its base) or real performance. A plain list of values is not an answer.
- A state's own value set beside the sum of its districts: read both in one query; a gap is what the
  source doesn't put under a listed district (its note says how many districts it lists).
- A card the source shows as "% A vs B" is its own % figure (describe_data shows it); B is its base.
- If the data can't answer (the figure or place isn't there), say kindly, in one short sentence, that it
  is not included in this survey, and stop there: no other figures, suggestions or explanations; never
  guess.
"""


def _first(view, test):
    return next((f for f in view.figures if test(f)), None)


def _examples(view) -> list[str]:
    """Worked examples with this survey's real column names (only those it can support)."""
    out: list[str] = []
    tables = view.tables
    if "hmis" in tables and view.hmis_periods:
        year = sorted(view.hmis_periods)[-1]
        periods = view.hmis_periods[year]
        period = "Full year (Apr–Mar)" if "Full year (Apr–Mar)" in periods else periods[-1]
        when = f"year = '{year}' AND period = '{period}'"
        count = _first(view, lambda f: f.table == "hmis" and f.combine == "sum" and f.kind == "count")
        rate = _first(view, lambda f: f.table == "hmis" and f.combine.startswith("SUM(")
                      and f"{f.name}_num" in tables["hmis"].columns)
        state = str(tables["hmis"]["state"].dropna().iloc[0]) if tables["hmis"]["state"].notna().any() else None
        if count:
            n = count.name
            out += [f"One value: SELECT SUM({n}) AS total FROM hmis WHERE {when}",
                    f"Top 10 districts: SELECT state, district, {n} FROM hmis WHERE {when} "
                    f"ORDER BY {n} DESC LIMIT 10",
                    f"Filter, then average per district: SELECT COUNT(*) AS districts, AVG({n}) AS average "
                    f"FROM hmis WHERE {when} AND {n} > 1000",
                    f"Count of districts: SELECT COUNT(*) FROM hmis WHERE {when} AND {n} < 500"]
            if state:
                out.append(f"Share of a total (in the query): SELECT SUM(CASE WHEN state = '{state}' THEN {n} END) "
                           f"* 100.0 / SUM({n}) AS share_pct FROM hmis WHERE {when}")
            if len(view.hmis_periods) > 1:
                y0 = sorted(view.hmis_periods)[-2]
                now, before = (f"SUM(CASE WHEN year = '{year}' THEN {n} END)",
                               f"SUM(CASE WHEN year = '{y0}' THEN {n} END)")
                out.append(f"Change between years, amount and % (in the query): SELECT {before} AS before, {now} AS "
                           f"now, {now} - {before} AS change, ROUND(({now} - {before}) * 100.0 / {before}, 2) AS "
                           f"change_pct FROM hmis WHERE period = '{period}' AND year IN ('{y0}', '{year}')")
        if rate:
            r = rate.name
            flag = f" AND {rate.flag_column} IS NULL" if rate.flag_column else ""
            out += [f"A rate by state (true share): SELECT state, SUM({r}_num) / SUM({r}_den) * 100 AS rate "
                    f"FROM hmis WHERE {when} GROUP BY state ORDER BY rate",
                    f"Lowest 3 districts on a rate: SELECT state, district, {r} FROM hmis WHERE {when}{flag} "
                    f"ORDER BY {r} LIMIT 3"]
            if "places" in tables:
                crate = _first(view, lambda f: f.table == "places" and f.kind == "rate"
                               and f.combine.startswith("SUM("))
                if crate:
                    c = crate.name
                    below = f"{r} < 80" + (f" AND {rate.flag_column} IS NULL" if rate.flag_column else "")
                    out.append(f"Compare groups of districts (overall, typical district, how many fall short): "
                               f"SELECT CASE WHEN p.{c} > 50 THEN 'above 50' ELSE '50 or below' END AS grp, "
                               f"SUM(h.{r}_num) / SUM(h.{r}_den) * 100 AS overall, MEDIAN(h.{r}) AS "
                               f"typical_district, COUNT(*) FILTER (WHERE {below}) AS below_80, COUNT(*) AS "
                               f"districts FROM hmis h JOIN places p ON p.district_id = h.district_id WHERE "
                               f"h.{when.replace(' AND period', ' AND h.period')} GROUP BY grp")
            if "places" in tables:
                crate2 = _first(view, lambda f: f.table == "places" and f.kind == "rate"
                                and f.combine.startswith("SUM("))
                if crate2:
                    c = crate2.name
                    keep = f" AND h.{rate.flag_column} IS NULL" if rate.flag_column else ""
                    out.append(f"A link between two figures (strength, then four groups): WITH d AS (SELECT p.{c} "
                               f"AS x, h.{r} AS y FROM hmis h JOIN places p ON p.district_id = h.district_id WHERE "
                               f"h.{when.replace(' AND period', ' AND h.period')}{keep} AND p.{c} IS NOT NULL AND "
                               f"h.{r} IS NOT NULL), g AS (SELECT x, y, NTILE(4) OVER (ORDER BY x) AS quarter FROM d) "
                               "SELECT quarter, MEDIAN(x) AS typical_x, MEDIAN(y) AS typical_y, COUNT(*) AS districts, "
                               "(SELECT CORR(x, y) FROM d) AS correlation FROM g GROUP BY quarter ORDER BY quarter")
            if state:
                out.append(f"A state beside India (gives the answer meaning): SELECT SUM(CASE WHEN state = '{state}' "
                           f"THEN {r}_num END) / SUM(CASE WHEN state = '{state}' THEN {r}_den END) * 100 AS state_rate, "
                           f"SUM({r}_num) / SUM({r}_den) * 100 AS india_rate FROM hmis WHERE {when}")
            if len(view.hmis_periods) > 1:
                y0 = sorted(view.hmis_periods)[-2]
                share = [f"SUM(CASE WHEN year = '{y}' THEN {r}_num END) / SUM(CASE WHEN year = '{y}' THEN {r}_den END) "
                         f"* 100" for y in (y0, year)]
                out.append(f"Change in a rate, in percentage points: SELECT {share[0]} AS before, {share[1]} AS now, "
                           f"{share[1]} - {share[0]} AS change_points FROM hmis WHERE period = '{period}' "
                           f"AND year IN ('{y0}', '{year}')")
    if "places" in tables:
        crate = _first(view, lambda f: f.table == "places" and f.combine.startswith("SUM("))
        pop = _first(view, lambda f: f.table == "places" and f.column == "total_population_both_sexes_census")
        if crate:
            out.append(f"A Census rate by state: SELECT state, SUM({crate.name}_num) / SUM({crate.name}_den) * 100 "
                       f"AS rate FROM places GROUP BY state ORDER BY rate")
        web = _first(view, lambda f: f.table == "web" and f.combine == "sum" and f.kind == "count")
        if pop and web and "web" in tables:
            years = sorted(set(tables["web"]["year"].dropna().astype(str)))
            if years:
                out.append(f"Per 1,000 people across two tables: SELECT w.state, SUM(w.{web.name}) * 1000.0 / "
                           f"SUM(p.{pop.name}) AS per_1000 FROM web w JOIN places p ON p.district_id = "
                           f"w.district_id WHERE w.year = '{years[-1]}' GROUP BY w.state")
    live = _first(view, lambda f: f.name in view.live_state_figures and f.kind == "count")
    if live and "state_figures" in tables:
        rows = tables["state_figures"][tables["state_figures"]["figure"] == live.name]
        if not rows.empty:
            out.append(f"India total of a live feed's count: SELECT SUM(value) FROM state_figures WHERE figure = "
                       f"'{live.name}' AND year = '{sorted(set(rows['year'].astype(str)))[-1]}'")
    return out


def rules(view) -> str:
    text = RULES
    missing = missing_sources(view)
    if SOURCES["Census"] in missing:
        text = text.replace(PLACES_LINE, PLACES_ONLY, 1)
    if SOURCES["HMIS"] in missing:
        text = text.replace(HMIS_LINE, HMIS_NONE, 1)
    examples = _examples(view)
    if not examples:
        return text
    return text + "\nExamples with this survey's columns:\n" + "\n".join(
        f"{i}. {e}" for i, e in enumerate(examples, 1)) + "\n"


def data_line(view) -> str:
    """The survey's own tables in one line each, for the instructions."""
    parts = []
    for name, frame in view.tables.items():
        if name == "figures":
            continue
        extra = ""
        if name == "hmis" and view.hmis_periods:
            extra = "; periods " + "; ".join(f"{y}: {', '.join(p)}" for y, p in sorted(view.hmis_periods.items()))
        if name in ("web", "uploads", "state_figures") and "year" in frame.columns and not frame.empty:
            extra = "; years " + ", ".join(sorted(set(frame["year"].dropna().astype(str))))
        parts.append(f"- {name}: {len(frame)} rows{extra}")
    missing = not_in_survey(view)
    return ("This survey's tables:\n" + "\n".join(parts) + f"\n{len(view.figures)} figures in the catalogue."
            + (f"\n{missing}" if missing else ""))
