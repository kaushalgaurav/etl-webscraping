# Save without forms Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** The server proposes every Save choice for every found table (uploads and Website
searches). The admin checks one line per table and presses Save. Tables split over pages are
joined, merged cells are filled, and years are kept as written (calendar, April–March, part
years).

**Architecture:**

- A pure years module reads any year text.
- The file reader joins consecutive same-heading tables.
- A pure fill module spreads merged-cell labels.
- A rules module (`understand`) builds a `proposal` in each finding's signals at staging; a model
  module fills only the choices the rules left open, after staging, under a cap.
- Save takes two new optional fields, and Clean keys values by row and year.
- Downstream, the Dashboard compares only years of the same kind and never compares part years;
  Nima gets cautions.
- Last, the test portal and the guides.

**Tech Stack:** Python 3.10, FastAPI, SQLAlchemy, pandas, pdfplumber, `app/llm` (`json_reply`),
plain JS test portal.

**Spec:** `docs/superpowers/specs/2026-12-15-save-without-forms-design.md`

## Global Constraints

- **Tests:** `venv/bin/python -m pytest -q -p no:warnings`. Tests never call the real model:
  inject `FakeLlm` via `llm.client.set_client`.
- **No migration.** A part year lives in the year text; years-in-headings is a marker in
  `year_column`.
- **Commits:**
  - no `Co-Authored-By` / "Generated with" lines;
  - no push, branch `test_main`, no git worktrees;
  - the test portal (`app/static/ui/`) in its own `chore(ui): …` commit.
- **The model never produces or changes a number.** It proposes column names only, and every
  proposal is checked against the table by `understand.check_choice` before it is kept.
- **The admin always presses Save.** Nothing is saved at reading time.
- **Years are kept as written:**
  - `2019` stays `2019`;
  - `2019-20`, `2019/20`, `FY 2019-20` → `2019-2020`;
  - a part year is `"<year> (<note>)"`, e.g. `2024 (till April)`;
  - years are accepted from 1990.
- **Settings:** `PLATFORM_SCRAPE_SUGGEST_CHOICES` (default true, false in `tests/conftest.py`),
  `PLATFORM_SCRAPE_SUGGEST_CHOICES_MAX` (default 20).
- **Proposal sources:** `how` is `"rule"` or `"assistant"`. Every proposal has `evidence` text.
- **The Save body stays compatible.** The new fields `fill_merged: list["state"|"year"]` and
  `years_in_headings: bool` are optional.

## Review Focus

1. **A district listed twice inside one year block** (a data duplicate): the year fill must not
   invent a block boundary that gives rows a neighbour's year. The half without a label stays
   empty and is counted. Test in Task 3.
2. **A page holding a second, different table under the long one:** only same-heading tables are
   joined; the other stays its own table. Test in Task 2.
3. **One Year column mixing `2019` and `2019-20`:** each value is kept as its own kind, and the
   proposal's evidence says the column holds both kinds. Test in Task 4.
4. **No model key, the model answering a column that doesn't exist, or the cap reached:** the
   choice stays open ("needs a choice") and reading never fails. Tests in Task 5.
5. **The same PDF uploaded again with more pages** ("till April" → "till June"): the re-Save
   replaces the earlier table, because identity ignores the page range. Test in Task 2.

---

### Task 1: Years kept as written

**Files:**
- Modify: `app/modules/web_warehouse/years.py`
- Modify: `app/modules/scraping/importer.py` (`check_item`)
- Modify: `app/modules/warehouse/router.py` (`GET /warehouse/web/years`)
- Modify: `app/modules/web_warehouse/service.py` (Clean's year read, ~line 276)
- Modify: `app/modules/scraping/schemas.py` (`ImportItem.year` description)
- Test: `tests/web_warehouse/test_years.py`

**Interfaces:**
- Produces, in `years.py`:
  - `read_year(text, part_note: str | None = None) -> str | None`. It returns `"2019"`,
    `"2019-2020"` or `"2024 (till April)"`; it returns None for "Q2 2019", "Jan-Mar" or blank.
    `part_note` comes from a title's "(till April)" and is applied to that year.
  - `is_part_year(year: str | None) -> bool`
  - `year_kind(year: str | None) -> "calendar" | "financial" | None` (a part year has its base
    year's kind)
  - `base_year(year: str | None) -> str | None` (`"2024 (till April)"` → `"2024"`)
  - `known_years(today: date | None = None) -> list[str]`: every year from 1990 to the current
    one, calendar and financial, ordered by start year with the calendar year first
  - `normalise_year` and `financial_years` keep working as thin wrappers (callers outside this
    plan use them)
- Part-year words: `till`, `upto`, `up to`, `until`, `provisional`, `partial`, each optionally
  followed by a month. "2024 Till April" → `"2024 (till April)"`; "2024\nTill" →
  `"2024 (till)"`.

- [ ] **Step 1: Write the failing tests** in `tests/web_warehouse/test_years.py`:

```python
@pytest.mark.parametrize("text,year", [
    ("2019", "2019"), ("2019-20", "2019-2020"), ("FY 2019/20", "2019-2020"),
    ("1999", "1999"), ("2024 Till April", "2024 (till April)"), ("2024\nTill", "2024 (till)"),
    ("Q2 2019", None), ("", None), ("2019-21", None), ("1989", None)])
def test_read_year(text, year): assert years.read_year(text) == year
def test_title_part_note(): assert years.read_year("2024", part_note="till April") == "2024 (till April)"
def test_kinds(): assert [years.year_kind(y) for y in ("2019", "2019-2020", "2024 (till April)")] == ["calendar", "financial", "calendar"]
def test_known_years(): ys = years.known_years(date(2026, 12, 15)); assert ys[:2] == ["1990", "1990-1991"] and "2026" in ys and "2026-2027" in ys
def test_save_accepts_calendar_year(): ...  # check_item with {"year": "2003", ...} raises nothing
def test_years_route_lists_both_kinds(): ...  # GET /warehouse/web/years contains "2003" and "2003-2004"
def test_clean_keeps_calendar_year(db): ...  # a Website table saved with year_column holding "2019": web_master.year == "2019"
```

- [ ] **Step 2: Run them; they fail.** Run:
  `venv/bin/python -m pytest tests/web_warehouse/test_years.py -q -p no:warnings`.
  Expected: FAIL (`read_year` not defined).
- [ ] **Step 3: Implement.**
  - Add the functions above.
  - `check_item` checks `item["year"] in known_years()`, with the message "Year must look like
    2019 or 2019-2020."
  - The years route returns `known_years()`.
  - Clean reads the year with `read_year`.
  - `ImportItem.year` gets the description "A calendar year like 2019 or a financial year like
    2019-2020 (see GET /warehouse/web/years)."
- [ ] **Step 4: Run the file, then the suite.** Both pass, and existing year tests still pass
  (`normalise_year` unchanged for April–March input).
- [ ] **Step 5: Commit.** `feat(years): keep calendar, April–March and part years as written`

### Task 2: Join tables that run over pages

**Files:**
- Modify: `app/modules/scraping/files.py` (`_Reader.pdf`, `_Reader.docx`, a joiner)
- Modify: `app/modules/scraping/feeds.py` (`locator_matches`)
- Test: `tests/scraping/test_joined_pages.py`

**Interfaces:**
- Produces:
  - A joined table's locator is
    `{"source": "file", "file_url": …, "joined": True, "title": <title>, "headings": [<normalised headings>], "pages": [first, last]}`.
    One that wasn't joined keeps today's `page` / `table_index`.
  - `feeds.locator_matches(saved, found)`:
    - for non-feed locators it compares without the `pages` key;
    - a saved page-by-page locator (`page`) matches a found joined one with the same
      `file_url` whose `pages` range contains that page.
- Rules:
  - Headings are normalised by removing all whitespace and lower-casing, so "Sta te" equals
    "State".
  - A repeat of the heading row as a data row is dropped.
  - Only tables on consecutive pages (or consecutive Word tables) are joined, and only while the
    headings are equal.
  - The title is the first text line of the first page when it isn't one of the headings, else
    `"<prefix> - pages <first>–<last>"`.
  - The joiner keeps at most one pending table, so streaming (`on_table`) still hands tables
    over as they finish.
  - `scrape_max_rows` still applies to the joined table.

- [ ] **Step 1: Write the failing tests.** Make the PDFs with reportlab (already a dependency),
  in the style of the existing `tests/scraping/test_files.py` helpers:

```python
def test_three_pages_one_table(): # same headings on 3 pages (one heading written "Sta te") → 1 table, rows = sum, title = the page's title line
def test_different_table_on_a_page_stays_apart(): # page 2 also has a 2-column table with other headings → 2 tables
def test_streaming_hands_over_joined_table(): # read_file(..., on_table=cb) → cb called once with the joined table
def test_grown_file_replaces_earlier_save(db): # Save upload of 3-page PDF, re-upload same name with 4 pages, Save → replaced True, one upload_tables row
def test_old_page_locator_matches_joined(): assert feeds.locator_matches({"source": "file", "file_url": "u", "page": 2, "table_index": 0}, {"source": "file", "file_url": "u", "joined": True, "title": "t", "headings": ["a"], "pages": [1, 3]})
```

- [ ] **Step 2: Run them; they fail.** Run:
  `venv/bin/python -m pytest tests/scraping/test_joined_pages.py -q -p no:warnings`.
  Expected: FAIL.
- [ ] **Step 3: Implement** the joiner in `files.py`, used by `pdf()` and `docx()`, and the
  `locator_matches` change.
- [ ] **Step 4: Run the file, then `tests/scraping tests/uploads tests/workflows`.** Everything
  passes.
- [ ] **Step 5: Commit.** `feat(reading): tables that run over several pages are one table`

### Task 3: Fill merged cells

**Files:**
- Create: `app/modules/scraping/fill.py`
- Test: `tests/scraping/test_fill.py`

**Interfaces:**
- Produces:
  - `fill_states(df, district_col: str, state_col: str) -> tuple[DataFrame, dict]`
  - `fill_years(df, district_col: str, state_col: str | None, year_col: str, part_note: str | None = None) -> tuple[DataFrame, dict]`
  - `fill_merged(df, district_col, state_col, year_col, which: list[str], part_note=None) -> tuple[DataFrame, dict]`.
    It runs states, then years. The report is
    `{"state": {"filled": n, "left_empty": m}, "year": {…}}`.
  
  None of them modify the input frame.
- **State fill**, using the table's own labels only:
  1. Join consecutive non-empty state fragments that together name a state ("Andaman And
     Nicobar" + "Islands"), via `district_crosswalk.lookup_state`.
  2. Each label claims the maximal run of rows around it in which every row's district is either
     unknown or in that state (`district_crosswalk.find_district(name)` gives the candidate
     states).
  3. A run stops at a row whose district belongs only to other states, or at another label.
  
  An unknown district (e.g. "Vadodara MC#") inside a run takes the run's state. Rows that no
  run claims stay empty.
- **Year fill:**
  1. Split rows into blocks: a new block starts at a row whose (state, district) already occurred
     in the current block.
  2. Each block takes the one year label inside it (`years.read_year`).
  3. A block with no label, or with two different labels, stays empty and is counted.
  
  When every label sits on its block's first row, this gives the same result as filling
  downwards.
- **Part note:** `part_note` (from the title, Task 4) is applied to the last year only.

- [ ] **Step 1: Write the failing tests.**

```python
def test_state_label_in_the_middle(): # 5 Bihar districts, "Bihar" on row 3 → all 5 filled
def test_state_split_over_two_rows(): # "Andaman And Nicobar"/"Islands" on rows of Andaman, Nicobars → "Andaman And Nicobar Islands" (canonical) on both
def test_shared_district_name_takes_its_run(): # Aurangabad inside a Bihar run gets Bihar, inside a Maharashtra run gets Maharashtra
def test_year_label_mid_block(): # two years × 4 districts, "2000" on row 2, "2001" on row 7 → rows 0-3 "2000", 4-7 "2001"
def test_duplicate_district_does_not_borrow_a_year(): # Review Focus 1: block [A,B,C,B,D] with label on row 0 → rows 0-2 "2000", rows 3-4 empty, left_empty == 2
def test_block_with_two_labels_left_empty(): ...
def test_part_note_on_last_year(): # labels 2023, 2024 + part_note "till April" → last block "2024 (till April)"
```

- [ ] **Step 2: Run them; they fail.** Run:
  `venv/bin/python -m pytest tests/scraping/test_fill.py -q -p no:warnings`. Expected: FAIL.
- [ ] **Step 3: Implement `fill.py`.**
- [ ] **Step 4: Run them; they pass.**
- [ ] **Step 5: Commit.** `feat(reading): fill merged state and year cells from the table's own labels`

### Task 4: Proposals by rules (`understand`)

**Files:**
- Create: `app/modules/scraping/understand.py`
- Modify: `app/modules/scraping/staging.py` (`staged_table` adds `signals["proposal"]`; it needs
  the item's title, which is already in `TableItem`)
- Test: `tests/scraping/test_understand.py`

**Interfaces:**
- Consumes: `scoring.joinable`, `fill.fill_merged`, `years.read_year`,
  `district_crosswalk.lookup_state` / `find_district`.
- Produces:
  - `propose(df, title: str) -> dict`, the proposal:

```python
{"choices": {<ImportItem field>: {"value": …, "how": "rule"|"assistant", "evidence": str}},
 # fields: place_column, state_column | state_name, year | year_column (value "(column headings)"
 # with years_in_headings), indicator_column, columns, fill_merged
 "needs": ["year", …],            # ImportItem choices still open
 "years": ["2000", …, "2024 (till April)"], "fill": {…fill report…},
 "matched": int, "total": int}   # districts after the fill
```

  - `check_choice(df, field: str, value) -> str | None`: the evidence text when the value fits
    the table, else None. Task 5 uses it for the model's answers.
  - `item_from(proposal: dict) -> dict`: the ImportItem fields from `choices`. Save and the
    portal send these.
  - `YEAR_HEADINGS = "(column headings)"`.
- Rules (the spec's §6.2 table):
  - **State:**
    1. a column whose values are states;
    2. else a state named in the title or file name (`state_name`, evidence "from the title");
    3. else the one state every matched district belongs to.
  - **Year:**
    1. a column whose non-empty values are ≥80% `read_year` hits;
    2. else one year in the title;
    3. else ≥2 value headings that are years → `years_in_headings`.
    
    A range in the title ("2000 to 2024") is checked against what was found and reported in the
    evidence. It is never used alone. "(till April)" after the end year becomes the `part_note`.
  - **Figures** (`columns`): columns with `numeric_share` ≥ 0.8 that aren't the place, state or
    year columns.
  - **Fill:** `fill_merged` is proposed when a state or year column is <50% filled and filling
    raises it to ≥95%. Its evidence is, for example, "filled from merged cells: 15,842 rows".
- `needs` lists any of `place_column`, `state`, `year`, `columns` that no rule settled.

- [ ] **Step 1: Write the failing tests.**

```python
def test_malaria_layout(): # frame shaped like test doc.pdf (Year/State mid-block, "Sta te" joined already), title "District wise Malalria Data 2000 to 2024 (till April)" → choices place_column "District", state_column "State", year_column "Year", fill_merged ["state","year"], columns ["Total Cases","Total Deaths"], needs [], years[-1] == "2024 (till April)"
def test_state_from_title(): # title "Bihar district beds 2023", no state column → state_name "Bihar", year "2023"
def test_years_in_headings(): # District | 2019-20 | 2020-21 → year_column "(column headings)", years ["2019-2020","2020-2021"], columns both headings
def test_mixed_year_kinds_column(): # Review Focus 3: Year column "2019","2019-20" → year_column kept, evidence mentions both kinds
def test_needs_year_when_nothing_found(): ...
def test_check_choice_refuses_non_district_column(): assert understand.check_choice(df, "place_column", "Total Cases") is None
def test_staged_table_carries_proposal(): # staging.staged_table(TableItem(...)).signals["proposal"]["choices"]["place_column"]["value"] == "District"
```

- [ ] **Step 2: Run them; they fail.** Run:
  `venv/bin/python -m pytest tests/scraping/test_understand.py -q -p no:warnings`.
  Expected: FAIL.
- [ ] **Step 3: Implement** `understand.py` and the one line in `staged_table`.
- [ ] **Step 4: Run them, then `tests/scraping tests/uploads`.** Everything passes. Check that the
  API answers (`public_signals`) carry `proposal`.
- [ ] **Step 5: Commit.** `feat(reading): the server proposes every Save choice by rules`

### Task 5: The model, only for what the rules left open

**Files:**
- Create: `app/modules/scraping/understand_model.py`
- Modify: `app/core/config.py` (`scrape_suggest_choices: bool = True`,
  `scrape_suggest_choices_max: int = 20`)
- Modify: `tests/conftest.py` (`PLATFORM_SCRAPE_SUGGEST_CHOICES=false`)
- Modify: `app/modules/scraping/scan.py:436` and `app/modules/uploads/reading.py:114` (after
  `staging.judge`)
- Test: `tests/scraping/test_understand_model.py`

**Interfaces:**
- Consumes: `understand.check_choice`, `understand.item_from`, `json_reply`, `llm_client` (like
  `live_feeds/naming._ask`).
- Produces: `complete(findings: list, read_table: Callable[[finding], DataFrame], deadline: Deadline | None) -> int`.
  It returns the number of model calls made.
  - It acts only on findings with `suggested == "keep"` and a non-empty `proposal["needs"]`, at
    most `scrape_suggest_choices_max` of them, and stops when the deadline has expired.
  - One call per table. The call gets the title, headings, 10 sample rows, the choices already
    made and the needs. The answer is `{field: column name or value}`.
  - Each answer is checked by `check_choice`. A kept answer has `how: "assistant"` and leaves
    `needs`.
  - It does nothing when the setting is off or no client is configured, and any model error is
    swallowed and logged.
  - The finding's `signals` is reassigned, not mutated in place, so SQLAlchemy sees the change.

- [ ] **Step 1: Write the failing tests** (with `FakeLlm`; the setting switched on with
  `monkeypatch`):

```python
def test_open_year_filled_by_assistant(): # FakeLlm answers {"year_column": "Yr."} for a column of "FY19-20" values → choice how "assistant", needs []
def test_answer_naming_missing_column_dropped(): # {"year_column": "Nope"} → needs still ["year"]
def test_no_client_leaves_needs(): ...
def test_cap(): # 3 tables needing a choice, max 2 → 2 calls
def test_not_called_when_rules_settled_everything(): # calls == 0
def test_model_error_does_not_fail_reading(): # FakeLlm raises → reading job succeeds, needs kept
```

- [ ] **Step 2: Run them; they fail.** Run:
  `venv/bin/python -m pytest tests/scraping/test_understand_model.py -q -p no:warnings`.
  Expected: FAIL.
- [ ] **Step 3: Implement**, and call it from both places with each flow's `read_table` and
  deadline.
- [ ] **Step 4: Run them, then `tests/scraping tests/uploads`.** Everything passes.
- [ ] **Step 5: Commit.** `feat(reading): the assistant proposes only the choices rules left open`

### Task 6: Save applies the fill and years in headings

**Files:**
- Modify: `app/modules/scraping/schemas.py` (`ImportItem`: `fill_merged: list[Literal["state","year"]] = []`,
  `years_in_headings: bool = False`)
- Modify: `app/modules/scraping/importer.py` (`check_item`, `value_columns`, `raw_rows`,
  `_save_one`)
- Modify: `app/modules/uploads/saving.py` (same calls)
- Modify: `app/modules/web_warehouse/service.py` (`_rebuild` keys non-long rows by
  `(row_number, year_text)`)
- Test: `tests/scraping/test_save_proposals.py`

**Interfaces:**
- Consumes: `fill.fill_merged`, `understand.YEAR_HEADINGS`, `years.read_year`.
- Rules:
  - **`fill_merged`** needs a `place_column`, plus a `state_column` for "state" and a
    `year_column` for "year" (otherwise 422 "Filling merged cells needs the … column."). The
    staged frame is filled before the raw rows are written. The part note is the proposal's.
  - **`years_in_headings: true`:**
    - `year_column` is stored as `YEAR_HEADINGS`, and `year` must be empty;
    - every kept column's heading must be a year (otherwise 422 naming it);
    - each value's `year_text` is its heading read by `read_year`, and its `column_name` is the
      table's name.
  - Clean keys values by `(row_number, year_text)`, so one row yields one value per year.
- The record card's `notes` add "merged cells filled: state, year" when used.

- [ ] **Step 1: Write the failing tests.**

```python
def test_save_with_fill_gives_every_row_its_year_and_state(db): # upload the malaria-layout CSV, Save with item_from(proposal) → upload_raw rows all have state_text and year_text; Clean+master: 2 districts × 2 years matched
def test_save_years_in_headings(db): # Website table District|2019-20|2020-21 → web_master has year 2019-2020 and 2020-2021 for each district, one figure named after the table
def test_fill_without_year_column_422(): ...
def test_heading_not_a_year_422(): ...
def test_plain_save_unchanged(db): # an existing-style item without the new fields saves exactly as before
```

- [ ] **Step 2: Run them; they fail.** Run:
  `venv/bin/python -m pytest tests/scraping/test_save_proposals.py -q -p no:warnings`.
  Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run them, then the full suite.** Everything passes.
- [ ] **Step 5: Commit.** `feat(save): Save fills merged cells and reads years from headings`

### Task 7: Calendar and part years downstream

**Files:**
- Modify: `app/modules/dashboard_report/frame.py`:
  - `trend_slices` keeps only the current year's `year_kind`;
  - part years are never in `trend_slices` comparisons. `previous_year` of a part year is None,
    and a part year is never another year's previous;
  - the slice label "(Website data only)" becomes "(no HMIS data)".
- Modify: `app/modules/dashboard/projection.py` (skip part years and other-kind years)
- Modify: `app/modules/merging/run.py` (the merge notes)
- Modify: `app/modules/agent/query/checks.py` (`notes`)
- Test: `tests/dashboard_report/test_year_kinds.py`, `tests/agent/query/test_year_kinds.py`,
  `tests/merging/test_year_kinds.py`

**Interfaces:**
- Consumes: `years.year_kind`, `years.is_part_year`, `years.base_year`.
- Behaviour:
  - The merge notes add "Years written two ways (2019 and 2019-2020) were not joined on year: …"
    when the merged tables' years mix kinds.
  - Nima's `run_query` cautions:
    - "2024 is a part year (till April); don't compare it with full years." when a result reads
      a part year;
    - "Calendar years (2019) and April–March years (2019-2020) are different periods." when a
      result mixes kinds.

- [ ] **Step 1: Write the failing tests.**

```python
def test_previous_of_calendar_year(): assert frame.previous_slice(opts, slice_2019).year == "2018"
def test_trend_stays_in_one_kind(): # options 2018, 2019, 2018-2019, 2019-2020; current 2019 → years ["2018","2019"]
def test_part_year_has_no_previous_and_is_no_ones_previous(): # 2023, "2024 (till April)", 2025 → previous of part None; previous of 2025 None
def test_projection_skips_part_year(): ...
def test_findings_no_change_against_part_year(db): # Dashboard view on a survey with 2023 and "2024 (till April)" → no "change" finding compares them
def test_merge_note_on_mixed_kinds(db): ...
def test_nima_cautions_part_year(db): ...
```

- [ ] **Step 2: Run them; they fail.** Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run them, then the full suite.** Everything passes.
- [ ] **Step 5: Commit.** `feat(years): calendar years compare only with calendar years; part years are never compared`

### Task 8: End to end with the malaria layout

**Files:**
- Test: `tests/uploads/test_malaria_pdf.py`

- [ ] **Step 1: Write the test.** Build a 4-page PDF with reportlab in the `test doc.pdf` layout:
  - the title line "District wise Malalria Data 2000 to 2024 (till April)";
  - Year and State printed mid-block;
  - one heading written "Sta te";
  - years 2023 and 2024, two states, an "Andaman And Nicobar"/"Islands" split.
  
  Then upload it through the API (local storage), read it and check:
  - one table, and the proposal needs nothing;
  - Save with `understand.item_from(proposal)`, then Clean and master;
  - every district appears in both years, and the last year is `2024 (till April)`;
  - Merge with Census works, and the Dashboard view has no change finding between 2023 and the
    part year.
- [ ] **Step 2: Run it.** If it fails, the fault is in Tasks 1–7: fix it there, with a test in
  that task's file. Expected: PASS.
- [ ] **Step 3: Commit.** `test(uploads): the malaria PDF layout from upload to Dashboard`

### Task 9: Test portal and guides

**Files:**
- Modify: `app/static/ui/app.js` (the upload review and Website search Save)
- Modify: `tests/test_local_ui.py`
- Modify: `docs/frontend-guide.md` (§1.4–1.5, §1a.6–1a.7), `docs/dashboard-frontend-guide.md`
  (period labels, part years), `CLAUDE.md` (Website tab / uploads sections)
- Test: `tests/uploads/test_guide_examples.py` (the new example blocks)

**Interfaces:**
- The portal draws one block per ticked table from `signals.proposal`:
  - each choice with its evidence and a badge ("assistant's guess — check");
  - "needs a choice: <what>";
  - Change… opens the existing form filled from `item_from`;
  - Save sends one item per table (the proposal's fields, or the changed form);
  - a table with `needs` blocks Save until it's chosen or unticked. The message is
    "1 table needs a choice".
- The years drop-down uses `GET /warehouse/web/years` (both kinds).

- [ ] **Step 1: Add the checks** to `tests/test_local_ui.py`:
  - `test_save_uses_proposal`: `"signals.proposal"`, `"Change…"`, `"needs a choice"` and
    `"assistant's guess"` are in app.js;
  - `test_save_sends_new_fields`: `"fill_merged"` and `"years_in_headings"` are in app.js.
  
  In the guide check, add a `<!-- response: GET /uploads/{upload_id} -->` example that includes
  `signals.proposal`.
- [ ] **Step 2: Run them; they fail.** Run:
  `venv/bin/python -m pytest tests/test_local_ui.py tests/uploads/test_guide_examples.py -q -p no:warnings`.
  Expected: FAIL.
- [ ] **Step 3: Change app.js and the guides.** Walk the flow by hand once on a throwaway server
  (own SQLite, no bucket, `app.main_local`) with the Task 8 PDF.
- [ ] **Step 4: Run the full suite.** Everything passes.
- [ ] **Step 5: Commit twice:**
  - `chore(ui): one-line Save from the server's proposals (test_main only)` with `app/static/ui/`
    and `tests/test_local_ui.py`;
  - `docs: Save without forms in the portal guides` with the docs and the guide test.
