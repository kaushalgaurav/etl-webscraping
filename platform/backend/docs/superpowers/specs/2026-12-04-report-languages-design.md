# Report languages (Hindi first, through Sarvam)

Date: 2026-12-04. Status: approved in conversation ("proceed with planning and implementation").

## Why

State officials read reports in Hindi. Today every PDF from `POST /dashboard-report/reports`
is English only. The user already uses Sarvam AI (Indian-language translation) in another
system and chose it here.

## What the user decided

- The generate payload gets a `language` key; the report is printed in that language.
- The filter API the Report page uses (`GET /dashboards/{id}/filters`) lists the languages.
- Translation service: **Sarvam** (`sarvam-translate:v1`). The key comes later
  (`SARVAM_API_KEY`); without it only English is offered.

## Goals

- A report in Hindi: headings, sentences, indicator names, places, periods, notes, chart
  titles, in a font that shows Devanagari.
- No wrong number ever: a translated sentence must carry exactly the numbers of its English
  original, or the English sentence stays.
- Pay for a text once: every translation is stored and reused; a person can correct one and
  the correction wins from then on.

## Non-goals

- The on-screen Dashboard (`/dashboards/{id}/view`, `/dashboard-report/summary`) stays English.
- The simple reportlab layout (no Chromium) is not translated.
- Languages other than Hindi: the code is per-language, but only Hindi is offered now (fonts
  and a native check are needed per script).

## Anti-goals

- A number written by the translation service reaching a PDF unchecked.
- A Hindi request silently printed in English.

## Approaches considered

1. **Hand-written Hindi sentence templates** (deterministic, no service). Best quality per
   sentence, but ~40 patterns rewritten per language and Hindi grammar (gender agreement)
   leaks into the insight code. Rejected by the user in favour of a service.
2. **Translate the finished report text through Sarvam, with a number check and a stored
   memory** (chosen). One code path for any language Sarvam covers; numbers protected by the
   check; quality fixable through stored corrections.
3. **Translate the whole HTML page in one go.** Cheapest to write, but numbers, place names
   and the page structure can't be checked piece by piece. Rejected.

## Design

### API
- `GET /dashboards/{id}/filters` → new `languages: [{code, name, english_name}]`: always
  `en`; `hi` only when `SARVAM_API_KEY` is set.
- `POST /dashboard-report/reports` → `language: "en" | "hi"` (default `en`). Unknown → 422;
  known but not available (no key) → 422 saying so.
- Report status / history entries carry `language`. A non-English PDF's slug ends in
  `-<code>` (`patna-bihar-hi.pdf`).
- `GET /dashboard-report/translations?language=hi&kind=&q=&limit=` and
  `PATCH /dashboard-report/translations/{id}` `{text}` to read and correct the memory
  (`origin` becomes `person`; never overwritten by Sarvam).

### Flow (per place in the `state_reports` job)
`dashboard.view` (English, unchanged) → **`localize.view(view, language)`** → `render.html(...,
language)` → print. `localize` copies the view, collects the texts it prints, resolves each
through the memory then Sarvam, and writes them back.

| Text | How |
|---|---|
| Headings, labels, footer, "page X of N", flag words, source names | fixed Hindi in code (`i18n.py`) |
| Values (`54.8%`, `1,438`, `116.24 Cr`, `+0.9 pts`) | not sent; Cr/L/pts words replaced (करोड़/लाख/अंक) |
| States, All India | fixed Hindi list in code |
| Districts and other places | Sarvam **transliterate** (kind `place`) |
| Sentences, definitions, notes, chart titles/why, period labels, themes | Sarvam **translate** (kind `sentence`), number-checked |
| Indicator names, series names | Sarvam translate (kind `label`), number-checked |

- **Number check:** all digit groups (commas dropped, Devanagari digits read as 0–9, compared
  as values, sign ignored) must be the same multiset in both. Otherwise the English text stays
  and is counted; the Notes page then says how many texts stay in English and why.
- **Memory:** table `report_translations` (WebTableBase): `source_language`,
  `target_language`, `kind`, `source_hash` (sha256 of the text), `source_text`,
  `translated_text`, `origin` (`sarvam` | `person`). Unique on (target, kind, hash). Only
  texts that passed the check are stored.
- **Sarvam client** (`app/modules/dashboard_report/sarvam.py`): `requests`, header
  `api-subscription-key`, `sarvam-translate:v1`, `mode=formal`, `numerals_format=international`,
  2,000-character cap per call (longer texts stay English), paced to
  `SARVAM_RPM` (default 60/min, the pay-as-you-go limit), 429/5xx retried with backoff (3×);
  402/403 and other errors stop the place with a clear message.
- **Failures:** a place whose translation service fails is marked failed with the reason; the
  other places still run. No browser + non-English → that place fails with the install hint.
- **Fonts:** Noto Sans Devanagari (OFL) vendored in `templates/assets/`; added to every font
  stack (page, margin boxes, ApexCharts). `<html lang>` follows the language.
- **Untouched:** map area names (they key the outlines), ids, filters, colours, tooltips.

### Settings
`SARVAM_API_KEY`, `SARVAM_BASE_URL` (`https://api.sarvam.ai`), `SARVAM_RPM` (60), unprefixed
like the other provider keys. Tests blank the key.

### Test portal (test_main only)
A Language drop-down on the Report page, filled from `/filters`.

## Left to the builder
- Exact Hindi wording of fixed headings (native check recommended before release).
- Map legend labels are numeric ranges; untouched.

## Calls made by Claude (not discussed)
- Filter API = `/dashboards/{id}/filters` (the one the Report page calls).
- Only available languages are listed (no disabled entries).
- Districts transliterated, not translated; states from a fixed list.
- Indicator names via Sarvam + memory instead of new dictionary columns.
- Survey name printed as sent (the portal can send a Hindi name).
- Translation failure fails the place instead of printing English.

## Update 2026-12-08: Google Translate

Google Cloud Translation (Basic, v2) is now the translation service when `GOOGLE_TRANSLATE_API_KEY`
is set; Sarvam stays as the fallback when only `SARVAM_API_KEY` is set (`translation.py` picks).
The number check, the memory (`report_translations`, `origin` = `google`) and corrections are
unchanged. Google writes small numbers as words ("2 of 4" → "चार में से दो"), which failed the
check for ~20% of a real Meghalaya report's texts; every number is therefore sent inside
`<span translate="no">` (format html), which brought it to 1 of 88. Google has no
transliteration, so a place name is translated on its own (Patna → पटना); a place spelt
differently from the sentences (e.g. "वेस्ट गारो हिल्स" vs "पश्चिमी गारो हिल्स") can be corrected
through PATCH /dashboard-report/translations.
