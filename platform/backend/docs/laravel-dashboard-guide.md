# Building a data dashboard with filters and insights in Laravel (no Python, AI optional)

**For:** the Laravel team and the AI coding assistant they work with.
**Date:** 21 December 2026.
**Based on:** the working dashboard in the Nimbli ETL backend (FastAPI). Every rule, threshold and sentence template below is taken from that code, so a Laravel build that follows this guide behaves the same way.

---

## 0. How to use this document

- **People:** read sections 1 to 3 for the idea. Sections 4 to 15 are the build specification.
- **AI coding assistant:** treat this whole document as the specification. Rules marked **MUST** are hard requirements; never trade them for convenience. Every number threshold lives in one config file (Appendix C), so it can be tuned without code changes. When something here doesn't fit the project's data, ask rather than guess. A ready-made prompt is in section 18.
- **Examples** use Indian states and districts with health figures, because that is where this design was proven. Nothing in the design depends on that: "place" can be any hierarchy (country → region → city) and "figure" any number (air quality, school enrolment, sales).

---

## 1. The short answer

Yes: the whole dashboard (filters, cards, charts, maps and written insights) can be built in Laravel + MySQL with no Python and no AI.

- **Every number** comes from SQL aggregation plus small, plain PHP statistics (median, quartiles, a rank correlation). No data-science library is needed.
- **Every insight sentence** is a fixed template filled with computed numbers ("Meghalaya has the lowest Institutional delivery rate at 50.8%, 43.0 pts below India."). No model writes any text.
- **Which charts to show** is decided by a fixed rulebook (section 12), not by AI.
- **AI is optional** and small: it can suggest a readable label, a theme, and whether higher is better, for figure names nobody has described yet. Laravel can make that call itself from a queued job (section 14). Without it, those figures just show as neutral (no green/red).
- **The one thing that does need Python** is machine-learning forecasts ("Looking ahead" estimates). Leave them out, or show a clearly labelled simple trend (section 15).

---

## 2. Ground rules (MUST)

1. **Code computes every number.** No model ever produces, rounds or "estimates" a number shown to users. Every number in a sentence must come from a computed value.
2. **Same input, same output.** The same data, filters and configuration always give the same findings in the same order, for everyone. Break every tie with a fixed rule (for example, place name).
3. **No model call while someone waits.** If AI is used, it runs in a background job after data changes, never during a page view.
4. **Never add up rates.** A state's percentage is (sum of parts) ÷ (sum of bases), never the sum or the plain average of district percentages (section 5).
5. **Count each value once.** Never let a join repeat a value (for example, population repeated on every monthly row) and then sum it (section 5).
6. **Impossible values are kept but never ranked.** A percentage above 100 or a negative count stays in totals, and the card says so. It is left out of rankings, "best/worst", biggest movers and findings (section 10).
7. **No empty boxes.** A chart that has nothing meaningful to show is not sent. No "No data" panels.
8. **Look places up within their parent.** Names repeat (Aurangabad, Bilaspur and Balrampur each exist in two states). Always join on an id, and match names scoped to the parent.
9. **Filters only offer choices that have data**, so no combination leads to an empty screen.

---

## 3. Words used

| Word | Meaning |
|---|---|
| **Place** | A geographic unit: country, state, district (or any hierarchy you use). |
| **Scope** | What the user is looking at: All India, one state, or one district. |
| **Sub-places** | The places listed inside the scope: states when the scope is India, districts when it is a state. |
| **Period** | A time slice: a year (2019-20), a quarter, a month, or a year-to-date window. |
| **Figure** | One number the dashboard can show: "Institutional delivery rate", "Deliveries", "Population". |
| **Count** | A number of things (deliveries, people). Counts can be added across places. |
| **Rate** | A share or per-unit value (93.8%, 11.8 per 1,000). Rates are never added. |
| **Base** | The count a rate is a share of (total deliveries for the delivery rate). |
| **Direction** | `up` = higher is better, `down` = lower is better, `neutral` = neither. |
| **Finding** | One ranked sentence about the data, with a small chart that proves it. |
| **Panel** | One chart box. |
| **Flag** | A warning attached to values that must not be ranked or read at face value. |

---

## 4. Data model (MySQL 8)

Store data **long**: one value per row (figure, place, period). This removes most of the double-counting traps in section 5 by design.

```sql
-- Places: the master list ("crosswalk"). Everything joins on id, never on name.
CREATE TABLE places (
  id           BIGINT UNSIGNED PRIMARY KEY,
  level        ENUM('country','state','district') NOT NULL,
  code         VARCHAR(32)  NULL,          -- official code (e.g. Census code)
  name         VARCHAR(191) NOT NULL,
  parent_id    BIGINT UNSIGNED NULL,       -- district -> state, state -> country
  state_id     BIGINT UNSIGNED NULL,       -- shortcut for district rows
  map_key      VARCHAR(64)  NULL,          -- id used in the GeoJSON outline file
  UNIQUE KEY uq_place (parent_id, name),
  KEY ix_level (level, parent_id)
);

-- Other spellings seen in sources ("Orissa" -> Odisha), always scoped to the parent.
CREATE TABLE place_aliases (
  place_id   BIGINT UNSIGNED NOT NULL,
  parent_id  BIGINT UNSIGNED NULL,
  alias      VARCHAR(191) NOT NULL,
  UNIQUE KEY uq_alias (parent_id, alias)
);

CREATE TABLE periods (
  id          BIGINT UNSIGNED PRIMARY KEY AUTO_INCREMENT,
  `key`       VARCHAR(64)  NOT NULL UNIQUE,   -- "2019-20", "2019-20|Q1", "2019-20|ytd-Sep"
  label       VARCHAR(100) NOT NULL,          -- "2019-20 Full year (Apr–Mar)"
  kind        ENUM('year','quarter','month','ytd_window','snapshot','fixed_reference') NOT NULL,
  year_key    VARCHAR(16)  NULL,              -- "2019-20": groups windows of one year
  sort_order  INT NOT NULL,
  is_full_year BOOLEAN NOT NULL DEFAULT FALSE
);

CREATE TABLE figures (
  id              BIGINT UNSIGNED PRIMARY KEY AUTO_INCREMENT,
  `key`           VARCHAR(100) NOT NULL UNIQUE,   -- stable id, never changes
  label           VARCHAR(191) NOT NULL,
  unit            VARCHAR(40)  NOT NULL DEFAULT '', -- "%", "per 1,000 live births", "persons", ""
  kind            ENUM('count','rate') NOT NULL,
  aggregation     ENUM('sum','ratio','average_of_places','source_value') NOT NULL,
  numerator_id    BIGINT UNSIGNED NULL,            -- for aggregation = ratio
  denominator_id  BIGINT UNSIGNED NULL,
  scale           DOUBLE NOT NULL DEFAULT 1,       -- 100 for %, 1000 for per 1,000
  period_type     ENUM('flow','cumulative','running_total','fixed_reference') NOT NULL DEFAULT 'flow',
  direction       ENUM('up','down','neutral') NOT NULL DEFAULT 'neutral',
  direction_how   ENUM('person','dictionary','assistant','default') NOT NULL DEFAULT 'default',
  theme           VARCHAR(60)  NULL,
  theme_how       ENUM('person','dictionary','assistant','default') NOT NULL DEFAULT 'default',
  base_id         BIGINT UNSIGNED NULL,            -- the count this rate is a share of
  reported_only   BOOLEAN NOT NULL DEFAULT FALSE,  -- see trust flags
  reference_note  VARCHAR(191) NULL,               -- "Official SRS estimate 2019: about 30"
  steps           JSON NULL,                       -- ordered figure keys for a funnel
  source          VARCHAR(100) NULL,
  hidden          BOOLEAN NOT NULL DEFAULT FALSE
);

-- The facts. Stored at the lowest level the source gives (usually district).
CREATE TABLE facts (
  figure_id  BIGINT UNSIGNED NOT NULL,
  place_id   BIGINT UNSIGNED NOT NULL,
  period_id  BIGINT UNSIGNED NOT NULL,
  value      DOUBLE NULL,
  dataset_id BIGINT UNSIGNED NULL,          -- which load it came from (audit trail)
  PRIMARY KEY (figure_id, period_id, place_id),
  KEY ix_place (place_id)
);

-- Values computed once after each data load, read by every page view (section 13).
CREATE TABLE agg_values (
  figure_id   BIGINT UNSIGNED NOT NULL,
  place_id    BIGINT UNSIGNED NOT NULL,     -- a state or the country, or a district
  period_id   BIGINT UNSIGNED NOT NULL,
  value       DOUBLE NULL,
  numerator   DOUBLE NULL,
  denominator DOUBLE NULL,
  reporting   INT NOT NULL DEFAULT 0,       -- how many lower places contributed
  PRIMARY KEY (figure_id, period_id, place_id)
);

-- One dashboard configuration per dataset/survey, shared by everyone who opens it.
CREATE TABLE dashboard_configs (
  id          BIGINT UNSIGNED PRIMARY KEY AUTO_INCREMENT,
  survey_id   BIGINT UNSIGNED NOT NULL UNIQUE,
  version     INT NOT NULL DEFAULT 1,       -- optimistic locking: 409 on a stale save
  config      JSON NOT NULL,                -- cards, hidden figures, pinned/hidden panels, dismissed findings
  updated_by  VARCHAR(64) NULL,
  updated_at  TIMESTAMP NULL
);
```

If several surveys or projects share the database, add `survey_id` to `facts`, `agg_values` and `figures` (or to a mapping table) and filter by it everywhere.

**If your data is already "wide"** (one row per place per period with many figure columns), you can keep it, but then rule 5 in section 5 becomes your job: values that don't change by period (population) are repeated on every period row and must be counted once per place.

---

## 5. Getting the numbers right (MUST)

Each of these rules fixes a wrong number that really appeared on a dashboard.

### 5.1 Counts: sum within one period

```sql
SELECT d.state_id AS place_id, SUM(f.value) AS value, COUNT(f.value) AS reporting
FROM facts f
JOIN places d ON d.id = f.place_id AND d.level = 'district'
WHERE f.figure_id = :figure AND f.period_id = :period AND f.value IS NOT NULL
GROUP BY d.state_id;
```

The country total is the sum of the same district rows (not the sum of rounded state values).

### 5.2 Rates: total ÷ total, paired per place

A state's rate is **sum of numerators ÷ sum of denominators × scale**, counting **only the places that report both parts**. A district that reported no deliveries must not add its base to the denominator.

```sql
SELECT d.state_id AS place_id,
       SUM(n.value) / NULLIF(SUM(b.value), 0) * :scale AS value,
       SUM(n.value) AS numerator, SUM(b.value) AS denominator,
       COUNT(*) AS reporting
FROM facts n
JOIN facts b  ON b.place_id = n.place_id AND b.period_id = n.period_id
             AND b.figure_id = :denominator AND b.value IS NOT NULL
JOIN places d ON d.id = n.place_id AND d.level = 'district'
WHERE n.figure_id = :numerator AND n.period_id = :period AND n.value IS NOT NULL
GROUP BY d.state_id
HAVING SUM(b.value) > 0;
```

**Why:** averaging district percentages gave a national home-delivery share of 6.14%. The true figure (all home deliveries ÷ all deliveries) is 5.37%.

**Parts from different sources.** If the denominator comes from another source with its own period (for example, monthly visits ÷ census population), join the denominator on `place_id` with its own period (the fixed reference), not the numerator's period.

### 5.3 Published percentages without parts

Some sources publish only a percentage per district. Then:

- If you can find two counts that reproduce it, use them as a ratio (5.2). **Check first:** they count as reproducing it when at least 95% of districts (minimum 3) come within 0.06 points of the published value. Otherwise keep the published figure.
- If not, the higher-level value is the **average of the places**. Mark it as such ("average of districts") wherever it is shown, and never call it the state's rate.

### 5.4 Values that don't change by period: once per place

Population or census-type values (`period_type = fixed_reference`) belong to their own period. Never repeat them onto each month or quarter and sum them. **Why:** summing a repeated population column once gave India a population of about 4.4 billion (the real 2011 figure is 1,210,854,977).

They show **no change** ("Census 2011, fixed reference"), because there is no earlier value to compare.

### 5.5 Cumulative periods: never add them up

Some sources report year-to-date windows (Apr–Jun, Apr–Sep, Apr–Dec, Apr–Mar). Each window already includes the earlier ones.

- Use one window at a time. A full year is the Apr–Mar window, not the sum of the four windows.
- Windows feed only the "year to date" trend (section 12). Every other time-based chart and finding uses **distinct** periods (full years, or months and quarters that don't overlap).

### 5.6 Running totals and snapshots

Some sources publish a running total "as of" a date, with no period of its own (for example, "cards issued so far"). For these:

- use the latest snapshot per place;
- show no change, trend or movers (flag `no_period`);
- write on the card "Total as published on {date}".

### 5.7 Values a source gives for higher levels

If a source publishes its own state values (not district rows), store them at state level and use them as they are. Never sum districts to replace them. Rates are never summed across states to make an India value; for counts, an India "sum of states" is allowed and must be labelled that way.

### 5.8 Previous value (for change)

For the selected period, the "previous" value is, in order of preference:

1. the source's own previous-year value, if it publishes one beside the current value;
2. else the same period one year earlier (2018-19 Apr–Sep for 2019-20 Apr–Sep);
3. else none: no change is shown. Show "—", never 0.

### 5.9 Change and verdict

```
change  = value − previous                       when unit is "%"   (shown "+1.0 pts")
        = (value − previous) ÷ |previous| × 100  otherwise          (shown "+6.2%")
        = none                                   when previous is 0 or missing

verdict = "same"     when the change rounds to 0.0
        = "up"/"down" when direction is neutral (grey, no judgement)
        = "better"   when the change goes the figure's good way, else "worse"
```

Call the first kind of change `pp` (percentage points) and the second `pct`. A count's change is always a percentage, and a percentage's change is always in points.

---

## 6. What each figure means, without AI

Each figure needs a **direction**, a **theme**, a readable **label** and a **kind**. Decide them in this order, where the first that answers wins:

1. **A person's correction** (Configure screen). Never overwritten.
2. **The dictionary**: a hand-kept file of known figures (`config/figure_dictionary.php`) with label, direction, theme, kind, base, reported_only and steps. For a small, fixed set of figures this is all you need.
3. **Name rules** (below).
4. **AI suggestion**, optional (section 14).
5. **Default**: direction `neutral` (no green/red), theme = the source's name, label = the source's name.

### 6.1 Name rules (deterministic, PHP)

```php
// Lower is better when the name mentions one of these:
const DOWN_WORDS = '/death|mortality|(^|_|\b)(imr|mmr|nmr|u5mr|sbr)(_|\b|$)|still_?\s?birth|low_?\s?birth|'
    . 'anaemi|anemi|underweight|stunt|wast|dropout|shortfall|vacan|teen|high_?\s?risk/i';

// It is a rate when the name or unit mentions one of these:
const RATE_WORDS = '/(^|_|\b)(pct|percent|percentage|rate|ratio|share|coverage|per|avg|average|'
    . 'mean|index|proportion)(_|\b|$)|%|(^|_|\b)vs(_|\b|$)/i';
```

- Unit `%` or a "per …" unit ⇒ `rate`. A name matching `RATE_WORDS` ⇒ `rate`. Otherwise ⇒ `count`.
- A name matching `DOWN_WORDS` ⇒ direction `down`. Do not guess `up` from the name. Without a dictionary entry or a person's choice it stays `neutral`.
- Matching a dictionary entry: an entry matches when **every word** of one of its phrases appears in the figure name (ignore plural `s`). The most words matched wins; on a tie, the entry whose words start earliest in the name ("High risk expected deliveries" is about *high risk*). No match means unclassified; never guess.

### 6.2 Base and steps (dictionary only)

- **base**: which count a rate is a share of (institutional delivery rate → total deliveries). It enables "people affected" (section 11). **Never guess it.** Without a base, those features are skipped.
- **steps**: an ordered path of 3 to 6 counts (registered → 4+ check-ups → deliveries) that can make a funnel.
- **reported_only**: figures that facilities report where an official survey estimate exists (for example, infant mortality). The card gets a note.

---

## 7. Filters

| Filter | Options come from | Default |
|---|---|---|
| `period` | Periods where at least one figure has a value. Each option carries that count. | The latest full year (for the main source), else the latest period. |
| `state` | States with any value in the chosen period, e.g. "Bihar (38 districts)". | All India. If every row of the dataset is in one state, that state. |
| `district` | Districts of the chosen state with any value in the chosen period. | All. |
| `level` | `state` / `district`, only levels that exist. | `state` at All India, `district` inside a state. |
| `theme` | Themes of the visible figures. | All. |
| `indicator` | Figures for the Explore section, grouped by theme. | The headline figure (the first card). |

Rules:

- **Cascading with counts.** Options with 0 values are not offered. Changing `period` recomputes the state and district options.
- **Flat and URL-safe.** Keep the filters in the query string (`?period=2019-20&state=Bihar&indicator=inst_del_rate`) so a view can be shared and reloaded.
- **A combination with no values is an error** (HTTP 422 with a plain message), never an empty page.
- **Changing a filter recomputes everything:** findings, cards and panels. The set of panels may change (a state scope shows that state's district map).
- **At All India with level = district,** name districts "District, State", because names repeat.

---

## 8. What the page shows, top to bottom

```
┌ Filter bar: Period · State · District · Level · Theme       [Configure] [Export CSV] ┐
├ 1. WHAT STANDS OUT: up to 5 findings, each = one sentence + a small proof chart     ┤
├ Cards: up to 8 headline figures (value, change, verdict, mini trend line, flags)    ┤
├ 2. WHERE TO ACT: places behind on many indicators; people affected                 ┤
├ 3. EXPLORE: [indicator picker] map · ranking · movers · trend · distribution · …    ┤
│    (only panels whose rule passes; fixed order)                                     │
└ 4. DATA NOTES: flags, places not in the master list, sources, last update          ┘
```

Clicking a finding opens Explore with that finding's filters. Clicking a place in any chart adds that place to the filters.

### 8.1 Suggested JSON for one view

Build it on the server; the browser only draws it. This keeps every number in PHP, and the page in Blade/JS stays thin.

```json
{
  "filters": {"period": "2019-20", "state": null, "district": null, "level": "state",
              "theme": null, "indicator": "inst_del_rate"},
  "scope": {"type": "india", "name": "All India", "sub_level": "state"},
  "period": {"key": "2019-20", "label": "2019-20 Full year (Apr–Mar)"},
  "previous_period": {"key": "2018-19", "label": "2018-19 Full year"},
  "findings": [{
    "key": "stands_out:inst_del_rate:india:worst", "type": "stands_out", "score": 0.81,
    "sentence": "Meghalaya has the lowest Institutional delivery rate at 50.8%, 43.0 pts below All India.",
    "numbers": [{"text": "50.8%", "value": 50.8, "of": "Meghalaya"},
                {"text": "43.0 pts", "value": 43.0, "of": "gap"}],
    "filters": {"indicator": "inst_del_rate", "state": "Meghalaya"},
    "panel": {"type": "ranking", "title": "...", "chart": {}}
  }],
  "cards": [{"id": "inst_del_rate", "label": "Institutional delivery rate", "value": 93.79,
             "value_text": "93.8%", "change_text": "+1.0 pts", "verdict": "better",
             "spark": [92.8, 93.79], "flags": []}],
  "sections": {"act": [], "explore": []},
  "notes": [{"type": "over_100", "text": "Includes 66 values above 100%"}],
  "meta": {"updated_at": "01 Dec 2026", "config_version": 3}
}
```

Each finding lists in `numbers` every number its sentence contains, so a test can check that each one matches a computed value.

---

## 9. Cards

- Up to **8** cards: a person's choice in Configure, else a default list from the dictionary.
- Fields: `value_text` (formatted), `change_text`, `verdict` (better / worse / same / up / down / none), `spark` (a mini line when 2 or more distinct periods exist), `flags`.
- `null` change shows "—", never 0.
- Fixed-reference figures (census) say "Census 2011, fixed reference" instead of a change.
- Each flag shows as a small warning line under the card. **Never hide flags.**
- Colours: better = green, worse = red, same/neutral = grey.

### 9.1 Number formatting (Indian style)

| Value | Shown |
|---|---|
| missing | `—` |
| unit `%` | 1 decimal: `93.8%` |
| short form, ≥ 1 crore (10,000,000) | `116.24 Cr` |
| short form, ≥ 1 lakh (100,000) | `18.99 L` |
| whole number, or ≥ 1,000 | Indian grouping: `1,21,08,54,977` |
| below 10 | 2 decimals: `4.37` |
| otherwise | 1 decimal: `11.8` |
| change, `pp` | `+0.9 pts` |
| change, `pct` | `+6.2%` (never `-0.0`) |

PHP for these is in Appendix A.

---

## 10. Trust flags

Work these out per figure for the current scope (over its sub-places).

| Flag | Rule | Effect |
|---|---|---|
| `over_100` | Unit is `%` and value > 100 (the estimated base is too small). | **Kept** in totals and card values, so they match the source. **Left out** of rankings, movers, gaps, findings and best/worst. Card note: "Includes N values above 100%". |
| `negative` | A count below 0. | Same exclusions as above. Note: "N values below zero, left out". |
| `outlier` | Robust z ≥ 3.5 among the unflagged values (Appendix A, `madZ`). | Kept, marked "unusual". Not used for "stands out" unless the previous period was also extreme on the same side (robust z ≥ 2). |
| `low_coverage` | Fewer than 50% of the scope's sub-places have a value. | Map hidden. Ranking says "N of M places reported". |
| `reported_only` | Dictionary marks it. | Card note "Reported by facilities only." plus the official reference, if one is written down. Never a number from a model. |
| `no_period` | A running total with no period of its own. | No change, trend or movers. Card: "Total as published on {date}". |
| `unmatched_places` | Source places that didn't match the master list. | Listed in Data notes with a count. |

`rankable(values)` = values that are not null and are not flagged `over_100` or `negative`. Outliers stay rankable.

---

## 11. Findings ("What stands out")

Each finding type is a fixed calculation on the current scope's values. It applies only to figures with a direction (`up` or `down`), except concentration and data warnings.

**Candidates:** the cards, the Explore indicator, and up to about 40 more figures (those with the best coverage). Checking every figure on every view is slow and adds noise.

### 11.1 Types, tests and sentences

Thresholds are in Appendix C. Sentences are templates; `{v}` values are formatted per section 9.1.

| Type | Test | Sentence template | Proof chart |
|---|---|---|---|
| `stands_out` | Rate, directed, at least 8 rankable places. For the best and the worst place: distance from the median ≥ 1.5 × IQR, **or** \|robust z\| ≥ 2. An `outlier` place counts only if it was also extreme in the previous period. | "{place} has the {highest\|lowest} {figure} at {v}, {gap} {above\|below} {parent}." | Ranking, with that place highlighted |
| `gap` | Rate, directed, scope is a state or a district (not India). Compares it to its parent (state vs India, district vs its state). Needs \|gap\| ≥ max(5 pts, 10% of the parent's value) for `%`; for other units, ≥ 10% relative. Skipped when either value is over 100%. | "{place} is {gap} {ahead of\|behind} {parent} on {figure} ({v} against {parent_v})." | Two bars: parent and place |
| `change` | Directed, has a previous value, no `no_period` flag, at least 5 places with both values. Biggest improvement and biggest decline, each needing \|Δ\| ≥ max(1 pt, 5% of the previous value) for `pp`, or \|Δ\| ≥ 5% for `pct`. Previous values above 100% or below 0 are ignored. | "{a} improved most on {figure} ({+Δ}); {b} slipped most ({−Δ})." | Diverging bars |
| `change` (worsened) | Fewer than 30% of places improved, and at least one worsened. | "{n} of {m} {states\|districts} got worse on {figure}." | Diverging bars, up to 15 places |
| `turning_point` | Directed, at least 4 **distinct** periods (never year-to-date windows). The last change reverses a run of 2 or more changes in the other direction. | "{figure} {rose\|fell} in {period} after {falling\|rising} for {n} periods ({v_before} to {v_now})." | Line with the periods |
| `concentration` | Count (no direction needed), at least 10 places with values ≥ 0. Either the top 3 hold ≥ 40% of the total, or the top 20% of places hold ≥ 50%. | "{a}, {b} and {c} hold {s}% of all {total} {figure} in {scope}." or "The top {k} {places} hold {s}% …" | Treemap |
| `moves_together` | Two directed rates, each with at least 10 rankable places, sharing at least 10 places, \|Spearman ρ\| ≥ 0.5, and not near-duplicates (11.3). | ρ > 0: "Where {x} is low, {y} is also low (ρ = {r}). Association, not cause." ρ < 0: "Where {x} is high, {y} is low (ρ = {r}). Association, not cause." | Scatter |
| `behind_on_many` | At least 3 directed figures with 5 or more rankable places each. A place is "behind" on a figure when its percentile score is ≤ 20 (the bottom fifth). Finds places behind on 3 or more figures **and** on at least half the figures they have. | ≤ 3 places: "{a}, {b} and {c} are in the bottom fifth on 3 or more indicators." More: "{n} districts are in the bottom fifth on 3 or more indicators." | Heatmap: places × indicators |
| `people_affected` | Direction `up`, unit `%`, has a base per place. Shortfall per place = (100 − rate) ÷ 100 × base, for rates between 0 and 100; at least 5 places. Names the biggest contributor. | "{place} accounts for {k} of the {N} {base} without {figure}." | Bars of shortfall, top 15 |
| `data_warning` | `over_100` or `negative` on ≥ 10% of the values in scope; or `low_coverage` with ≥ 10% of places missing. | "{n} of {m} {states} values on {figure} are above 100%: not ranked." / "Only {n} of {m} {districts} reported {figure}." | Ranking |

**Text rules:** "highest/lowest" follows the value, not the verdict: for a `down` figure the worst place is the *highest*. A gap is in "pts" for `%` and in relative % otherwise. Use "state"/"states" or "district"/"districts" to match the scope's sub-level.

### 11.2 Ranking: which 5 are shown

```
score = size × reach × reliability          (each between 0 and 1)
```

| Part | How it is worked out |
|---|---|
| **size** | stands_out: min(1, distance from median ÷ IQR), or min(1, \|z\| ÷ 4) when IQR = 0. gap: min(1, \|gap\| ÷ (0.3 × \|parent\|)). change: min(1, biggest \|Δ\| ÷ IQR of current values), 0.5 when IQR = 0. worsened: 1 − share improved. turning_point: min(1, \|last change\| ÷ average size of the run's changes). concentration: the share held. moves_together: \|ρ\|. behind_on_many: min(1, places found ÷ (0.2 × places)). people_affected: k ÷ N. data_warning: the share flagged or missing. |
| **reach** | √(share of the scope's **base** in the places involved). Without a base: √(share of places involved). For gap, concentration, turning point, people affected and data warning, reach = 1. moves_together: shared places ÷ places in scope. |
| **reliability** | 1 − (places in scope without a rankable value) ÷ (places in scope), then × 0.5 when fewer than 10 places are involved. Data warnings use 1. |

Then:

1. Sort by score (highest first), then by type in this order: stands_out, change, behind_on_many, people_affected, gap, concentration, moves_together, turning_point, data_warning; then by key.
2. Walk the list, skipping a finding when its type already has 2, or any of its figures already has 2.
3. Stop at 5.
4. Leave out findings a person dismissed in Configure. The dismiss key is `{type}:{figure keys joined by +}`, so it survives filter changes.

### 11.3 Near-duplicates

Two figures are near-duplicates (never a `moves_together` finding or a scatter panel) when they share their numerator, match the same dictionary entry, or have \|ρ\| ≥ 0.95 and the same theme. Example: institutional delivery rate and safe delivery rate (ρ = 0.95) are true together, but that tells nobody anything.

### 11.4 Short insight bullets (optional, simpler)

For a lighter page, or a PDF, these fixed bullets work without the scoring above:

1. **Range:** "{figure} ranges from {low} in {place} to {high} in {place} across {n} districts."
2. **Needs attention (rates only):** "{worst} needs attention: worst-performing district on {figure} (lowest at {v}; best is {best} at {v})."
3. **Concentration (counts, at state scope):** "{top} holds {s}% of {state}'s {figure} ({v} of {total})." and, with 5 or more places, the smallest group holding half: "{k} of {n} districts hold {s}% of {figure}: {names}."
4. **Gap to state (rates):** "{worst} is at {v}, worse than {state}'s {v} (a gap of {d})."
5. **Unusual values** (8 or more places): values more than 3 × IQR outside the middle half: "{n} districts with unusual {figure} values …: {names}. Check for reporting errors."
6. **Movers:** "Versus {previous}: largest improvement in {a} (+Δ), largest decline in {b} (−Δ)."
7. **Missing:** "{m} of {n} districts have no {figure} value for this selection (not reported or no valid base)."
8. **State vs India (rates):** "{state}'s {figure} is {v}, above/below the national {v}; ranks {r} of {n} states."
9. **Each card's change:** "{card} improved/worsened/rose/fell: {change} versus {previous}."

---

## 12. Panel rulebook: which chart, and when

Panels are chosen by fixed rules. Explore shows, for the chosen indicator, every panel whose rule passes, in this order:

| # | Panel | Shown only when | Chart | Other chart a user may pick |
|---|---|---|---|---|
| 1 | `trend` | No `no_period` flag; 3 or more **distinct** periods with a value. | Line | Bars |
| 1b | `ytd_trend` | Instead of `trend`, when only year-to-date windows exist: 3 or more windows in a year. One line per year, with the note "Year to date: each point includes the ones before it". | Line | Bars |
| 2 | `current_vs_previous` | No `no_period`; a previous value exists, or exactly 2 distinct periods. Paired bars per place when 5–30 places have both; otherwise one pair for the scope. | Grouped bars | — |
| 3 | `map` | Rate only (**counts never get a shaded map**); outlines exist for the sub-level (states for India, districts for a state; no district map at India scope); at least 5 areas with values **and** at least 50% of the scope's places. | Shaded map | Ranking (replaces the ranking panel) |
| 4 | `ranking` | At least 5 rankable places. More than 25: show the top 10 and bottom 10. Reference line at the parent's value. Hover: "{place}: {v} · rank {r} of {n}". | Horizontal bars, best first | — |
| 5 | `share` | Count, at least 5 places with values ≥ 0. Treemap can drill down from state to districts. | Treemap | Bars with share |
| 6 | `movers` | No `no_period`; at least 5 places with both values (previous values above 100% or below 0 ignored). Top 5 rises and top 5 falls. Green = better, red = worse, grey for neutral figures. Hover: "{place}: +Δ ({prev} → {now})". | Diverging bars | — |
| 7 | `distribution` | Rate over at least 15 places. Bins for `%`: 10-point bins below 70, 5-point bins from 70 to 100, one bin above 100. Otherwise 8 equal bins. | Histogram | Box plot |
| 8 | `spread` | District values in at least 3 states with 5 or more districts each (values over 100% left out). Sorted by median. | Box plot per state | — |
| 9 | `place_period` | No `no_period`; at least 4 distinct periods; at least 5 places (at most 40, best first by the latest period). | Heatmap: places × periods | — |
| 10 | `rank_over_time` | No `no_period`; at least 3 periods; at least 5 places present in all of them. At most 20 lines (top 10 + bottom 10). | Bump chart (rank axis reversed) | — |
| 11 | `place_indicator` | At least 3 directed indicators with 5 or more rankable places each. At most 12 indicators × 40 places. Cell colour = percentile score (best = 100). | Heatmap: places × indicators | — |
| 12 | `relationship` | The indicator is a rate; at least 4 rates (at most 10) sharing 10 or more places with it. | Heatmap of Spearman ρ, diverging colours | — |
| 13 | `cross_section` | The indicator is a rate; the other rate with the highest \|ρ\| ≥ 0.4 over 10 or more shared places, not a near-duplicate. Bubble size = the base, when one exists. Title note: "Association, not cause." | Scatter / bubble | — |
| 14 | `breakdown` | 3 or more figures with the same theme and unit that have a value. | Horizontal bars | — |
| 15 | `funnel` | The indicator's dictionary `steps`: 3 to 6 counts, all with values. **If any step is larger than the one before it, draw bars instead.** | Funnel | Bars |
| 16 | `table` | Whenever any value exists. Every place with value, previous, change, rank and flags. Export CSV from here. | HTML table | — |

**Where to act** (section 2 of the page): the `place_indicator` heatmap for all candidate figures, plus "people affected" bars for the coverage rate with a base that has the largest total shortfall.

### 12.1 Never rules

- No line from one period. No trend or movers for a running total with no period.
- No adding up rates.
- No map shaded by a raw count (big places would always look worst or best). Counts get a ranking and a treemap.
- No India map for one state's data. No map when fewer than half the areas have values.
- No funnel whose steps grow.
- No flagged value (`over_100`, `negative`) in a ranking, movers list, best/worst sentence or finding. It stays visible in the table with its flag.
- No green/red for a neutral figure. No pie charts. No dual axes. No more than 8 category colours.

### 12.2 Order and Configure

Sections are fixed: findings → cards → where to act → explore → notes. Inside Explore, the order is the table above. A person can (in Configure, saved per dataset for everyone): rename a figure, set its direction or theme, hide it, pick the cards (up to 8), hide or pin a panel (a pinned panel goes first in its section), switch a panel's chart to its listed alternative, and dismiss a finding. Saves carry `based_on_version`; a stale save gets HTTP 409 and the screen reloads.

---

## 13. Charts and maps in the browser

- The Nimbli portal already uses **ApexCharts 3.54.1** (bars, lines, heatmaps, treemaps, box plots, scatter, funnel) and **Leaflet 1.9.4** (maps). Using the same libraries keeps the look consistent.
- **Build each chart's settings in PHP** and send them ready to draw, so one generic Blade/JS component can draw any chart. Keep them plain JSON (no JavaScript functions): put the hover text on every data point (`tip`), and the click filter too (`filter: {"state": "Bihar"}`).
- **Click to filter:** the component merges `filter` into the current filters, updates the URL, and asks for the view again.
- **ApexCharts draws the first bar at the top,** so send rankings best first. It draws the last heatmap series at the top, so reverse heatmap rows.
- **Maps:** load GeoJSON outlines into `L.geoJSON`, with **no background tiles**. Street tiles draw India's borders differently from the official map. District outlines (Census 2011) are available from DataMeet under CC BY 2.5 India, and the dashboard must credit them. Key each outline by your `places.map_key`.
- **Map colours:** 7 sequential blue steps, each holding about the same number of places (quantiles of the rankable values), so a figure where most places sit at 93–100% still shows differences. Grey (`#efefef`) for no value. Flagged values don't stretch the scale.
- **Colours** (marks only; text, axes and background come from the site theme):

```
sequential  #cce3fd #9dc8f7 #6aabf1 #338ced #2370cd #1757ac #0e3d7e
diverging   #c42a2b #f19b9b #efefef #84b9f3 #1757ac
good #0aac23   bad #dc3c3d   neutral #9c9c9c   highlight #f2a600
categories  #257de0 #f47230 #00b894 #f2a600 #ee7fac #008a17 #6a4ce2 #ec4647
label on a coloured cell: white when the fill's luminance < 0.4, else #191919
```

---

## 14. Laravel structure

### 14.1 Classes (suggested)

```
app/Dashboard/
  Fmt.php                 number formatting (Appendix A)
  Stats.php               median, quartiles, robust z, Spearman, percentile scores, bins (Appendix A)
  FigureMeaning.php       person > dictionary > name rules > assistant > default (section 6)
  Aggregator.php          SQL from section 5; writes agg_values
  Scope.php               resolves filters -> scope, sub-places, parent, period, previous period
  ScopeValues.php         per figure: overall, parent, per sub-place values, previous values, trend
  FilterOptions.php       section 7
  TrustFlags.php          section 10
  Findings/               one class per finding type + Ranker.php (section 11)
  Panels/                 one class per panel rule (section 12) + ChartBuilders/
  Cards.php               section 9
  DashboardService.php    view(filters): scope -> values -> flags -> findings -> cards -> panels -> notes
  Http/DashboardController.php
  Jobs/RefreshAggregates.php   after each data load
  Jobs/SuggestFigureMeaning.php (optional, section 14.4)
config/dashboard.php       every threshold (Appendix C)
config/figure_dictionary.php  known figures: label, direction, theme, kind, base, steps, reported_only
```

### 14.2 Routes

```
GET   /dashboards/{survey}/filters        filter options with counts and defaults
POST  /dashboards/{survey}/view           the whole page for one set of filters (JSON, section 8.1)
POST  /dashboards/{survey}/panel          one panel (lazy loading, or another chart type)
GET   /dashboards/{survey}/figures        every figure with its meaning and where it came from
GET   /dashboards/{survey}/config         configuration + version
PATCH /dashboards/{survey}/config         save; 409 when based_on_version is stale
GET   /dashboards/{survey}/export.csv     the Explore table (UTF-8 with BOM, so Excel shows Indian names)
GET   /dashboards/maps/{name}.geojson     outlines (cache for a day)
```

Check that the logged-in user may see that survey on every route.

### 14.3 Speed

- After each data load, a queued job (`RefreshAggregates`) fills `agg_values` for every figure × period × state and country (and districts, which are just copies of `facts`, or read `facts` directly). Page views then read small tables.
- Cache each `/view` answer by (survey, filters, config version, data version) with `Cache::remember`. Clear it when data or configuration changes.
- Only compute what the view needs: the cards, the Explore indicator, and about 40 candidate figures for findings.
- Target: a view in under 2 seconds once warm.

### 14.4 Optional: small AI calls from Laravel

Use AI only to suggest **label, direction, theme and kind** for figure names that the dictionary and the name rules can't place. Rules:

- Run it in a **queued job** after a data load, never during a page view.
- Send only figure keys, names, units and source names. **Never send values.**
- Batch up to 60 figures per call. Ask for JSON in the prompt and **validate** every answer: `direction` ∈ {up, down, neutral}; theme ≤ 40 characters; label ≤ 60 characters; kind ∈ {count, rate}. Drop anything else.
- Store each answer with `*_how = 'assistant'`. **Never overwrite a person's or the dictionary's value.**
- Cache by a fingerprint of (key, name, unit, source), so the same figures never cost a second call.
- With no key, a timeout or bad JSON, the figures stay neutral and nothing fails.
- Some model endpoints return broken JSON in their strict "JSON mode". Asking for JSON in the prompt and validating it yourself is more reliable.

```php
// app/Dashboard/Jobs/SuggestFigureMeaning.php (sketch; provider-neutral, OpenAI-compatible API)
public function handle(): void
{
    $figures = Figure::query()
        ->where('survey_id', $this->surveyId)
        ->where(fn ($q) => $q->where('direction_how', 'default')->orWhere('theme_how', 'default'))
        ->get(['id', 'key', 'label', 'unit', 'source']);

    foreach ($figures->chunk(60) as $chunk) {
        $todo = $chunk->reject(fn ($f) => Cache::has('meaning:' . sha1("$f->key|$f->label|$f->unit|$f->source")));
        if ($todo->isEmpty()) continue;

        $response = Http::withToken(config('services.llm.key'))
            ->timeout(60)
            ->post(config('services.llm.url') . '/chat/completions', [
                'model' => config('services.llm.model'),
                'messages' => [
                    ['role' => 'system', 'content' =>
                        'You classify names of figures on a public-sector data dashboard. For each figure say '
                        . 'whether a higher value is better (up), worse (down) or neither (neutral); a theme of '
                        . '2-4 words; a clearer label only if the name is technical; and kind (count or rate). '
                        . 'Answer only JSON: {"figures":[{"key":..,"direction":..,"theme":..,"label":..,"kind":..}]}'],
                    ['role' => 'user', 'content' => $todo->map->only(['key', 'label', 'unit', 'source'])->values()->toJson()],
                ],
            ]);
        if (! $response->successful()) return;                      // stay neutral; never fail

        $text = $response->json('choices.0.message.content') ?? '';
        $start = strpos($text, '{');
        $end = strrpos($text, '}');
        $data = ($start !== false && $end > $start)
            ? json_decode(substr($text, $start, $end - $start + 1), true)
            : null;
        foreach (($data['figures'] ?? []) as $answer) {
            // validate each field (allowed values, lengths) and save only where *_how is still 'default'
        }
        // remember each fingerprint in Cache (forever) so it is asked once
    }
}
```

---

## 15. Forecasts ("Looking ahead")

The Nimbli backend estimates the next two years with a time-series machine-learning model (Chronos) that runs only in Python. **This can't run in PHP.** Options:

1. **Leave it out** (recommended for a small use case).
2. **A simple straight-line trend**, only with 5 or more yearly points, and labelled "simple trend, not a forecast". Never show it when the latest data is old (for example, data ending 2019-20 must not "estimate" 2025).
3. **Call a forecasting service later,** if it is ever needed.

---

## 16. Testing and acceptance

**Tests (Pest or PHPUnit), with small hand-made datasets:**

- **Each aggregation rule:** a rate from parts ≠ the average of percentages; population is not multiplied by the number of periods; year-to-date windows are not summed; a place reporting only the base doesn't change the rate.
- **Each finding type,** in both cases: passes the threshold, and just misses it.
- **Each never rule:** a growing funnel becomes bars; a count never gets a map; flagged values never appear in rankings, movers or findings; one period gives no trend.
- **Numbers in sentences:** every number in a `sentence` appears in its `numbers` list and equals the computed value.
- **Determinism:** the same input twice gives the same JSON (apart from a timestamp).
- **Filters:** every offered option returns a non-empty view; a bad combination gives 422.
- **Places:** two districts with the same name in different states stay separate.
- **Stats helpers** against known answers (Appendix A notes the expected values).

**Done when:**

- [ ] No empty panel anywhere; panels appear only when their rule passes.
- [ ] No value above 100% (or negative count) appears in any ranking, movers list or finding; cards say how many such values they include.
- [ ] State and India rates equal total ÷ total of the parts.
- [ ] Choosing a state switches the map to its districts; clicking a bar or area filters the page.
- [ ] A person's correction (direction, label, hidden figure) survives a data reload.
- [ ] No AI call happens during a page view.
- [ ] Views are fast once warm (under 2 s).

---

## 17. Build order

1. **Data and numbers:** tables (section 4), loader, `Aggregator` with the section 5 rules, `agg_values` job, tests for section 5.
2. **Filters + cards + Explore table + ranking + map + trend:** filters with counts, cards with change and verdict, the first panels, trust flags.
3. **The other panels** from section 12 and the never rules.
4. **Findings** (section 11) with ranking, "Where to act", data notes.
5. **Configure** (overrides, cards, pin/hide, dismiss) with version checks; CSV export.
6. **Optional:** the AI meaning job (section 14.4).

---

## 18. Prompt template for the AI coding assistant

> You are implementing a data dashboard in our Laravel app (PHP 8.2+, Laravel 11, MySQL 8, ApexCharts + Leaflet in the browser). The attached document "Building a data dashboard with filters and insights in Laravel" is the specification. Follow every rule marked MUST. Put every threshold in `config/dashboard.php` exactly as in Appendix C. Never compute numbers in JavaScript or with an AI model: all numbers come from SQL and PHP. Every insight sentence is a fixed template from section 11.
>
> Our data: [describe the tables, columns and a few sample rows; say what a "place" and a "period" are in our data; list which figures are counts and which are rates, and their parts].
>
> Start with step [1] of section 17. Before writing code, list any place where our data doesn't fit the document's model and ask me how to handle it. Write tests (Pest) for each rule as you go, using small hand-made datasets.

---

## Appendix A: PHP helpers

These give the same results as the original implementation (checked on 11,001 values for rounding). Expected values for tests: `Stats::quartiles([1,2,3,4,5,6,7,8])` = `[2.75, 4.5, 6.25]`; `Fmt::indianGrouping(1210854977)` = `"1,21,08,54,977"`.

```php
<?php

namespace App\Dashboard;

final class Fmt
{
    public const MISSING = '—';

    /**
     * $v with $places decimals. sprintf rounds the exact stored number, the same way
     * Python's round()/format do (round() and number_format() differ on about 5% of values).
     */
    public static function dec(float $v, int $places): string
    {
        $s = sprintf("%.{$places}f", $v);
        return preg_match('/^-0\.?0*$/', $s) ? substr($s, 1) : $s;   // never "-0.0"
    }

    public static function indianGrouping(float|int $n): string
    {
        $whole = self::dec((float) $n, 0);
        $sign = str_starts_with($whole, '-') ? '-' : '';
        $digits = ltrim($whole, '-');
        if (strlen($digits) <= 3) {
            return $sign . $digits;
        }
        $tail = substr($digits, -3);
        $head = substr($digits, 0, -3);
        $groups = [];
        while (strlen($head) > 2) {
            array_unshift($groups, substr($head, -2));
            $head = substr($head, 0, -2);
        }
        if ($head !== '') {
            array_unshift($groups, $head);
        }
        return $sign . implode(',', [...$groups, $tail]);
    }

    public static function isPercent(?string $unit): bool
    {
        return trim((string) $unit) === '%';
    }

    /** 93.8%, 1,438, 116.24 Cr (short), 4.37, 11.8 */
    public static function value(?float $v, ?string $unit = null, bool $short = false): string
    {
        if ($v === null || is_nan($v)) {
            return self::MISSING;
        }
        if (self::isPercent($unit)) {
            return self::dec($v, 1) . '%';
        }
        if ($short && abs($v) >= 1e7) {
            return self::dec($v / 1e7, 2) . ' Cr';
        }
        if ($short && abs($v) >= 1e5) {
            return self::dec($v / 1e5, 2) . ' L';
        }
        if (floor($v) == $v || abs($v) >= 1000) {
            return self::indianGrouping($v);
        }
        return abs($v) < 10 ? self::dec($v, 2) : self::dec($v, 1);
    }

    /** "pp" for a % figure (points), "pct" otherwise (relative %). */
    public static function changeKind(?string $unit): string
    {
        return in_array(trim((string) $unit), ['%', 'pp'], true) ? 'pp' : 'pct';
    }

    /** +0.9 pts | +6.2% | — */
    public static function change(?float $delta, string $changeKind): string
    {
        if ($delta === null || is_nan($delta)) {
            return self::MISSING;
        }
        $text = self::dec($delta, 1);
        $sign = (float) $text > 0 ? '+' : '';
        return $sign . $text . ($changeKind === 'pp' ? ' pts' : '%');
    }

    public static function changeOf(?float $value, ?float $previous, string $changeKind): ?float
    {
        if ($value === null || $previous === null) {
            return null;
        }
        if ($changeKind === 'pp') {
            return $value - $previous;
        }
        return $previous == 0.0 ? null : ($value - $previous) / abs($previous) * 100;
    }

    /** better | worse | same | up | down | null */
    public static function verdict(?float $delta, string $direction): ?string
    {
        if ($delta === null) {
            return null;
        }
        if ((float) self::dec($delta, 1) == 0.0) {          // shows as 0.0: neither better nor worse
            return 'same';
        }
        if ($direction === 'neutral') {
            return $delta > 0 ? 'up' : 'down';
        }
        return ($direction === 'up' ? $delta > 0 : $delta < 0) ? 'better' : 'worse';
    }
}

final class Stats
{
    /** Keep finite numbers only. Keys are place names or ids (strings). */
    public static function clean(array $values): array
    {
        return array_filter($values, fn ($v) => (is_int($v) || is_float($v)) && is_finite((float) $v));
    }

    public static function median(array $xs): float
    {
        $xs = array_values($xs);
        sort($xs);
        $n = count($xs);
        $m = intdiv($n, 2);
        return $n % 2 ? (float) $xs[$m] : ($xs[$m - 1] + $xs[$m]) / 2;
    }

    /** [Q1, median, Q3], "inclusive" method (same as Excel QUARTILE.INC). Null below 2 values. */
    public static function quartiles(array $xs): ?array
    {
        $xs = array_values(self::clean($xs));
        sort($xs);
        $n = count($xs);
        if ($n < 2) {
            return null;
        }
        $m = $n - 1;
        $out = [];
        for ($i = 1; $i <= 3; $i++) {
            $j = intdiv($i * $m, 4);
            $delta = $i * $m - $j * 4;
            $out[] = ($xs[$j] * (4 - $delta) + $xs[$j + 1] * $delta) / 4;
        }
        return $out;
    }

    /** Robust z per place: 0.6745 × (x − median) ÷ MAD. Empty below 3 values or when MAD = 0. */
    public static function madZ(array $values): array
    {
        $v = self::clean($values);
        if (count($v) < 3) {
            return [];
        }
        $med = self::median($v);
        $mad = self::median(array_map(fn ($x) => abs($x - $med), $v));
        if ($mad == 0.0) {
            return [];
        }
        return array_map(fn ($x) => 0.6745 * ($x - $med) / $mad, $v);
    }

    /** Average ranks (1-based); ties share the mean of their positions. */
    private static function ranks(array $xs): array
    {
        $order = array_keys($xs);
        usort($order, fn ($a, $b) => $xs[$a] <=> $xs[$b]);
        $ranks = array_fill(0, count($xs), 0.0);
        $n = count($order);
        for ($i = 0; $i < $n;) {
            $j = $i;
            while ($j + 1 < $n && $xs[$order[$j + 1]] == $xs[$order[$i]]) {
                $j++;
            }
            for ($k = $i; $k <= $j; $k++) {
                $ranks[$order[$k]] = ($i + $j) / 2 + 1;
            }
            $i = $j + 1;
        }
        return $ranks;
    }

    /** [rho|null, shared places]. Null below $minN shared places or with no spread. */
    public static function spearman(array $a, array $b, int $minN = 5): array
    {
        $a = self::clean($a);
        $b = self::clean($b);
        $shared = array_values(array_intersect(array_map('strval', array_keys($a)), array_map('strval', array_keys($b))));
        sort($shared, SORT_STRING);
        $n = count($shared);
        if ($n < $minN) {
            return [null, $n];
        }
        $ra = self::ranks(array_map(fn ($k) => (float) $a[$k], $shared));
        $rb = self::ranks(array_map(fn ($k) => (float) $b[$k], $shared));
        $ma = array_sum($ra) / $n;
        $mb = array_sum($rb) / $n;
        $cov = $va = $vb = 0.0;
        for ($i = 0; $i < $n; $i++) {
            $x = $ra[$i] - $ma;
            $y = $rb[$i] - $mb;
            $cov += $x * $y;
            $va += $x * $x;
            $vb += $y * $y;
        }
        if ($va == 0.0 || $vb == 0.0) {
            return [null, $n];
        }
        return [round($cov / sqrt($va * $vb), 6), $n];
    }

    /** [[place, value], …] best first (highest first unless lower is better); ties by name. */
    public static function bestFirst(array $values, string $direction): array
    {
        $items = [];
        foreach ($values as $k => $v) {
            $items[] = [(string) $k, (float) $v];
        }
        usort($items, fn ($p, $q) => $direction === 'down'
            ? [$p[1], $p[0]] <=> [$q[1], $q[0]]
            : [-$p[1], $p[0]] <=> [-$q[1], $q[0]]);
        return $items;
    }

    /** 0–100 per place, 100 = best (direction-aware); ties share a score. */
    public static function percentileScores(array $values, string $direction): array
    {
        if (count($values) < 2) {
            return array_map(fn () => 50.0, $values);
        }
        $ordered = self::bestFirst($values, $direction);
        $n = count($ordered);
        $positions = [];
        foreach ($ordered as $i => [, $v]) {
            $positions[(string) $v][] = $i;
        }
        $out = [];
        foreach ($ordered as [$place, $v]) {
            $same = $positions[(string) $v];
            $out[$place] = round(100 * (1 - (array_sum($same) / count($same)) / ($n - 1)), 1);
        }
        return $out;
    }
}
```

**PHP traps:** array keys that look like numbers ("10") become integers, so key places by a string such as `"s:10"` or by name, and cast keys with `(string)`. Use `float` (DOUBLE), not `DECIMAL` strings, in the statistics.

## Appendix B: one finding detector in PHP (pattern for the rest)

```php
final class StandsOut
{
    /** @return Finding[] */
    public function detect(Candidate $c, Scope $scope): array
    {
        $cfg = config('dashboard.findings');
        if ($c->kind !== 'rate' || ! $c->directed() || count($c->rankable) < $cfg['min_standout_places']) {
            return [];
        }
        [$q1, $median, $q3] = Stats::quartiles(array_values($c->rankable));
        $iqr = $q3 - $q1;
        $z = Stats::madZ($c->rankable);
        $ordered = Stats::bestFirst($c->rankable, $c->direction);
        $parent = $c->overall;                                   // the scope's own value
        $parentName = $scope->district ? $scope->state : $scope->name;

        $out = [];
        foreach (['worst' => end($ordered), 'best' => reset($ordered)] as $end => [$place, $v]) {
            $dist = abs($v - $median);
            $passes = ($iqr > 0 && $dist >= $cfg['iqr_k'] * $iqr) || abs($z[$place] ?? 0) >= $cfg['z_standout'];
            if (! $passes || ($c->isOutlier($place) && ! $c->wasExtremeBefore($place))) {
                continue;
            }
            $high = ($end === 'best') === ($c->direction === 'up');
            $t = new SentenceNumbers();                         // records every number it formats
            $sentence = sprintf('%s has the %s %s at %s', $place, $high ? 'highest' : 'lowest',
                $c->label, $t->value($v, $c->unit, $place));
            if ($parent !== null) {
                $sentence .= sprintf(', %s %s %s', $t->gap($c, $v, $parent),
                    $v >= $parent ? 'above' : 'below', $parentName);
            }
            $size = $iqr > 0 ? min(1.0, $dist / $iqr) : min(1.0, abs($z[$place] ?? 0) / 4);
            $score = $size * $c->reach([$place]) * $c->reliability(count($c->rankable));
            $out[] = new Finding(
                key: "stands_out:{$c->key}:{$scope->key()}:$end",
                type: 'stands_out',
                sentence: $sentence . '.',
                numbers: $t->numbers,
                score: $score,
                figures: [$c->key],
                filters: $c->filterFor($scope, $place),
                panel: RankingPanel::proof($c, highlight: $place),
            );
        }
        return $out;
    }
}
```

## Appendix C: `config/dashboard.php` (all thresholds, starting values)

```php
<?php

return [
    'max_cards' => 8,
    'top_findings' => 5,

    'trust' => [
        'over' => 100.0,            // a % above this is flagged over_100
        'outlier_z' => 3.5,         // robust z for "unusual"
        'low_coverage' => 0.5,      // below this share of places reporting: low_coverage
    ],

    'findings' => [
        'iqr_k' => 1.5,
        'z_standout' => 2.0,
        'min_standout_places' => 8,
        'gap_pts' => 5.0,
        'gap_rel' => 0.10,
        'change_pts' => 1.0,
        'change_rel' => 0.05,
        'worsened_share' => 0.30,
        'top3_share' => 0.40,
        'top20_share' => 0.50,
        'min_concentration_places' => 10,
        'rho_together' => 0.5,
        'dup_rho' => 0.95,
        'bottom_fifth' => 0.2,
        'many' => 3,
        'warn_share' => 0.10,
        'min_shared' => 10,
        'few_places' => 10,         // reliability × 0.5 below this
        'min_turn_periods' => 4,
        'min_change_places' => 5,
        'per_figure' => 2,
        'per_type' => 2,
        'type_order' => ['stands_out', 'change', 'behind_on_many', 'people_affected', 'gap',
                         'concentration', 'moves_together', 'turning_point', 'data_warning'],
    ],

    'panels' => [
        'min_places' => 5,
        'min_distribution' => 15,
        'min_shared' => 10,
        'rho_cross' => 0.4,
        'rank_trim' => 25,          // above this many places: top and bottom 10
        'trim_each' => 10,
        'heat_places' => 40,
        'heat_indicators' => 12,
        'relationship_indicators' => 10,
        'map_min_share' => 0.5,
        'bump_max' => 20,
        'min_trend' => 3,
        'min_place_periods' => 4,
        'paired_max' => 30,
        'movers_each' => 5,
        'spread_states' => 3,
        'spread_districts' => 5,
        'steps_min' => 3,
        'steps_max' => 6,
        'order' => ['trend', 'ytd_trend', 'current_vs_previous', 'map', 'ranking', 'share', 'movers',
                    'distribution', 'spread', 'place_period', 'rank_over_time', 'place_indicator',
                    'relationship', 'cross_section', 'breakdown', 'funnel', 'table'],
        'alternatives' => ['trend' => ['bars'], 'ytd_trend' => ['bars'], 'map' => ['ranking'],
                           'share' => ['bars'], 'distribution' => ['boxplot'], 'funnel' => ['bars']],
    ],

    'published_pct' => [            // section 5.3: when two counts reproduce a published %
        'tolerance_pts' => 0.06,
        'min_agreement' => 0.95,
        'min_places' => 3,
    ],
];
```
