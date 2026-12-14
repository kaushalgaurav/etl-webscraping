# Reading the merged tables yourself (SQL)

`dashboard_master` (one row per district per period) and `dashboard_state` (one row per state
per year) hold every survey's merged data. Since migration `d7a3c51e9f20` (2026-12-11) each row is:

| Column | What it is |
|---|---|
| `id` | row number |
| `survey_id` | the survey |
| `_dataset_id` | the merge run that wrote the row |
| `_ingested_at` | when it was written |
| `unique_id` (`dashboard_master`) | the district |
| `state_id`, `state_name` (`dashboard_state`) | the state |
| `year` | the year |
| `figures` | **the data itself**: every figure of the row as name → value (JSONB) |

Figure names are the same as the old column names (`population_census`, `bcg_hmis`,
`web_<table>_<indicator>`). A figure a row doesn't have is simply not in its `figures`: that means
empty, as an empty cell did before. Numbers are numbers and text is text.

## In pgAdmin / DBeaver

Open the table and look at `figures`: each cell shows the row's figures, for example
`{"district_name_census": "Ludhiana", "bcg_hmis": 57896, "mr_hmis": 57767, …}`.
Double-click a cell to see it whole.

## Queries

```sql
-- every row of a survey, figures as one readable column
SELECT unique_id, year, figures FROM dashboard_master WHERE survey_id = 5;

-- chosen figures as normal columns (->> gives text; cast numbers to compute with them)
SELECT unique_id, year,
       figures->>'district_name_census'           AS district,
       (figures->>'population_census')::numeric    AS population,
       (figures->>'home_deliveries_hmis')::numeric AS home_deliveries
FROM dashboard_master
WHERE survey_id = 5;

-- one value per line (handy for searching a figure name)
SELECT unique_id, year, f.key AS figure, f.value
FROM dashboard_master, jsonb_each(figures) AS f
WHERE survey_id = 5 AND f.key LIKE '%deliver%';

-- which figures a survey has
SELECT DISTINCT jsonb_object_keys(figures) AS figure
FROM dashboard_master
WHERE survey_id = 5
ORDER BY 1;

-- rows that have a figure at all
SELECT count(*) FROM dashboard_master WHERE survey_id = 5 AND figures ? 'bcg_hmis';

-- a state value from a live feed
SELECT state_name, year, (figures->>'web_nha_cards_cards')::numeric AS cards
FROM dashboard_state
WHERE survey_id = 102
ORDER BY state_name;
```

`->` returns the JSON value and `->>` returns it as text. Filters on text work directly
(`figures->>'level_census' = 'district'`); for numbers cast first
(`(figures->>'population_census')::numeric > 1000000`).

The app reads these tables through `app/modules/merging/store.py`, which turns each row back into
one column per figure. Spec: `docs/superpowers/specs/2026-12-11-dashboard-figures-bundle-design.md`.
