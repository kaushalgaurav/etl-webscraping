# Report Languages Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Print state reports in Hindi (`language: "hi"`), translated through Sarvam with a number check and a stored, correctable memory.

**Architecture:** The report job keeps building the English dashboard view, then `localize.view` swaps every printed text for its Hindi (fixed strings in code, places transliterated, everything else translated and number-checked), and the template prints it with a Devanagari font.

**Tech Stack:** FastAPI, SQLAlchemy + Alembic, Jinja2, `requests` (Sarvam REST), Playwright Chromium printing, pytest.

**Spec:** `docs/superpowers/specs/2026-12-04-report-languages-design.md`

## Global Constraints

- Sarvam: `POST {base}/translate` and `{base}/transliterate`, header `api-subscription-key`, one string per call; translate body `{input, source_language_code: "en-IN", target_language_code: "hi-IN", model: "sarvam-translate:v1", mode: "formal", numerals_format: "international"}` → `translated_text`; transliterate body `{input, source_language_code: "en-IN", target_language_code: "hi-IN", numerals_format: "international"}` → `transliterated_text`. Max 2,000 characters per translate call.
- Settings (unprefixed): `SARVAM_API_KEY` (none), `SARVAM_BASE_URL` (`https://api.sarvam.ai`), `SARVAM_RPM` (60). Tests set `SARVAM_API_KEY=""`.
- English output must stay byte-for-byte what it is today (`language` default `en`).
- Never apply migrations; generate only. No git commits (the user commits and pushes).
- Tests never call Sarvam: inject a fake client via `sarvam.set_client`.

## Review Focus

- Sarvam returns a sentence that drops or changes a number → English sentence printed, counted in `meta.kept_english` (test in Task 3).
- Same text twice in one report → one Sarvam call (memory hit) (Task 3).
- Person-corrected translation is used and never overwritten by Sarvam (Task 3).
- Map area names must stay English (they key the outlines) (Task 4).
- `language: "hi"` with no key → 422 before the job is queued (Task 6).

---

### Task 1: Settings, language list, Sarvam client

**Files:**
- Modify: `app/core/config.py` (after the Gemini settings), `tests/conftest.py`
- Create: `app/modules/dashboard_report/languages.py`, `app/modules/dashboard_report/sarvam.py`
- Test: `tests/dashboard_report/test_languages.py`

**Interfaces:**
- Produces: `languages.Language(code, name, english_name, sarvam_code)`; `languages.LANGUAGES: dict[str, Language]` (`en`, `hi`); `languages.available() -> list[Language]`; `languages.public() -> list[dict]` (`code`, `name`, `english_name`); `languages.check(code: str) -> Language` raising `languages.LanguageError`.
- Produces: `sarvam.SarvamError(RuntimeError)`; `sarvam.Client(api_key, base_url, rpm, retries=3, session=None)` with `.translate(text: str, target: str) -> str` and `.transliterate(text: str, target: str) -> str` (`target` = Sarvam code, e.g. `hi-IN`); `sarvam.get_client() -> Client` (from settings; `SarvamError` when no key); `sarvam.set_client(client | None)`.

- [ ] Tests: `available()` codes == `["en"]` with no key and `["en", "hi"]` with `settings.sarvam_api_key` monkeypatched; `check("xx")` and `check("hi")` (no key) raise `LanguageError` with different messages; `Client.translate` posts the exact body above (fake session records it) and returns `translated_text`; a 429 then 200 returns the text after one retry (sleep monkeypatched); a 402 raises `SarvamError` mentioning "credit" with no retry; an input over 2,000 characters raises `SarvamError` without a call.
- [ ] Run `.venv/bin/python -m pytest tests/dashboard_report/test_languages.py` → FAIL.
- [ ] Implement. Pacing: minimum gap `60 / rpm` seconds between calls (module lock). Retry 429/500/502/503/504 with backoff 2, 4, 8 s; 402 → "Sarvam: the credit balance is empty"; 403 → "Sarvam: the API key was refused"; others → status + error message.
- [ ] Run → PASS.

### Task 2: Translation memory table

**Files:**
- Create: `app/models/report_translation.py`; register in `app/models/__init__.py`
- Create: migration via `alembic revision --autogenerate -m "report translations"` (read it; keep only this table)

**Interfaces:**
- Produces: `ReportTranslation(WebTableBase, Base)`, table `report_translations`: `source_language` String(8), `target_language` String(8), `kind` String(16) (`sentence` | `label` | `place`), `source_hash` String(64), `source_text` Text, `translated_text` Text, `origin` String(16) (`sarvam` | `person`); unique (`target_language`, `kind`, `source_hash`).

- [ ] Generate the migration; confirm it only creates `report_translations`. Do not apply.

### Task 3: Translator (memory + Sarvam + number check)

**Files:**
- Create: `app/modules/dashboard_report/translations.py`
- Test: `tests/dashboard_report/test_translations.py`

**Interfaces:**
- Consumes: Task 1 client, Task 2 model.
- Produces: `numbers_match(source: str, translated: str) -> bool`; `Translator(db, language: Language, client)` with `.text(text, kind="sentence") -> str` (English back when the check fails or the text is empty / has no letters), `.place(name) -> str`, `.kept_english: int`; `entries(db, language, kind, q, limit) -> list[dict]`; `correct(db, external_id, text) -> dict` (raises `LookupError`).
- States and All India come from `i18n.STATES_HI` (Task 4) before any call; other places use `client.transliterate`. Hits come from the table (also checks an in-run dict); only checked results are stored.

- [ ] Tests: `numbers_match("Ranges from 2.50 in A to 1.48 in B, a 41.0% gap.", "A में 2.5 से B में 1.48 तक, 41% का अंतर।")` is True; dropping 1.48 → False; Devanagari digits `४१` count as 41; `1,438` == `1438`; the same text twice → one client call; a failing check returns English, increments `kept_english`, stores nothing; a `person` row is returned without a call; `place("Bihar")` == "बिहार" with no call; `correct` sets `origin="person"`.
- [ ] Run → FAIL. Implement. Run → PASS.

### Task 4: Fixed strings and `localize.view`

**Files:**
- Create: `app/modules/dashboard_report/i18n.py`, `app/modules/dashboard_report/localize.py`
- Test: `tests/dashboard_report/test_localize.py`

**Interfaces:**
- Produces: `i18n.STATES_HI: dict[str, str]` (36 states/UTs + "All India"); `i18n.text(language_code) -> Callable[[str], str]` (fixed headings; English identity; unknown key → itself); `i18n.value_text(text, code) -> str` (`Cr` → करोड़, `L` → लाख, `pts` → अंक as whole words); `i18n.flag_words(code) -> dict`; `localize.view(view: dict, translator: Translator) -> dict` (deep copy; sets `meta.language`, `meta.kept_english`).
- Fields translated (kind): `scope.name` (place); `period.label`, `previous_period.label` (sentence); `filters.theme` (label); `meta.sources[]` (fixed); cards: `label` (label), `value_text`/`change_text` (value_text), `period_text`, `definition`, `flags[].text` (sentence); insights: `overall[].sentence`, `focus.district.sentence`, `focus.places[].place` (place) + `.sentence`, `focus.indicators[].sentence`, `indicators[].label` (label) + `value_text` + `insights[].sentence`, `projections[].label` + `.sentence`, `notes[]`; `notes[].text` + `places[]` (place); explore panels of type map/ranking/table: `title`, `why`, `flags[].text`, `rows[].place` (place) / `value_text` / `change_text`, `option.series[].name` (label), `option.series[].data[].x` (place), `option.series[].data[].text` (value_text), `option.xaxis.categories[]` (place), `option.annotations.xaxis[].label.text` (sentence). Never `map.areas[].name`.

- [ ] Tests (fake translator recording calls): Hindi view has Hindi `scope.name`, card label, a sentence; `map.areas[0].name` unchanged; `value_text("116.24 Cr", "hi")` == "116.24 करोड़"; language `en` returns the view unchanged without calls.
- [ ] Run → FAIL. Implement. Run → PASS.

### Task 5: Template, font, printer

**Files:**
- Modify: `app/modules/dashboard_report/render.py` (`html(..., language="en")`, `t`, flag words), `templates/report.html` (every fixed string through `t(...)`, `lang`, footer + page counter), `templates/base.css` (font stacks), `templates/report.js` (ApexCharts `fontFamily`), `printer.py` (`ttf` → `font/ttf`)
- Create: `templates/assets/NotoSansDevanagari.ttf` (google/fonts `ofl/notosansdevanagari`, variable weight) + its OFL note in `OFL.txt`
- Test: `tests/dashboard_report/test_render_language.py`

- [ ] Tests: English HTML unchanged in its headings (`At a Glance` present, `lang="en"`); Hindi HTML has `lang="hi"`, "एक नज़र में", "पृष्ठ " in the `@page` rule, and the Noto font face.
- [ ] Run → FAIL. Implement. Run → PASS.

### Task 6: Job, endpoints, filters

**Files:**
- Modify: `app/modules/dashboard_report/reports.py`, `app/modules/dashboard_report/router.py`, `app/modules/dashboard/schemas.py` (`FilterOptions.languages`), `app/modules/dashboard/service.py` (`filters`)
- Test: `tests/dashboard_report/test_report_language_api.py`

**Interfaces:**
- `ReportsRequest.language: str = "en"`; 422 via `languages.check`. Job: per place, after `dashboard.view`, `localize.view(view, Translator(db, lang, client))`; `SarvamError` fails that place; non-English + no browser fails the place (`"Reports in <name> need the report browser…"`); slug gets `-<code>`; entry and history carry `language`; `kept_english` stored on the entry.
- `GET /dashboard-report/translations`, `PATCH /dashboard-report/translations/{id}` (`{"text": str}`, 404 unknown).
- `/dashboards/{id}/filters` → `languages`.

- [ ] Tests: POST with `language: "hi"` and no key → 422 mentioning SARVAM_API_KEY; `language: "xx"` → 422; filters response includes `{"code": "en", ...}` and no `hi` without key; PATCH on unknown id → 404.
- [ ] Run → FAIL. Implement. Run full suite `.venv/bin/python -m pytest` → PASS.

### Task 7: Test portal, docs

- Test portal Report page: Language select from `/filters` `languages`, sent as `language`; reports list shows it.
- `docs/dashboard-frontend-guide.md`: `languages` in filters, `language` in the report request.
- `CLAUDE.md` State reports section: one paragraph on languages, Sarvam, memory, settings.
- `.env.example`: the three Sarvam settings.
- [ ] Run `tests/test_local_ui.py` → PASS.
