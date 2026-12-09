# Data quality score before and after Clean

Date: 2026-12-04 · Status: approved, built 2026-12-08

## Why

When an admin presses **Clean** on Fetched Data, nothing tells them whether the data got better.
They should see a score for the data **before** cleaning and **after**, plus the reasons behind it,
so they can tell the cleaning helped (or that the table was already tidy).

## What the admin sees

```
Data quality   62 → 91   (+29)
  Filled-in cells        78% → 96%
  Numbers readable       70% → 99%
  Unique rows            96% → 100%   (14 duplicates removed)
  Places recognised      81% → 97%
```

- Right after Clean (the Clean reply carries it).
- Later, on Fetched Data's "Cleaning" column: `cleaned 4 Dec · quality 62 → 91`, with the breakdown on click.
- Scores from Auto refresh's nightly cleans are recorded too.

## The four checks (before = the raw rows read by this Clean, after = the clean rows it wrote)

Every check is a percentage. The score is their plain average, rounded to a whole number. A check
that doesn't apply (no number columns, no place columns) shows "—" and is left out of the average.

1. **Filled-in cells**: share of cells holding a real value. Blanks and placeholders (`NA`, `-`,
   `nil`… the cleaning code's `NULL_LIKE` list) count as empty **both** before and after, so turning
   `NA` into a blank doesn't fake a gain. It rises when empty rows are dropped. It can dip a little
   when junk text in a number column becomes a blank; that's correct, since the junk was never a value.
   Only columns holding at least one value are counted (in the shared Census/HMIS layers an empty
   column is another report's column). **Not used for HMIS** (found on real data, 2026-12-08): HMIS
   raw rows spread one place's values over several partly filled rows that master joins (5 rows for
   Patna, June), so raw HMIS is ~40% filled by layout, not by missing data.
2. **Numbers readable**: in number columns, the share of values stored as real numbers rather than
   text such as `"1,234"` or `"12%"`. A number column is one where at least 90% of the filled values
   read as numbers once commas and `%` are removed (the same rule Clean uses). Website raw values are
   always kept as text by design, so Website tables always start at 0% here. Website "after" =
   values as web_clean stores them when they are numbers; other text is left as it is (so a column
   of names doesn't look emptied).
3. **Unique rows**: share of rows that aren't exact copies of another row in the same fetch. The
   breakdown also gives the number removed.
4. **Places recognised**: share of distinct places (state, and district where there is one) found in
   the district master, looked up within their state. Measured the same way before and after. Census
   and HMIS names aren't rewritten by Clean, so this usually stays the same there. It still tells the
   admin how many places won't join. Website tables can improve (trimmed names).

Live feeds: their Clean is incremental (only new snapshots), so the score covers the rows cleaned in
that run. When nothing new arrived, no new score is recorded and the last one stays.

## How it's built (approach chosen: save every score)

Options considered:
1. Show it only in the Clean reply, without saving. Simplest, but the score is lost once the pop-up
   closes, and Auto refresh scores are never seen.
2. **Save every score in a new table and show the latest on Fetched Data (chosen).**
3. Tuck it into existing fields (`web_tables.match_summary`). Census and HMIS have no such field, so rejected.

Parts:
- **Scoring** is one pure function, used by all three sources. It gets counts from a raw frame and a
  clean frame. HMIS cleans dataset by dataset (12M rows), so counts are added up across datasets and
  the percentages are worked out once at the end. No frame is held twice.
- **Census, HMIS, Website** `build_clean` collect the counts while they clean, and add
  `quality: {before, after, checks}` to their reply. For Website (which can clean many tables in
  one call) the reply carries one score per table.
- **New table `clean_scores`**: survey, source (`census` | `hmis` | `web`), Website table (when web),
  score before/after, the four checks as JSON, rows before/after, time. It follows the Website-flow id
  pattern (BIGINT id, UUID `external_id`). One Alembic migration is generated, not applied.
- **Reading it**: `GET /warehouse/{connector}/quality?survey_id=&table=` gives the latest score
  (and a short history). `GET /warehouse/web/tables` gains a `quality` field per table.
- If the migration hasn't been applied yet, Clean still works and still returns the score. Saving
  is skipped with a warning, as the dashboard tables do.
- A Clean run without `survey_id` (all surveys) returns the score but saves nothing, since it
  doesn't belong to one survey.
- **Test `/ui`**: show the score after Clean and in the Cleaning column (UI commit kept separate, test_main only).
- **Laravel team**: the endpoint docstrings describe the new fields. I give a short note in chat to pass on.

## Not included

- Generic data.gov.in / API datasets (`ds_<id>` tables). They aren't on Fetched Data's Clean flow.
- Weighting the checks differently, or extra checks (outliers, impossible values). Easy to add later.
- Merged data (`/datasets/merge/clean`).

## Left to the builder

Exact JSON field names, how much history the GET returns (proposal: last 10), and where the
scoring function lives (proposal: `app/modules/cleaning/quality.py`).

## Seen on real local data (2026-12-08, read-only, nothing written)

- Census survey 101: 100 → 100 (already tidy from the API).
- HMIS largest file: 96 → 96 on numbers, unique, places; 89 places not recognised (post-2011
  districts and other spellings, e.g. Gurugram, Morbi, East Champaran). Scoring adds about 0.5 s per
  15k-row file, as much as the cleaning itself.
- Website (meghealth Tableau tables, Meghalaya infant deaths): 67-75 → 99-100, all from numbers
  stored as text becoming numbers.
