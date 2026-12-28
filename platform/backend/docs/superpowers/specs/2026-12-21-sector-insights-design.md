# Sector insights: upload, dashboard, estimates and what-if — design

Date: 2026-12-21. Status: approved; all three stages built 2026-12-22, stage 1 moved into the ETL backend the same day at the developer's request (§5.1); calls made while building: §5.5, §9.
Sample data: `platform/backend/ihme_data.xlsx` (not committed). Test evidence: throwaway
script in the session scratchpad, summarised in §3.

## 1. Intent

The client wants a new section of Nimbli, separate from the survey ETL, that works for any
sector (health, education, agriculture, climate…), not only health.

A portal user creates a **sector** (for example "Maternal health, IHME", topic "health"),
uploads that sector's data files, and straight away sees:

- a **dashboard** for the sector: trends, rankings, maps, breakdowns, insights; switching
  the indicator, place or year updates it;
- **estimates** of where each figure is heading in the coming years, each with a range;
- a **what-if**: change one or more figures and see how the others move, including chains
  (x1 moves x2, and both move y), today and in the estimates;
- **which factor to work on**: for a figure someone wants to improve, which factor moves it
  most, what it would take to reach a goal, and whether any place has ever moved that fast.

**Who and why (user, 2026-12-21):** anybody with portal access (users and admins) uses it,
to make better decisions about which factor to work on to reach a goal.

**Fully automatic (user, 2026-12-21):** after an upload, the dashboard and estimates appear
with no human review, approval or data check anywhere. Nobody confirms how a file was read
or which figures affect which. The system decides alone, so it must be honest about how
sure each answer is.

## 2. Goals, non-goals, anti-goals

**Goals**
- Upload Excel/CSV files into a sector; the system reads them by itself: places, years,
  categories, values, and low/high ranges when the file has them.
- A dashboard per sector, drawn by the portal's existing generic chart box.
- Estimates for every figure with enough history, chosen per figure by a contest between
  three methods on the sector's own data (§5.6), with ranges measured in that contest.
- A web of arrows between figures: **exact** arrows (parts and totals, rates from counts)
  found and checked in the data; **pattern** arrows only where meaning allows them and the
  data backs them (§5.8).
- A what-if that follows the arrows, step by step, for today and the estimate years.
- Which factor moves a figure most, what it would take to reach a goal, and how that
  compares with what places have actually achieved.
- Fixed-sentence insights, as in the survey Dashboard.
- Kept apart from the survey data: its own tables, never mixed with surveys (§5.1).

**Non-goals (first version)**
- Mixing sector data with ETL surveys (Census, HMIS, Website tables, merges).
- Nima (chat), PDF reports, Hindi.
- Saving or sharing named scenarios (the what-if is computed on each request).
- A what-if over many places at once (one place at a time).
- Estimates and pattern arrows for quarterly or monthly data (they are read and shown,
  but get neither until a later stage).
- Finding permanent breaks in a series (a change of definition); only temporary unusual
  years (§5.5).
- Hand corrections of how a file was read. This may come later as optional settings, never
  as a step before the dashboard shows.
- Partner (white-label) filtering. The partner is stored, not used.

**Anti-goals (a failure even if it works)**
- Any step where a person must approve, review or confirm before the dashboard, estimates
  or what-if appear.
- A pattern arrow worded as a cause ("X will reduce Y"), or shown like an exact arrow.
- A pattern arrow between two figures on the same step of the results chain (§5.8). This is
  what stops "cut haemorrhage deaths and sepsis deaths fall".
- A number or a sentence holding a number written by the assistant (LLM). The assistant
  reads names and returns choices; code checks every answer and produces every number.
- Estimates learned from unusual years, estimates without a range, or a method whose
  misses were never measured on the sector's own data.
- Adding shares or rates across places (states' "% of deaths" never become an India value).
- Sector code reading or writing the survey tables, or running chronos beside the survey
  forecast (§6).
- A dashboard showing a half-finished build.

## 3. Evidence (sample file, 2026-12-21)

**The sample.** IHME Global Burden of Disease estimates: deaths from 12 maternal causes as
a share of all deaths ("Deaths (% of all deaths)", stored as fractions, 0.0668 = 6.68%),
India plus 31 states, 2010–2023, each value with an upper and lower bound. 5,376 rows on
sheet "Data". The other two sheets are views of the same numbers: "Trend by Year" (years
as columns plus a "Change 2010–23 (pp)" column) and "State x Cause" (a states × causes
matrix with a "change the year in B3" switch, shading within each cause column). That
matrix is the client's own sketch of "change it and the table updates".

**Facts checked in the data:**
- The 10 smaller causes add up exactly to "Maternal disorders" in every state and year
  (sum ÷ total = 1.000 everywhere).
- "Maternal and neonatal disorders" also holds neonatal disorders, which the file doesn't
  have. Maternal disorders are 2–19% of it, so it is *not* the sum of what the file holds.
- Lower bound ≤ value ≤ upper bound in every row.
- 2020–21 dip and bounce back in almost every series (Bihar, all maternal and neonatal
  disorders: 5.0% → 3.5% → 4.1% for 2020, 2021, 2023). The figures are shares of all
  deaths, and COVID raised all deaths.

**Today's ETL can't show this file.** An uploaded table without a district column is marked
"no district column" and never reaches the merge or the Dashboard
(`web_warehouse/service._reason`). The file reader (`scraping/files.read_file`) returns all
three sheets as three tables and misses the "State x Cause" header row (its columns come
out as "Unnamed: 1…"). The state matcher (`district_crosswalk.lookup_state`) knows 29 of
the 32 places. It doesn't know "India", "Jammu & Kashmir and Ladakh" or "Other Union
Territories".

**Patterns can't be told apart from causes by the data alone.** Across the 31 states,
haemorrhage and sepsis deaths fell almost in step. The correlation of their 2010–23 changes
is 0.88, and of their levels 0.95. Then I removed each state's own level and the all-India
trend, which is the strongest standard check a system can run by itself. The correlation
was still 0.91, and it held in both halves of the period (0.83 for 2010–16, 0.95 for
2017–23). A learner would conclude that "10% fewer haemorrhage deaths go with 9.6% fewer
sepsis deaths". That is false: both most likely fell because care improved in general. IHME
also builds each cause's estimate from shared inputs, so its causes move together partly
because of how they are made. So the protection against false arrows has to come from what
the figures mean (§5.8), not from more tests on the numbers.

**Estimates: no single method wins (backtest).** I hid the last two years of all 384 series
(32 places × 12 causes) and had each method guess them. The typical miss is the median
absolute % error. The range column is how often the model's 5–95% band held the real value.

| Method | Normal years: learn 2010–17, guess 2018–19 | After COVID: learn 2010–21, guess 2022–23 |
|---|---|---|
| Same as last year | 13.4% | 21.6% |
| Straight line through the last 5 years (log scale) | **3.9%** | 30.2% |
| … with 2020–21 skipped | – | **14.3%** |
| Same as last normal year (2019) | – | 30.7% |
| chronos-3-mini (pretrained) | 6.6% (range held 99%) | 51.0% (range held 63%) |
| … with 2020–21 marked unusual | – | 19.5% (range held 99%) |

- On IHME's smooth, already-modelled figures, a straight line beats the pretrained model.
  On HMIS data (spec `2026-12-14-predictive-estimates-design.md` §3) the opposite held: the
  straight line was worst and chronos-3-mini best. The kind of data decides the best method.
- Unusual years must be skipped. Left in, chronos read the COVID dip as a trend and missed
  by 51%.
- chronos's own ranges were too wide here (99% held for a 90% band), so ranges should be
  measured on the sector's data instead (§5.6).
- 384 series × 3 methods took under 10 seconds on a laptop CPU.

**Ranges must come from several start years (builder check, 2026-12-21).** Ranges measured
on a single hidden window lean on one calendar year per step, which every place shares. On
the sample they held the real value only 26% (step 1) and 68% (step 2) of the time in a
later check. The fix was tested on the sample:
- the contest runs from five start years (last learning year 2018, 2017, 2016, 2015, 2014);
- the misses are pooled, so each step rests on 3–5 different calendar years;
- the range is even on both sides: estimate ± the 80th percentile of the absolute misses.

In a leave-one-start-year-out check, these ranges held the real value **76%** of the time
with the straight line and **77%** with same-as-last-year (6,912 checks each; target "about
8 in 10"). Uneven 10th–90th percentile ranges held 67% and 82%, which is less steady
between methods.

**Which factor: the rule matters (builder check, 2026-12-21).** The question is what
happens if a lever moves at the pace the best quarter of states managed, measured against
the lever's own expected path. For Bihar's maternal deaths by 2028 (straight-line
estimates, 2020–21 skipped), the ranking is:

| Part | Bihar's yearly change | Best quarter's | Gain by 2028 (points of % of all deaths) |
|---|---|---|---|
| Other direct maternal disorders | −1.0% | −7.7% | 0.018 |
| Indirect maternal deaths | +2.0% | −4.9% | 0.014 |
| Maternal hemorrhage | −7.4% | −10.8% | 0.013 |

Haemorrhage is the biggest part (32%), but Bihar already cuts it nearly as fast as the best
states. "Other direct" causes are almost flat there while the best states cut them by
nearly 8% a year. The ranking weighs both the size of a part and how far the place lags.
Applying the push on top of the expected path instead would count the general decline
twice and put haemorrhage first.

## 4. Approaches considered

**The what-if (picked: C)**

| | Approach | Trade-off |
|---|---|---|
| A | One learning model per figure guesses it from all the others; change inputs and it re-predicts (like Power BI's "key influencers") | Automatic and always answers, but would confidently say that fighting haemorrhage cuts sepsis. It can't explain a ripple step by step, and figures that predict each other give no consistent answer. Dropped: it works against helping people decide. |
| B | Exact arrows only (parts and totals, rates from counts), found and checked in the data | Never wrong and covers the sample fully, but files without arithmetic links (teachers and exam results, rainfall and yield) get an empty what-if |
| **C** | **Exact arrows plus pattern arrows ordered by meaning**: the assistant places each figure on a step of a results chain from its name, pattern arrows only point forward along it, and the data decides which survive | Works for any sector and stays honest. More work. Pattern arrows remain "likely", never proof, and a figure the assistant misplaces can still get a wrong arrow if the data also backs it |

**Estimates (picked: contest)**

| | Approach | Trade-off |
|---|---|---|
| 1 | chronos-3-mini for everything, as in the survey Dashboard | Simple and proven on HMIS, but beaten by a straight line on the sample (3.9% vs 6.6%) and its ranges are too wide there |
| 2 | Pick the best method per single series | Too few points per series. It didn't help in the 14 Dec test |
| **3** | **Contest per figure across all its places, from several start years** (same as last year, straight line, chronos-3-mini); the winner estimates, and the range comes from its pooled misses | Fits each file's kind of data, ranges honest for that file (76–77% held on the sample). chronos runs once per start year, plus once for the final estimates. Needs enough years (§5.6) |

**Where it runs (picked: a, by the developer on 22 Dec; b was built first and judged over-engineering)**

| | Approach | Trade-off |
|---|---|---|
| **a** | **New module inside the ETL app** | Least work: reuses the app, database, migrations, login, jobs, upload storage and forecast runner. Separate by its own tables only |
| b | Separate app in the same repository: own process, database, address and job pool; imports a short list of self-contained helpers from `app` | Separate where it matters (data, load, crashes, deploy) while reusing the file reader, charts, forecast worker, assistant client and login check |
| c | Separate repository and service | Fullest separation, but every shared helper is copied and drifts |

## 5. Design

### 5.1 Where it lives (developer, 22 Dec)

- A module of the ETL backend: `app/modules/sectors/` (router, service, schemas and the build's
  parts), routes under `/sectors`, tables in `app/models/sectors.py`, its migration in the ETL's
  chain. No separate process, database, settings or migrations: a first build as a separate app
  was judged over-engineering.
- It reuses: the file reader (`scraping/files.read_file`), years, the crosswalk, the uploads
  storage (S3 presigned POST or local folder, `PLATFORM_UPLOADS_*`, `PLATFORM_MAX_UPLOAD_MB`), the
  jobs runner, the login check and rule table, the Dashboard's chart builders and map outlines,
  and the forecast runner and worker.
- A build is job `sector_build` on the **single forecast worker**, so chronos never runs for a
  sector and a survey at the same time. A restart's job reaper marks a cut-off build failed.
- It never reads or writes the survey tables.

### 5.2 Sectors, login and access

- **Laravel owns the list of sectors and who may open them**, exactly as it owns surveys.
  It creates a sector in its own database, decides access, and signs the usual note for each
  call. My call, because it keeps one access model and the backend never decides who sees
  what.
- **The note:** the ETL's own note (`docs/service-auth-contract.md`, `aud: "etl"`), naming
  - `sector` (number) instead of `survey` (`survey: null`; never both);
  - `access` view|edit on that sector, as today;
  - optional `partner`, stored on the sector, not used for filtering yet.

  Rules `sector_view()` / `sector_edit()` in `app/core/access.py`; modes as in the ETL.
- **Rules:**
  - view: everything that only reads, including what-if and levers, which change nothing;
  - edit: name and topic, uploads, deleting a file, rebuild;
  - admin: any sector.

  Every route has a rule, and a test checks it, as in the ETL.
- `PUT /sectors/{sector_id}` `{name, topic}` (edit) creates or renames the backend's own
  sector row. `topic` is free text (≤ 60 chars) and only gives the assistant context.

### 5.3 Upload and the build

- **Upload** works like the ETL's uploads (spec `2026-12-14-file-uploads-design.md`):
  1. `POST /sectors/{id}/uploads` `{files: [{name, size}]}` → a presigned S3 POST per file,
     under the uploads prefix (`PLATFORM_UPLOADS_S3_PREFIX`) + `sectors/<sector>/<upload>/<n>-<name>`.
  2. The browser sends each file straight to S3.
  3. `POST /sectors/{id}/uploads/{upload_id}/start` checks the files are there and queues
     a build (202 with the build id).

  Without a bucket, files go to a local folder through
  `POST …/uploads/{upload_id}/files/{n}/local`. File types: `.xlsx`, `.xls`, `.csv`.
  Limits: the ETL's upload size (`PLATFORM_MAX_UPLOAD_MB`) per file, 2,000,000 values per sector. Nothing is ever deleted from S3 (ETL
  rule, kept).
- **Files in a sector:** a file with the same name as an existing one replaces it; any
  other file is added. `DELETE /sectors/{id}/files/{file_id}` removes a file's data and
  queues a build.
- **A build** (job `sector_build`) reworks the whole sector from all its files, in this
  order:
  1. read the files (§5.4);
  2. find unusual years (§5.5);
  3. find exact arrows (§5.7);
  4. ask the assistant for each new figure's step and direction (§5.8);
  5. find pattern arrows (stage 3);
  6. run the estimates contest (§5.6);
  7. prepare insights.

  Each build writes its rows under its own build id. Only when it finishes does the
  sector's `current_job_id` switch to it, and older builds are then deleted. The
  dashboard keeps showing the previous build until the new one is ready. A first upload
  shows "being prepared", with the progress step.
- **Status:** `GET /sectors/{id}` gives the status (`empty | building | ready | failed`),
  the progress step, and a **"How we read your data"** summary:
  - which tables were used or skipped and why;
  - figures, places matched and not matched, years;
  - unusual years;
  - arrows found;
  - each figure's estimate method and typical miss;
  - notes.

  This is how the system stays open without a review step: nothing waits for anyone, but
  everything it decided is visible.
- **Build failures:** a file that can't be read is skipped with a reason, and the others
  still build. A failing step (for example the forecast environment missing) leaves its
  part empty with a reason. A build fails only when no table at all could be read.
- **Repairing itself.** A build that couldn't reach the assistant is marked "missing
  assistant answers". Its effect: no steps or directions, no "contains" or pattern arrows,
  rankings highest first. Once an hour, a check queues a rebuild for every
  sector whose current build is marked like this, at most once per sector every 6 hours,
  until the answers arrive. Meanwhile the status says: "Some figures couldn't be classified
  yet; trying again automatically." My call: nobody is there to press rebuild, and the
  Bedrock key has expired overnight before.

### 5.4 Reading files by itself

All rules first. The assistant is asked only where the rules leave a choice open, it sees
headers and a few sample cells, and its answer is checked by rules before use.

- **Tables:** `read_file` gives one table per sheet. Then:
  - **Header row:** if the first row isn't the header (title and note rows above it, as in
    "State x Cause"), find the first row whose cells are mostly text followed by rows that
    are mostly filled.
  - **Layout:**
    - *long* (one row per place × period × category, with value columns, like "Data");
    - *wide by period* (periods as column headings, like "Trend by Year");
    - *matrix* (places × categories for one period, like "State x Cause").
  - **Views of the same numbers:** a table whose values all appear in another table of the
    same sector (same place, period, category and value) is skipped as "a view of
    <table>". On the sample, only "Data" is used. When views compete, keep the long one,
    because it carries the most (here, the bounds).
- **Column roles** in a used table:
  - **period:** values read by `web_warehouse/years.read_year`. Years are kept as written;
    a figure's periods must be of one kind.
  - **place:** text whose values match the place list (§ below), or headed
    Location/State/District/Country/Place….
  - **place code:** an integer column that maps one-to-one onto the place names
    ("Location ID"). Ignored as a figure.
  - **category:** low-variety text columns (≤ 200 values), for example Cause, Sex, Age group.
  - **value:** numeric columns.
  - **low/high bound:** a numeric column headed upper/lower/UB/LB/high/low/min/max/CI that
    brackets one value column in ≥ 99% of rows. It is attached to that value, not a figure.
  - **derived:** a column equal to a difference or ratio of other columns ("Change 2010–23
    (pp)"). Not a figure.
- **Figures:** one figure = one value column × one combination of category values, for
  example "Maternal hemorrhage · Deaths (% of all deaths)". The name is built by rule,
  category first. At most 2,000 figures per sector; past that, the build says which were
  left out.
- **A figure belongs to the sector, not to a file.** The same figure in several files or
  sheets is one series. This covers one sheet per year, one file per state, and next
  year's release under a new name. My call; this is what makes trends, rankings and maps
  work across files.
  - **Identity:** value column heading + category values + unit, compared after
    normalising case, spaces and punctuation. A generic heading (value, number, count,
    total, data, amount, figure) is first qualified with its table's title or sheet name,
    so two unrelated "Value" columns never become one figure.
  - **Stable `key`:** a hash of that identity, not of the file. The portal's chosen filters
    survive rebuilds and new files.
  - **Period or place missing from the table:** taken from the sheet name, the title rows
    or the file name, in that order. For a period, use `years.read_year` on that text; for
    a place, one name the place list knows. A table with no period anywhere is a snapshot:
    it is shown, but gets no trend, estimates or pattern arrows. A table with no place
    anywhere gets one place named after the file (level `other`).
  - **Two files giving the same figure, place and period:** the most recently uploaded
    file wins, and the other file's values for other periods are kept. This is the ETL
    uploads' rule ("replace only the years the new file holds"). Each value keeps its
    source file. "How we read your data" says, for example, "All 5,376 values of
    ihme_2023.xlsx are replaced by ihme_2024.xlsx".
- **Units:**
  - **fraction shown as %:** the header says %/percent/share and every value is in 0–1.
    Stored as given, shown ×100 with "%".
  - **%:** the header says % and values go above 1. Must stay in 0–100.
  - **count, money, rate per N, index:** from header words. If the rules can't tell, the
    assistant picks one from that list, checked against the values (a % outside its range
    is refused).
  - **number:** anything else.
- **Places:** each name is matched with the crosswalk. States use `lookup_state`. Districts
  use `lookup_district`, scoped to the state when the table has a state column, else only
  a district name that is unique in India. "India", "All India" and "Total India" are the
  national level. Places that match nothing keep their name, level `other`, and no map. On
  the sample that leaves "Jammu & Kashmir and Ladakh" and "Other Union Territories" as
  `other`.
- **Places are never added up** into a bigger place. An India value exists only if the file
  has one. My call: the system can't know whether a file's places cover the whole country,
  and shares and rates can't be added anyway. (Changed on 23 Dec: India is worked out from the states, §5.17.)

### 5.5 Unusual years

A year is **unusual** when most series dip (or jump) together and come back. 2020–21 in the
sample is the example.

- **Starting rule** (the builder may tune it; the acceptance test below decides):
  1. Fit a robust straight line (log scale for positive values) through each series'
     other years.
  2. A year is unusual when, in ≥ 60% of all series, it sits ≥ 3 typical deviations off
     that line in the same direction, and the series is back within 1.5 typical deviations
     of the line in a later year.
  3. Mark the worst such year, refit without it, and repeat. At most 3 years.
- The last data year can't be judged (no later year yet). It is never marked.
- **Effect:**
  - unusual years are left out of the estimates' learning and scoring and of pattern-arrow
    fitting;
  - they are kept on the dashboard, shaded on trend charts, with the note: "2020–2021
    looked unusual in most figures (a dip and a bounce back) and are not used for
    estimates".
- **Acceptance:** on the sample, exactly 2020 and 2021 are marked.
- **As built (stage 1, 22 Dec):** the starting rule marked neither 2020 nor 2021 on the sample (a
  line through all other years bends around these series' slow curve, and each series wobbles
  3–6% a year). Tuned rule: a Theil–Sen line through the other years within ±4 years (≥ 4 of
  them); ≥ 1.5 typical deviations in the same direction in ≥ 60% of series; and the shape of a
  dip: it falls off the pace of the years before it and the first normal year after it climbs
  back (each by ≥ 1.5 × the series' own year-to-year wobble) and is near the line again. A run
  of unusual years (2020–2021) is judged as one dip at its deepest year. The first and last data
  years are never judged. On the sample 2021 holds in 87% of series, then 2020 in 65%; no other
  year passes 34%. A lasting step down, and the years before a step, are not marked.

### 5.6 Estimates: the contest

**Series:** one figure at one place, yearly periods (calendar years or financial years,
one kind per figure), unusual years removed.

**Which figures get estimates**
- A figure gets estimates when at least one place has ≥ 7 known years and its latest data
  year is no more than 3 years before the current year. My call: IHME data normally lags
  about 3 years, and the ETL's stricter "no past years" rule would refuse it.
- Otherwise there are no estimates, with a reason ("too few years", "latest data is for
  2019, too old to estimate from").

**How far ahead**
- Estimates run from the year after the latest data year up to two years past the current
  year, at most 5 steps. Sample in 2026: 2024–2028.
- A series with fewer years gets fewer steps: steps ≤ known years − 5.

**The contest, per figure across all its places, from several start years**
1. **Start years.** The contest runs from up to 5 start years (last learning year): the
   latest data year − H, then each year before it. A start year needs ≥ 5 known years up
   to it, so short histories get fewer. A sector with more than 20,000 series uses at most
   3 start years, to keep chronos runs down.
   Sample: H = 5, start years 2018, 2017, 2016, 2015, 2014.
2. From each start year, the H calendar years after it are hidden. Only hidden years that
   are known and not unusual are scored; a score's step = year − start year. Pooling the
   start years spreads every step over several calendar years (sample: 3–5 per step), so
   one shared bad year can't set a range.
   *Changed 22 Dec after the developer's review (steps 3–4): the line used only the last 5 years,
   didn't start from the latest value, and old years outvoted recent ones. "Same as last year"
   was removed the same day: it uses one value and knows no trend, and the guesses got better
   without it (7.8% average miss against 8.4% on the sample).*
3. Three methods each guess the hidden years from the years up to the start year:
   - **line:** the trend of every known year on the log scale, each year counting 30% less
     than the year after it, carried on from the last known value (raw scale if any value is ≤ 0);
   - **fading:** the same trend, keeping 80% of its pace each further year;
   - **chronos-3-mini:** the median, through the existing `app/modules/forecast/worker.py`
     in the separate forecast environment, with unusual years as gaps. The app process
     never imports torch or chronos.
4. The **winner** is the method with the lowest median absolute % miss over all the
   figure's scored points, from all start years, each target year counting 30% less than the
   year after it. A tie (within 0.5 points) goes to the
   simpler method, in the order listed. Absolute misses (in the figure's unit) are used
   instead when any value is ≤ 0.
5. A figure needs ≥ 10 scored points per step. With fewer, figures from the same value
   column of the same table are pooled to pick one winner and one set of ranges for the
   group. With still fewer, there are no estimates ("too little history to test the
   estimates").
6. The winner then estimates the next H years from all known years of each series.
7. **Less certain:** the method is chosen per figure, so a place's estimate can leave that
   place's own path. A place is marked when any step is more than 15% (of its latest value)
   outside the band between "stays at the latest value" and "its last 5 known years' trend
   goes on". Said in the insight and the notes.

**Ranges**
- For each step, take q = the 80th percentile of the winner's absolute relative misses at
  that step, pooled over all start years and places. The range is even on both sides:
  low = estimate × (1 − q), high = estimate × (1 + q), so the estimate is always inside.
  With absolute misses, low = estimate − q and high = estimate + q. Shown as "likely
  between X and Y (about 8 in 10)".
- Ranges never narrow with a later step (each step's q is at least the step before's).
- Clamp: % between 0 and 100 (fractions between 0 and 1), counts ≥ 0.

**Totals made of parts** (exact "sum" arrows, §5.7) are not estimated on their own. Their
estimate is the sum of their parts' estimates, and their range is the sum of the parts'
lows and highs (wider than needed, on purpose). This keeps the dashboard, the estimates and
the what-if in agreement. My call. "Contains" totals (with a remainder not in the file) get
their own estimate.

**Stored:** each figure's winner, the three methods' typical misses and the scored points
(shown in "How we read your data"), plus every estimate with low and high.

**Sentences** are fixed templates, as in `forecast/estimate.py`: next value, up or down
from the last value, the range. Never "about the same", and no model text.

**Acceptance on the sample:**
- the winner and its typical miss are recorded for all 12 figures;
- leave one start year out: ranges built from the other start years hold the left-out
  start year's real values between 70% and 95% of the time. The test in §3 got 76% with the
  straight line and 77% with same-as-last-year.

### 5.7 Exact arrows

All found and checked in the data. No assistant answer alone ever makes an exact arrow.

- **sum (a total equals the sum of its parts)**, within one value column across a
  category's values, or across files joined by place and period:
  - For a category with ≤ 20 values: take one row (place × period), search the subsets of
    the other values that add up to each value (meet in the middle; trivial at this size),
    then check each candidate on all rows.
  - Kept when it holds in ≥ 99% of at least 10 rows, within max(0.5% of the total, the
    data's rounding).
  - For more than 20 values, only "one value is the sum of all the others" (a Total row)
    is tested.
  - Sample: the 10 causes → "Maternal disorders".
- **contains (a part of a bigger total whose remainder isn't in the file)**: needs both
  - the assistant, given the category names only, says the bigger one includes the
    smaller; and
  - the data has part ≤ total in every row.

  Sample: "Maternal disorders" → "Maternal and neonatal disorders".
- **ratio (a rate from two counts):** r = a ÷ b × k with k ∈ {1, 100, 1,000, 100,000},
  holding in ≥ 99% of rows (same tolerance as sums). Candidates are limited to figures
  whose names share words with r.
- Arrows point from part to total and from counts to rate. Exact arrows may join figures on
  any step. Every exact arrow keeps its check result (rows tested, rows holding).
- A total that is a sum of parts gets no pattern arrows of its own (§5.8). It only moves
  through its parts, so nothing is counted twice.

### 5.8 Pattern arrows (stage 3)

**Steps of the results chain.** The assistant reads each figure's name, unit and the
sector's topic (never values) and places it on one step:

```
background → resources → services → coverage → outcomes → impact
(population,  (budget,     (visits,    (% hospital  (anaemia,    (deaths,
 rainfall)     staff)       tests)      births)      learning)    income)
```

It may answer "not sure". Answers are cached by name + unit + topic, so rebuilds don't ask
again. In the same call it gives the **direction**: higher is better, lower is better, or
neither. With the assistant unavailable, steps are "not sure" and direction is "neither".
The build doesn't fail.

**Which pairs may get an arrow:** x on an earlier step than y. Neither is "not sure". Same
kind of period. y isn't a sum total. Together they have ≥ 8 places with ≥ 6 shared
non-unusual years. Figures on the same step never get a pattern arrow. On the sample, every
figure is on "impact", so there are no pattern arrows, which is correct.

**Tests (all must pass):**
1. Fit y on x with each place's own level and each year's all-place level taken out, on the
   log scale for positive values (strength = "x 10% higher ↔ y b×10% higher"), else the
   raw scale.
2. Adding x must cut the miss on held-out years by ≥ 5% compared with leaving it out.
3. Same sign, and at least half the size, in both halves of the period.
4. Over 200 resamples of places, the 10–90% range of the strength excludes zero.
5. The assistant, given only the two names and the topic, says there is a known way x can
   affect y (yes/no).
6. Per y, the passing x's are refitted together (at most 3, strongest first) and must still
   pass 2–4. This gives each arrow's direct strength, so x1 → x2 → y chains aren't counted
   twice.

**What is stored and shown:** strength with its range, the scale, and the test results.
The arrow is shown apart from exact ones, always with the fixed wording: "Where X was 10%
higher than usual, Y was usually about 3% lower (between 1% and 5%). This is a pattern in
past data, not proof that X causes it."

**Same-year only** in the first version: no "x this year moves y next year". My call; it
means fewer tests and fewer chance passes.

**One strength per arrow for all places** of the sector.

### 5.9 The what-if (stage 2 exact, stage 3 adds patterns)

`POST /sectors/{id}/what-if` with `{place, changes: [{figure, percent | value, from_year}]}`.
Up to 5 changes. `from_year` is either the latest data year ("today") or an estimate year;
the change applies from that year onward.

**Rules, in arrow order (each figure after everything that points into it):**
- A figure the person changed keeps their value. Arrows into it are ignored, because their
  value wins.
- **sum / contains:** total′ = total + Σ(part′ − part) over the changed parts.
- **ratio:** r′ = a′ ÷ b′ × k.
- **pattern:** y′ = y × (x′ ÷ x)^b on the log scale, y′ = y + b × (x′ − x) on the raw scale.
  Several arrows into y combine on the same scale.
- **Changing a sum total directly** spreads the change over its parts in proportion (said
  so in the answer), so the parts and anything they feed stay consistent. Changing a
  "contains" total moves only that total and what it feeds.

**Ranges:**
- For exact arrows, the same arithmetic is applied to the baseline low and high.
- For pattern arrows, the effect is also computed at both ends of the strength's range, and
  the range widens by that spread.

**The answer:**
- every affected figure for each year: before, after, and range;
- **the ripple** as ordered steps for the chosen year, each with its kind. For example:
  "Maternal hemorrhage −30% (your change) → Maternal disorders −9.6% (exact: one of its
  parts) → Maternal and neonatal disorders −0.9% (exact: part of it)";
- a line chart of before and after for the figures the person changed, plus the most moved
  figure.

**Speed:** no model runs; target under 1 second.

**Example (sample, Bihar, latest year 2023):** maternal disorders are 0.390% of all deaths
and haemorrhage is 31.9% of them. A 30% cut in haemorrhage gives 0.353%. The same cut in
sepsis (6.6%) gives 0.382%.

### 5.10 Which factor, and what it would take (stage 2 exact, stage 3 adds patterns)

`POST /sectors/{id}/levers` `{place, figure, goal?: {value, year}}`.

- **Levers** of a figure: every figure that leads into it through arrows (parts
  recursively, and pattern arrows in stage 3). Excluded:
  - figures on the "background" step (they can still be changed in the what-if, but aren't
    things to work on);
  - totals whose own parts are also levers, so only the deepest parts are ranked.
- **A realistic push** for a lever is the pace the best quarter of places actually
  achieved:
  1. take each place's average yearly % change in that lever over its last 5 known years
     (unusual years skipped);
  2. take the 75th percentile in the good direction (from the lever's direction, or from
     what helps the figure along the arrows when the direction is unknown).
- **The push replaces the lever's own path; it is not added on top.** The pushed path is
  the latest value × (1 + push) per year. Its gain is measured against the lever's
  baseline estimate, which already carries its own trend. Adding the push on top would
  count the general decline twice (§3). If the place's own expected path already beats the
  push, the lever gets no gain and is listed as "already improving faster than most
  places".
- **Ranking:** each lever alone follows its pushed path from the first estimate year.
  Levers are ranked by how much that moves the figure at the last estimate year. Stated as:
  "Other direct maternal disorders: almost flat in Bihar (−1.0% a year) while the best
  quarter of states cut them 7.7% a year. At that pace, Bihar's maternal deaths in 2028
  would be 0.018 points lower than estimated." The ranking weighs both a part's size and
  how far the place lags. On the sample, Bihar's order is "other direct", "indirect",
  then haemorrhage (§3).
- **Goal** (optional):
  - For each lever alone: the yearly pace needed (on the same replacing path) to reach the
    goal by its year, solved by search. It is labelled against the places' record of
    yearly change for that lever: "within what the best quarter managed", "only the
    fastest place managed this", "faster than any place has managed", or "not enough even
    if it fell to zero".
  - Then all levers together at their realistic push: reaches the goal or not.
  - Sample: Bihar to India's 2023 level (0.251%) needs a 36% fall. Halving haemorrhage
    alone gives 16%; halving the four biggest causes gives 37%.
- **Ready-made goals** in the answer for the portal's buttons: India's value (when the
  file has it), the best place's value, and 10% better than now.

### 5.11 Dashboard and insights (stage 1)

**Calls:**
- `GET /sectors/{id}/filters`: figures grouped by value column and category, places by
  level, years.
- `POST /sectors/{id}/view` `{figure, place, year}`: what shows for the choice.
- `GET /sectors/{id}/web` (stage 2): the arrows as a **table panel**, one row per arrow:
  from, to, kind, and the fixed wording, grouped by step. The generic chart box has no
  arrow diagram, and Laravel builds no new charts (user's decision, 2026-12-02). The
  what-if's ripple is the ordered text of §5.9. A drawn diagram is a later addition.
- `GET /sectors/{id}/export.csv`: values and estimates (UTF-8 with BOM, as in the ETL).

**Panels**, in the ETL Dashboard's format (`renderer` = apexcharts | leaflet | table, with
`option` / `map` / `rows`), built with `app/modules/dashboard/charts/*`, so the portal's
existing generic chart box draws them and Laravel builds no new charts:
- **Cards:** latest value (with the file's own low–high if any), change from the previous
  year and from the first year, rank among places of the same level, and the last estimate
  year's estimate with its range.
- **Trend:** all years, with the file's low–high band, unusual years shaded, and estimates
  dashed with their range band.
- **Ranking:** places of the same level for the chosen year. Best first when the direction
  is known, else highest first.
- **Map:** when ≥ 60% of the places match Indian states or districts. Shapes from
  `app/constants/district_shapes_2011.json`; unmatched places are listed under the map.
- **Parts:** when the figure is a sum total, its parts at the place (share of each), and
  the places × parts heatmap for the chosen year with shading within each part column
  (the client's "State x Cause" sheet).

**Insights** are fixed sentences filled by code, at most 5, ranked by size, at most 2 per
figure:
- latest value and change;
- rank and gap to the best place ("4× Kerala's");
- the biggest part ("Haemorrhage is 32% of maternal deaths in Bihar");
- a part going against its siblings ("'Other direct' maternal deaths rose 17% since 2019
  while most causes fell");
- fastest movers;
- where the estimates point;
- the unusual-years note.

No model writes any of them.

### 5.12 Storage (the ETL database, prefix `sec_`)

Ids that leave the database are UUID `external_id`s, as in the ETL's Website tables. The
sector id is Laravel's.

| Table | Holds |
|---|---|
| `sec_sectors` | Laravel's id, name, topic, partner, `current_job_id` (the build shown), `last_job_id` (the latest build), `model` JSON (the current build's tables read or skipped, figures, places, arrows, unusual years and the "How we read your data" summary), `assistant_answers` JSON (cache: fingerprint → answer, kept across builds), timestamps |
| `sec_files` | name, size, storage (S3 bucket + key or local path, as the ETL's uploads), status, what was read or skipped, who uploaded, replaced_at |
| `sec_values` | per build (its job id), every number: figure key, place name, period as written, period start year, value, low, high, `kind` (`actual` or `estimate`), and for actuals the unusual flag and source file, for estimates the method |

**Three tables (user, 2026-12-21: few tables; 22 Dec: inside the ETL).** A build is an ordinary
job (`jobs`, type `sector_build`): status, progress, timings and error live there. Figures, places
and arrows stay small (at most 2,000 figures per sector) and are read whole, so they live in the
sector's `model` JSON. Only the numbers get a table. Index: `(job_id, figure_key, place)`.

### 5.13 The assistant (gpt-oss, through `app/llm`)

It is used only for these, all from names (plus headers and a few sample cells when reading
files), each answer checked by code:
- column roles the rules can't decide;
- the unit kind when the header doesn't say;
- step and direction per figure;
- "is this category part of that one" (contains arrows);
- "is there a known way x can affect y" (pattern arrows).

It never produces a number, never writes a sentence anyone reads, and the build never
depends on it being up. Missing answers are retried automatically (§5.3).

### 5.14 A sector is a list of independent data (developer, 23 Dec; replaces "one dashboard per sector")

**Why:** a dashboard follows the data uploaded, not the sector. There can be several sectors, and people upload to each
whenever they like, on any subject.

- One upload = one **data** (`sec_data`): a heading in the sector's list, with its own files, build, dashboard,
  estimates, links and what-if. No limit on how many. More files can be added to a data later.
- Nothing crosses from one data to another: figures, unusual years, links and builds. Deleting one removes its
  numbers; its files stay in storage.
- Wherever this document says "the sector's files", "the sector's figures" or "rebuild the sector", read "the data's".
- **Approaches:** every file its own heading (simplest, but relations between two files could never be found); one
  upload = one heading, several files allowed (**chosen**); people grouping files by hand (one more step to do).
- Migration `e8b3f6a1d942` turns what a sector had into its first data.
- Within one data, files that share no figure are judged apart for unusual years (§5.5).

### 5.15 Any shape of sheet (developer, 23 Dec: "proceed with fix", after 18 test files)

**Why:** nobody can list every layout people will upload, and a misread sheet showed a wrong dashboard without a word.

- `shape.py` turns any sheet into one row per place and year, by what the cells hold and not where they are: stacked and
  merged headings, places across the top, years or months across, a year inside a heading ("Beds 2019"), title and
  column-number rows. A plain sheet is left as it is.
- **Months, quarters and dates become years** (the dashboard is yearly): added up, the last one, or averaged. Rates are
  averaged; for counts the assistant says which from the name, else they are averaged; counts that only run up through
  every year take the last. The figure's name says which. Only years with all their months count; months from April to
  March make financial years when that leaves more whole years.
- **The assistant** is asked only about a sheet the rules aren't sure of (nothing readable, or words that could be
  places). It sees the first 12 rows, numbers included (developer's decision, 23 Dec), and says where things are. It never
  gives a number, and its reading is used only when it has no conflicts and says more than the rules'.
- **What can't be read says so**: one row per person, columns that share a heading, no places, no years, left-out sheets
  → `summary.warnings`, shown above the dashboard.
- **Approaches:** a rule per layout (never ends); the assistant reads every sheet (slow, and it would be trusted with the
  numbers); rules on the cells, then the assistant, then checks (**chosen**).
- Not done: several tables in one sheet, counting survey answers, a monthly trend.

### 5.16 Formulas between figures (developer, 23 Dec)

Beside sums and ratios: a total whose parts are **columns** of a table (`arrows._columns`), a **product** of two or three
figures (also divided by 100, 1,000, a lakh, a crore) and a **weighted mix** (an index), in `formulas.py`. A formula must
hold on ≥ 99% of at least 30 rows within the files' rounding; weights are learned on half of the places and checked on the
other half, and must all be above zero (that is what says which figure is the result). They move the what-if exactly.

### 5.17 India from the states (developer, 23 Dec: "place should have all india also")

A figure with ≥ 25 states and no India gets one: counts and amounts spent are the states' total (only when every state is
there; never a cost, price or wage), anything else their plain average, over the same states every year. Always labelled "India (average of 29
states)" with a note that it is not the official figure. A file's own India always wins, and a total never mixes the two.
My call: a plain average, because weighting needs a different base for every figure and the files don't give it.

## 6. Constraints

- CPU only, the same EC2 server. chronos-3-mini already runs there in `venv-forecast`
  (`PLATFORM_FORECAST_PYTHON`); sector builds use it through the forecast runner with the same
  time budget (`PLATFORM_FORECAST_TIMEOUT_SECONDS`). Past the budget chronos leaves the contest
  and the build ends `partial`.
- **Sharing the CPU.** Sector builds and survey forecasts share the one forecast worker: one
  chronos run at a time. The other ETL jobs keep their own workers.
- Migrations are applied by hand, never by the builder.
- Login is Laravel's signed note. The backend never decides who may open a sector.
- Laravel only draws: every number, sentence and chart choice comes from the backend.
- The ETL's own rules carry over: nothing deleted from S3, CSV with BOM, the assistant
  never produces numbers.

## 7. Stages

Each stage is usable on its own:

1. **Sectors, upload, reading, dashboard, insights, estimates, and "sum" arrows.** Covers
   §5.1–5.6, the "sum" part of §5.7 and §5.11. Sum arrows come in stage 1 because the Parts
   panel, two insights and the "a total's estimate is the sum of its parts" rule need them.
   Also a frontend guide for the Laravel team (`docs/sectors-frontend-guide.md`) and the
   auth contract addition.
2. **The rest of the exact arrows ("contains", "ratio"), the what-if and levers.** Covers
   the rest of §5.7, §5.9 and §5.10 with exact arrows, plus the `web` call.
3. **Pattern arrows.** Covers §5.8; the what-if and levers start using them.

## 8. Checks and tests

- **The sample file** end to end:
  - only "Data" is used; the other two sheets are skipped as views;
  - 12 figures, 32 places, 14 years, with low/high attached and shown ×100 as %;
  - 2020 and 2021 are marked unusual;
  - the 10 causes → "Maternal disorders" are a sum;
  - "Maternal disorders" → "Maternal and neonatal disorders" is a contains arrow (with a
    fake assistant answer);
  - no pattern arrows;
  - the contest results are recorded, and the ranges pass the leave-one-start-year-out
    check;
  - the Bihar what-if gives the numbers in §5.9;
  - Bihar's levers for maternal deaths come in the order "other direct", "indirect",
    haemorrhage (§3), with straight-line baselines.
- **A made-up sector for pattern arrows:** coverage drives an outcome with a known
  strength, and two sibling outcomes share a hidden driver. The arrow is found with a
  strength close to the truth; no arrow appears between the siblings or backwards.
- The import boundary (§5.1), the rule for every route, and the fact that the build never
  needs a person.
- Tests never call the real assistant (fake client) or load PyTorch (fake estimate
  backend). Only one marked test runs the worker in the forecast environment, as in the
  ETL.

## 9. Left to the builder

**Calls made while building stage 1 (22 Dec):**
- Views of the same numbers are judged on (place, period, value) only; the best table (long,
  then with bounds, then most values, then newest) is kept.
- A matrix is a place column with ≥ 3 value columns, no period, and no measure words (%, per N,
  money, number/count/population/total/index/ratio/average/rate) in their headings; otherwise
  each numeric column is its own measure. A derived column is looked for only when its heading
  says change/difference/gap… or it sits beside year headings ("Female" = Total − Male stays).
- Place names are stored canonically (crosswalk name, "India"); districts sharing a name get
  "Name (State)". With a state and a district column, the column of state names is the parent.
- Sums: within one value column across one category's values; among decompositions that hold,
  the smallest miss wins, then the fewest parts.
- Estimates: chronos runs as one worker process per build (one chunk per start year plus the
  final one); if it doesn't finish every chunk in the budget it leaves the contest and the
  build is `partial`. Totals still run the contest (recorded) but their values are the sum of
  their parts'. Places whose last year is up to 2 years before the figure's latest still get
  estimates. Estimates never go below 0 when no actual value does.
- Builds: a sector whose files were all deleted becomes empty again (not "failed"); on startup a
  build cut off by a restart is marked `interrupted` and the sector is rebuilt.
- Until directions exist (stage 2), rankings read "highest first". Map outlines are the ETL's
  (`GET /dashboards/maps/{name}.geojson`, same names).
- Stage 1 reads files by rules only; the assistant's help with column roles and units joins in
  stage 2 with the other assistant answers.

**Calls made after the stage 1 review (22 Dec):** a table is skipped with its reason, never read
half-right, when it has two header rows or the same figure, place and year twice with different
numbers (an exact repeated row is read once). Blank merged cells take the value above. A
place-worded column of Urban / Rural / Total is a category; a state's own "Total" row among its
districts is that state; a numeric age/group/class column repeated for every place and year is a
category; "69.2%" written in cells is a %. A generic value column on a default sheet name
(Sheet1, Data) is named by its file. A table is a view only when each of its columns sits inside
one single column of the other table. A total with newer actuals than its parts keeps its own
estimates; summed ranges are clamped. A failed build clears the dashboard when a file behind it
was deleted or replaced. Unexpected errors are logged; users see a fixed sentence. Flat estimates
read "unchanged"/"stay level"; movers among shares are in points, and counts need a base at
least the peers' lower quarter. CSV text cells that Excel would run as formulas get a leading
apostrophe.


**Calls made while building stage 2 (22 Dec):**
- The assistant is asked for steps, directions, "contains" and the unit of a heading that doesn't say.
  Its unit changes what is shown, never a figure's key. It is not asked about column roles: the rules
  decide every column or skip the table with a reason.
- A figure is worked out in one way only: sum, else ratio, else contains; arrows never form a circle.
- "Contains" is refused for groups of people or areas (Rural, Women, ages) unless the unit is a count or
  money (a rural rate is not a piece of the total rate), and for parts that overlap.
- A ratio's denominator may share no word with the rate when it sits in the same table; only a figure
  named like a rate can be a ratio.
- In the what-if a ratio moves by the same share as its counts, r × (a′ ÷ a) ÷ (b′ ÷ b): the same as
  a′ ÷ b′ × k on exact data, and an estimated rate doesn't jump when nothing changed.
- A place's pace is a straight line on the log scale through its last 5 known normal years (this
  gives §3's table). On the sample the contest gives "indirect maternal deaths" a flat baseline ("same as
  last year" won), so the live order for Bihar is other direct, haemorrhage, indirect; with
  straight-line baselines it is §3's order.
- A rate's base (population, births) is not offered as a lever unless the assistant put it on a step
  that can be worked on. With no known direction and no goal, levers are not ranked, with the reason.
- After the review: a bigger total takes its parts from one category only, and no figure may reach another
  by two routes (its change would be added twice). A ratio's typical miss must be under a tenth of how
  much the rate varies, so rounding alone never makes a link. Results that can't all be true (parts no
  longer adding up, a rate past 100%) are said in the notes. A lever whose estimate already beats the best
  quarter's pace, though the place itself doesn't, is `estimate_ahead`, not "already improving". A goal never
  asks for a lever to get worse. India's and the best place's value are offered as goals for shares, rates
  and scores only. A name the assistant can't answer is split off, noted, and doesn't trigger repairs.
- Repairs run where an assistant key is set; dashboards built in stage 1 count as missing answers and
  upgrade by themselves.

**Calls made while building stage 3 (22 Dec):**
- Two tests are stricter than §5.8. On made-up series with no link but their own drifts, its rules passed
  up to 17% of pairs at 8 places: the sign must now hold in 1–99% of the redraws, and in 10–90% with
  each place's own straight line taken out. False links fell to 0–4%; real weak links are missed a
  little more often (a link of 0.3 is found about 30% of the time at 30 places, 15% at 8).
- The shown range is the 5–95% of the redraws, not 10–90%: with few places the narrower one held the true
  strength only about 7 times in 10; this one does about 8 in 10.
- "Not into a sum total" covers every figure an exact arrow works out (ratio, contains too).
- Districts and states are fitted apart, districts first; India's own row is never used.
- When two linked figures move almost as one (staff and the births they bring), the data can't tell which
  one drives a third: the more telling one is kept, not both.
- Patterns that would close a circle together with exact arrows are dropped, the weakest first.
- After the review: a link that runs against what its two figures mean (more nurses, more deaths) is
  dropped when both directions are known. Counts and money are only ever fitted on the log scale; a place
  with a zero in such a figure is left out of that fit. The sentence describes a move the files have
  shown ("3% higher" when nothing ever moved 10%). A value already past 100% isn't pulled back to it. The
  notes cite only the patterns that moved something. A fault in this step doesn't trigger repairs.
- Levers rank both a figure and what a pattern says it may bring (staff and hospital births); only exact
  parts replace their totals.
- A change bigger than any place has seen is said in the what-if's notes; a pattern on the log scale says
  nothing about zero. Dashboards built before stage 3 are rebuilt by the hourly repair.

- JSON shapes of every call, as long as the frontend guide records them.
- The details of header-row and layout detection, within the rules of §5.4.
- Tuning the unusual-year and arrow thresholds, as long as the acceptance checks hold.
- Whether sector builds call `worker.py` directly or through a generalised
  `forecast/runner.py`, as long as the app process never imports torch.
- Chart choices within the panels listed, indexes, batching and memory use for large
  sectors.
- The order of work inside each stage.
