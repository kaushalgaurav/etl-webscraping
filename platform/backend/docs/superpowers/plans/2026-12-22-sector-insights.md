# Plan: Sector insights (spec 2026-12-21-sector-insights-design.md)

Run inline by me, test first, one commit per task, no Claude attribution lines. Migrations are generated, never applied: you apply them.

**22 Dec, after stage 1:** moved into the ETL backend (developer: the separate app was over-engineering). Tasks 1–5 now mean: a module `app/modules/sectors/`, tables in `app/models/sectors.py` with a migration in the ETL chain, the ETL's login with a `sector` claim, the uploads storage, and builds as `sector_build` jobs on the forecast worker. Stages 2–3 build on that.

## Stage 1: upload → dashboard → estimates (usable on its own)
1. App skeleton: `sectors/` package, `sectors.main:app` (root_path `/sectors`), `SECTORS_` settings, own DB session, SQLite default `data/sectors/sectors.db`, own Alembic folder.
2. Separation guards: a test that importing `sectors.main` never loads `app.db.session`, `app.models` or ETL routers/services; make the assistant client's call log pluggable (one small ETL change).
3. Login: `service_auth.verify` takes the scope claim name (default `survey`, ETL unchanged); sector app uses audience `sectors` + claim `sector`; a rule per route + "every route has a rule" test.
4. Four tables + first migration: `sec_sectors` (with the assistant-answer cache as JSON), `sec_files`, `sec_builds` (figures, places, arrows, tables read and the summary in one `model` JSON), `sec_values` (actuals and estimates, told apart by `kind`); the assistant call log goes to the server log.
5. Sector create/rename, uploads (presigned S3 + local fallback), start → build job on a single-worker pool; startup marks cut-off builds `interrupted`.
6. Reader: header row, layouts (long / wide by year / matrix), views of the same numbers skipped, column roles, bounds, derived columns, units (fraction shown as %).
7. Figures across files: identity + stable key, period/place from sheet/title/file name, newest upload wins on overlaps, place matching with the crosswalk.
8. Unusual years (test: sample marks exactly 2020 and 2021).
9. "Sum" arrows (subset search ≤ 20 values, Total-row test; sample: 10 causes → Maternal disorders).
10. Estimates contest: 5 start years, three methods (chronos via existing worker, low priority, thread cap), winner per figure, even ranges ±q80; test: leave-one-start-year-out holds 70–95%.
11. Build pipeline end to end: build ids, atomic switch, "How we read your data" summary, status endpoint, partial/failed rules.
12. Dashboard: filters, view (cards, trend with bands, ranking, map, parts + heatmap), fixed-sentence insights, CSV export; panels in the ETL chart format.
13. Frontend guide for Laravel (`docs/sectors-frontend-guide.md`) + auth contract addition; end-to-end test on ihme_data.xlsx (copy into tests as a fixture).

## Stage 2: exact what-if and "which factor"
14. Assistant answers (step, direction, "contains" yes/no) with cache, checks and hourly self-repair of missing answers.
15. "Contains" and "ratio" arrows.
16. What-if engine: pinned changes, arrow order, sum/contains/ratio arithmetic, ranges, ripple text; test: Bihar haemorrhage −30% → 0.353%.
17. Levers + goals: push replaces the path, "already ahead", goal pace vs places' record; test: Bihar order other direct, indirect, haemorrhage.
18. `web` table panel; guide updated.

## Stage 3: pattern arrows
19. Pair rules (forward steps only, never same step, not into sum totals), fits with place + year levels out, the four data tests + assistant plausibility, joint refit (≤ 3).
20. Made-up sector test: true arrow found near its strength, no arrow between siblings or backwards; what-if and levers use pattern arrows with their wording.

## After each stage
- Full test suite passes; CLAUDE.md and HANDOVER.md updated; you review before the next stage starts.
