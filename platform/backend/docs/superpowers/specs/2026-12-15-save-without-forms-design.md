# Save without forms: the server proposes every choice (uploads and Website searches)

Date: 2026-12-15. Status: approved for planning (user, 2026-12-15: "proceed with planning", taking the builder's picks in §9).

## 1. Why

Saving a table today means one form per table: district column, state (column or one state),
year (one year or a column), indicator column, columns to keep. The admin fills it by hand, table
after table. The test file `test doc.pdf` ("District wise Malalria Data 2000 to 2024 (till April)",
347 pages) shows how bad it gets:

- **347 forms.** The reader (`scraping/files.py`, `_Reader.pdf`) makes one table per page, so one
  long table becomes 347 tables.
- **Empty Year and State.** Both are merged cells, printed once in the *middle* of their block
  ("2000" only on page 7 of the block running over pages 1–13; "Andhra Pradesh" beside Medak,
  halfway down its districts). Almost every row's Year and State is empty.
- **The form never picks a year column.** It always opens on "one year for all rows", with no year.
- **"2000" is thrown away.** `web_warehouse/years.normalise_year` accepts only April–March years
  ("2019-20"), and the year list starts at 2005.

The user (2026-12-15): this is "a permanent headache", in uploads and in the Website flow.

## 2. Goals

1. **The server proposes every Save choice for every table.** That is the district column, the
   state (a column, or one state for the table), the year (a column, one year, or the column
   headings), the indicator column for long tables, and the columns holding figures. The admin sees
   one line per table and presses **Save**. The full form opens only on **Change…**.
2. **The admin always presses Save** (user, 2026-12-15). Nothing is saved without it.
3. **One table that runs over several pages is one table.**
4. **Merged cells are filled.** A year or state printed once inside its block is given to every row
   of that block.
5. **Years are kept as the file writes them** (user, 2026-12-15: not every table lines up with
   HMIS):
   - a calendar year stays `2019`, and an April–March year stays `2019-2020`;
   - any year is accepted, before 2005 too;
   - a part year ("2024 (till April)") is saved as `2024` and marked as a part year.
6. **Years across the top** (columns `2019-20 | 2020-21 | …`): each heading becomes that value's
   year. This was proposed by the builder and not objected to.
7. **Rules first, the model only where the rules can't decide** (user, 2026-12-15: approach C).
   A choice the model made is shown as the assistant's guess, never as a fact.
8. **The same for uploads and Website searches.** The two share the review screen, the Save and
   the warehouse already.

## 3. Non-goals

- **Saving without the admin's click**, even when everything is recognised.
- **Scanned PDFs and pictures.** They stay out (they need OCR).
- **Joining tables from different files**, or different tables of one page, into one. Only pages in
  a row of one document with the same headings are joined.
- **Converting calendar years to April–March years**, or the other way.
- **Reading values hidden behind a dashboard's own filters** (unchanged).

## 4. Anti-goals (a failure even if it works)

- **The model never produces or changes a number.** It only proposes which column means what,
  and the server checks every proposal against the real table before showing it. That is the
  project's rule: LLMs never compute numbers.
- **A guess never looks like a fact.** Every proposal says where it came from: a rule (with its
  evidence, e.g. "41 of 43 values are districts") or the assistant (a "guess, check it" badge).
- **A wrong fill must not go unseen.** Filling merged cells may only use the table's own labels,
  and the line says that it filled them ("State: filled from merged cells"). Rows the fill can't
  place are left empty and counted, never given a neighbour's value by default.
- **Different kinds of year never quietly join.** A merge joins on year only where the years are
  written the same way. Where a calendar-year table meets an April–March table, the merge's notes
  say they weren't joined on year.
- **No new forms appear for things the server could have proposed.** A table goes to "needs a
  choice" only for what neither the rules nor the model could settle, and it names what that is.

## 5. What the admin sees

The review screen (upload review, and the Website search's results) lists tables as today. Each
ticked table shows its proposals in one block, with **Change…** to open the existing form filled
with them:

```
☑ District wise Malalria Data 2000 to 2024 (till April)        347 pages → 1 table
   Districts: "District" · 15,842 of 16,010 matched
   State: "State" (filled from merged cells)
   Years: 2000 … 2024, from "Year" (filled from merged cells) · 2024 is a part year (till April)
   Figures: Total Cases, Total Deaths
   [Change…]

☑ Bed strength 2023                                        needs a choice: year
   Districts: "District name" · 36 of 38 matched
   State: Bihar (from the title)
   Years: — not found —                                     [Choose year]
   Figures: Beds, Doctors (assistant's guess, check it)
   [Change…]
                                                         [ Save 2 tables ]
```

- **Save sends the proposals** (or the admin's changes) in the existing Save body. A table
  that still needs a choice blocks only itself: Save says "1 table needs a choice" and saves the
  rest only if the admin unticks that one.
- **Change…** is the current form, opened already filled with the proposals.

## 6. How it works

### 6.1 Joining pages (reading time)

After a file is read, the reader joins tables on **consecutive pages** of one PDF whose headings
are the same, after normalising spaces, so "Sta te" counts as "State". A header row repeated on
each page is dropped. A Word document is handled the same way when it repeats headings. The
joined table:

- is titled from the page's own title line where there is one (here "District wise Malalria Data
  2000 to 2024 (till April)");
- otherwise is titled "`<file>` - pages 1–347";
- has a locator covering the page range.

### 6.2 Proposals: rules first

A new step (call it *understand*), run when tables are staged, for uploads and searches alike.
Its result goes in the finding's signals as `proposal`. For each choice it records the value,
where it came from and the evidence:

| Choice | Rule (`how: "rule"`) |
|---|---|
| District column | today's `scoring.joinable` (most values match the district list) |
| State | a column whose values are states (today); else a state named in the title or file name; else the state every matched district belongs to |
| Year | a column whose filled values are years (calendar or April–March); else a single year in the title; else years as column headings; a range in the title ("2000 to 2024") is checked against what was found, never used alone |
| Indicator column | today's long-table signs (one row per district per indicator) |
| Figures | columns that are mostly numbers and aren't the place, state or year |

**Merged-cell fill** (after the columns are known; the table's own labels only):

- **State:** each state label is given to the run of rows around it whose districts belong to that
  state in the district list. A district in two states (Aurangabad) takes the state its run
  already has.
- **Year:** a block ends where a district appears again in the same state. Each block takes the
  one year label inside it. A block with no label, or with two labels, is left empty and counted.
- **Plain top-to-bottom fill** (a label on the first row of its block) is used when the labels sit
  on each block's first row.

### 6.3 The model, only for what rules left open

When a choice is still open, one model call per table proposes it. Examples are an odd heading
("Dist./Block"), years written as "FY 19-20 Q2", or figures mixed with code columns. The call uses
the existing client and `json_reply`, like `live_feeds/naming.guess`. It gets the headings, the
title, a few sample rows and what the rules already found. It must answer with **column names from
the table** only.

The server checks the answer the same way it checks a rule's proposal (the column exists, its
values are districts / states / years / numbers) and drops whatever fails. A kept answer is
`how: "assistant"`. No model key, a setting turned off, or a failed call all mean the choice stays
open ("needs a choice"); reading never fails because of the model.

### 6.4 Years

- **Kept as written.** `2019` is a calendar year. `2019-20`, `2019/20`, `FY 2019-20` are stored as
  `2019-2020`.
- **Anything else is not a year**, unless the model proposed a reading and the admin kept it.
  Examples are "Q2 2019" and "Jan-Mar".
- The years list for "one year for all rows" offers both kinds, back to 1990.
- **A part year** ("till April", "upto Dec", "(provisional)" beside a year) is kept as the year
  plus a note. Dashboards, reports and Nima say "part year" beside it and never compare it as a
  full year.
- **Merge:** joins on year as today. A survey whose tables mix the two kinds of year gets a note
  naming them, and their rows simply don't share years.

## 7. Save and after

- **The Save body doesn't change** (`place_column`, `state_name` / `state_column`, `year` /
  `year_column`, `indicator_column`, `columns`). The portal fills it from the proposals.
- Two new options are needed:
  - `years_in_headings: true`: the kept columns are years and each value takes its column's year;
  - `fill_merged: ["state", "year"]`: the fill from §6.2 is applied at Save.
  
  Both appear in the proposals, so the portal only passes them on.
- **The tables API answers** (`GET /uploads/{id}`, `GET /scrape/scans/{id}`) gain each table's
  `proposal`. The guides (`docs/frontend-guide.md` §1.4–1.5 and §1a) describe the one-line
  screen, the badges and "needs a choice".
- **The test portal** (`app/static/ui`, own commit, `test_main` only) shows the one-line screen
  and Change….

## 8. Tests

- `test doc.pdf`'s layout, rebuilt in a test (a few pages, merged Year and State in the middle of
  blocks, a district name shared by two states, a "Sta te" heading):
  - one table;
  - every row gets its year and state;
  - years 2000 … 2024, with 2024 a part year;
  - the proposals need no change, and Save → Clean → master give the right values.
- Every rule on its own: state from the title, year from the title, years as headings, long table,
  figures vs code columns.
- The model:
  - an answer naming a column that doesn't exist is dropped;
  - a "district" column whose values aren't districts is dropped;
  - no key → "needs a choice";
  - never called when rules decided everything.
- Years: `2019` stays `2019`; `2019-20` → `2019-2020`; a merge of a calendar-year table beside
  HMIS joins no years and says so; 1999 is accepted.
- A Website search table gets the same proposals as the same table uploaded.

## 9. Decided after the builder check (the builder's picks; the user said "proceed with planning")

1. **Calendar years work everywhere, in this project.** A calendar year is a period like any other.
   - The Dashboard's period filter lists `2019` and `2019-2020` separately.
   - "Previous year" (Dashboard, reports, findings, Auto refresh snapshots) compares a year only
     with the year before **of the same kind**: `2019` with `2018`, never with `2018-2019`.
   - `kpi/aggregation` counts a table's figure once per district per year, whatever the kind.
   - Nima's view and its one-year checks accept either kind and never put the two kinds in one
     comparison.
   
   *Cost if wrong:* more surfaces touched than a reading-only change.
2. **Part years are shown, always labelled, and never compared.** A part year shows as "2024
   (part year: till April)". It is left out of:
   - year-on-year changes, the comparison in trends (the point is drawn, marked), findings,
     insights and projections;
   - Nima's year-to-year comparisons. Nima's results carry a caution whenever it reads a part year.
3. **A joined table is recognised by file + title + headings, never by its page range** (the
   builder's call). A file that grows ("till April" → "till June") still replaces its earlier save.
   - Tables already saved page by page are left as they are.
   - A Website refresh source with a page-by-page locator that now finds a joined table matches it
     when that page lies inside the joined table. Otherwise it reports "table not found", as today.
4. **Laravel keeps working unchanged** (the builder's call). Every change is additive:
   - proposals are new fields;
   - the Save body keeps its fields (two optional ones are added);
   - the years list only gains entries.
   
   Page joining does change which tables are listed, which is the point. Ship it all at once; the
   portal adopts the one-line screen when it can.
5. **Model cost** (the builder's call): at most 20 model calls per upload or search, inside the
   reading job's own time budget. Beyond that, or past the budget, the choice stays "needs a
   choice". The setting is `PLATFORM_SCRAPE_SUGGEST_CHOICES` (on by default, off in tests).

## 10. Left to the builder

- Where *understand* lives and the exact shape of `proposal`.
- The wording of evidence and badges.
- The model prompt and its setting name, like `PLATFORM_SCRAPE_SUGGEST_NAMES`.
- How a joined table is staged.
- How the part-year note is stored (a column on the table or per value) and shown downstream.
- The order of the work.
