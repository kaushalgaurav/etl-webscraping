# Authentication for the ETL backend and Surveypointmaster: a signed note from Laravel (design)

Date: 2026-12-16. Status: approved (user, 2026-12-16: "now proceed with plan").

**Scope decided by the user (2026-12-16): build this for the ETL backend only.** "We won't make any
change in the surveypointmaster repo for now, the flow will be working there same as this is
working now." Surveypointmaster stays documented (§9) as the plan for later, and the ETL code is
loosely coupled so the same check can be dropped into Surveypointmaster then (§7.1).

Unanswered questions (§14) are built on these assumptions, each safe to correct later:
the Laravel team builds §6; nothing reaches the backend without a login (watch-only mode shows any
exception before enforcing); Laravel sends `view` or `edit`; viewers may generate PDF reports.

Covers two repos and one contract with the Laravel portal:
- **ETL backend**: this repo (`platform/backend/`), FastAPI, Postgres.
- **Surveypointmaster**: `~/projects/sambodhi/surveyPointMaster`, FastAPI, reads MYSQL-A.
- **Laravel portal** (research.nimbli.ai, another team): issues the note. Its part is written
  here as a contract (§6). We don't change its code.

Monitoring (MySQL-B, not built yet) joins later with the same contract and its own audience (§5).

## 1. Why

What was found on 2026-12-10 / 2026-12-16 (recon notes in memory `etl-auth-situation`):

- **The ETL backend is open to the internet.** `https://research.nimbli.ai/etl/health`,
  `/etl/docs` and `/etl/openapi.json` answer anyone. None of the 117 endpoints checks the caller.
  Anyone can read any survey's data, read anyone's Nima chats (the chat trusts a `user_id` in the
  address), start Website searches (our server visits any address it's given), generate reports
  (translation costs money) and delete things. CORS allows every origin.
- **The portal's login never reaches us.** Laravel logs people in with a session cookie
  (`nimbli_research_session` + `XSRF-TOKEN`, 2 h). Sessions live in Laravel's files or Redis:
  MYSQL-A has no sessions table, and the cookie is encrypted with Laravel's master key. The browser
  calls Laravel's `/etl-ingest/...` routes (e.g. `/etl-ingest/web/804/tables`). Laravel then calls
  us from its server with nothing that says who is asking.
- **Surveypointmaster is open to the internet too:** `https://research.nimbli.ai/surveypointmaster/health`
  and `/surveypointmaster/docs` answer anyone (2026-12-16; `root_path="/surveypointmaster"`).
- **Surveypointmaster has keys but no users.** Three different fixed keys: `x-api-key` checked
  against `API_KEY` (`app/auth.py`); `X-Auth-Key` against `API_AUTH_KEY` (charts); an
  `x-api-key` header compared inline against `VALID_API_KEY` (`/generate-survey-questions`,
  `/generate-word`) or `API_AUTH_KEY` (`/process-sav`, `/process-dta`). None of them knows the
  user or checks the survey: `GET /api/v1/charts/{survey_url}/{workspace_id}` returns any
  survey's data to whoever holds the key. A wrong key is written to the log (`auth.py`), and
  `/process-sav` prints **both the received and the expected key**. `/process-sav` and
  `/process-dta` open whatever file path the caller sends (`FilePath.path`), and
  `/generate-word` downloads whatever `survey_logo` address the body names
  (`services/word_generator.py`).
- **The browser doesn't call the services directly** on the pages checked (a survey's Fetched
  Data page and the workspace dashboard, 2026-12-16): their requests go to `/etl-ingest/...`, and
  none of their 15 scripts mention `/etl/`, `surveypointmaster` or a key. Other pages weren't
  checked; the audit line (§7.7) shows any direct browser call during `report` mode.
- **Nima's `user_id` today is not MYSQL-A's `users.id`.** In the local database it holds 10–12
  character text values (user names), not numbers.
- **Who may open what is recorded in MYSQL-A, but its meaning lives in Laravel's code.**
  `survey.user_id` (owner), `survey.workspace_id`, `survey.assign_user`, `survey.access` (0/1),
  `workspaces.user_id`, `workspace_sharemail` (`shared_user_id`, `accessType` 1/3),
  `users.type` (1 = one super admin, 0 = normal, 2 = team member with `parent_id`), roles
  Admin/User. Our `survey_id` **is** MYSQL-A's `survey.id` (Laravel's `etl_jobs` / `etl_merges`
  record the same number).
- **The ETL screens may not check ownership.** In the local MYSQL-A copy, `etl_jobs` shows user 2
  running a Fetch on survey 636, which belongs to user 113, with no assignment, share or admin
  role. It may be test data, but nobody has confirmed that Laravel checks. (Probing this on the
  live site was blocked as unauthorized access: test it with two accounts, §11.)

## 2. Decisions

- **User, 2026-12-10:** security and keeping each person to their own surveys are "the most
  important thing". Think about the server only, not local. Both repos need it.
- **User, 2026-12-16:** "start planning this approach" for the proposal of 2026-12-10:
  - a **signed note** on every call from Laravel, stamped with a **private key only Laravel
    holds**; the Python services hold only the public half;
  - **three locks**: the door (services answer only on the server itself), the note (who is
    asking), the survey check (may they open this survey);
  - **Laravel decides survey access when it makes the note** ("no access, no note"); the services
    check that the survey asked for matches the note.
- **Assumption to confirm (§14, question 1):** the Laravel team will build its part (§6). If they
  can't, the fallback is §13 option D (services read the rules from MYSQL-A themselves).

## 3. Goals, non-goals, anti-goals

**Goals**
- Nobody reaches the ETL backend or Surveypointmaster except Laravel on the same server.
- Every call carries a note nobody but Laravel can make, naming the person, their role, the
  survey and the access level, valid for at most 2 minutes.
- Every ETL endpoint has an explicit rule (§8), checked on every call; a new endpoint without a
  rule fails a test, so nothing ships unprotected by accident.
- A person sees and changes only the surveys Laravel lets them open; lists that span all surveys
  today show only the note's survey, unless the person is an admin.
- Nima's chats, daily limits and approvals belong to the person in the note, never to a name
  in the address.
- The switch-over never breaks the portal: watch first, enforce later (§11).

**Non-goals**
- Changing how people log in to the portal (Laravel's session login stays).
- Writing Laravel's survey rules. They are Laravel's; we only check what its note says.
- White-label partners. The note has a `partner` slot that stays empty (memory: white-label comes
  later); `PARTNER = None` stays.
- Monitoring's own implementation (it isn't built yet).
- The browser calling the services directly (§13 option C).

**Anti-goals (a failure even if it "works")**
- A fixed key that, once leaked, lets anyone act as anyone forever.
- A service able to make notes (if a service is broken into, the attacker must not be able to
  forge notes for other services or people).
- Survey rules written twice (PHP and Python) that drift apart.
- Notes, keys or secrets in logs, error messages, job payloads or the database.
- Any endpoint left without a rule because someone forgot it.
- Breaking scheduled work: Auto refresh runs, forecasts and background jobs don't come over HTTP
  and must keep running untouched.

## 4. How it fits together

```
Browser ──session cookie──▶ Laravel (research.nimbli.ai)
                             1. who is this? (its own login)
                             2. may they open survey 636, view or edit? (its own rule)
                                no → 403, no note made
                             3. makes a note, stamps it with the PRIVATE key
                                     │  Authorization: Bearer <note>
                                     ▼  http://127.0.0.1:<port>   (never the public address)
             ┌───────────────────────┴───────────────────────┐
             ▼                                               ▼
   ETL backend (aud "etl")                      Surveypointmaster (aud "surveypoint")
   4. stamp real? for me? not expired?          same checks, same file (§9)
   5. this endpoint's rule (§8):
      survey asked for == note.survey?
      access enough? admin? the person's own chat?
   6. run the request
```

The note is a standard JWT. "Stamped with the private key" = signed with Ed25519 (`EdDSA`).
Laravel uses `firebase/php-jwt` (6.x supports EdDSA through PHP's built-in sodium); the services
use `PyJWT[crypto]` (the ETL repo already has `cryptography>=42`; Surveypointmaster needs both
added).

## 5. The note (the contract)

**Header:** `Authorization: Bearer <note>` on every call. Nothing else is trusted for identity.

**Keys:** the formats `firebase/php-jwt` uses for EdDSA. Public key = base64 of the raw 32-byte
Ed25519 key; Laravel's private key = base64 of sodium's 64-byte secret key (seed + public key).
`scripts/make_service_keys.py` prints a new pair in these formats with a `kid`.

**Signature:** `alg` must be `EdDSA`. Every other algorithm (`none`, `HS256`, `RS256`…) is
refused, so nobody can sign with the public key as if it were a shared secret. `kid` names
the key, so keys can be rotated (§10). EdDSA needs PHP's `sodium` extension on the server (built
in since PHP 7.2, but it can be disabled). *Builder's call, made once before the contract file is
written:* if `sodium` is missing and can't be enabled, use `ES256` (P-256, through PHP's
`openssl`) instead. Still a private/public pair, still exactly one accepted algorithm, never both.

**Contents (claims):**

| Claim | Value | Notes |
|---|---|---|
| `iss` | `"nimbli-portal"` | must match exactly |
| `aud` | `"etl"` / `"surveypoint"` / later `"monitoring"` | one service per note; a service refuses notes for another |
| `sub` | MYSQL-A `users.id` as a string, e.g. `"113"` | the person; `"system:<task>"` for Laravel's background tasks |
| `role` | `"user"` / `"admin"` / `"system"` | `admin` = whoever Laravel treats as admin (today `users.type = 1`); `system` = a Laravel background task acting for a survey |
| `survey` | MYSQL-A `survey.id` (integer) or `null` | the survey this call is about; `null` only for calls about no survey |
| `access` | `"view"` / `"edit"` / `null` | what Laravel's rule allows on `survey`; `null` when `survey` is `null` |
| `partner` | `null` | reserved for white-label |
| `legacy_user` | optional text ≤ 64 | the person's old id in this service (Nima's old `user_id`), signed so history can move once (§7.5; added 2026-12-16 after review: the unsigned address value could be guessed) |
| `iat`, `exp` | Unix seconds | `exp − iat` ≤ 120; 30 s leeway for the clock |
| `jti` | random id (UUID) | written to the audit log; lets one call be traced in both Laravel's and our logs |

No names, emails or other personal details go in the note.

**What the services check, in order** (any failure = 401 with a `code`, §7.6):
1. header present and `Bearer`;
2. `kid` known, `alg` = `EdDSA`, signature valid against that public key;
3. `iss` = `nimbli-portal`, `aud` = this service;
4. not expired (`exp` + 30 s ≥ now), `iat` not in the future (− 30 s), `exp − iat` ≤ 120;
5. `role`, `survey` and `access` well-formed and consistent (`survey` null ⇔ `access` null;
   `system` notes carry a survey).

## 6. Laravel's part (contract for the Laravel team)

1. **Key pair**, made once on the server (`openssl genpkey -algorithm ed25519`). The private key
   is a file only Laravel's user can read (`chmod 600`, outside the web root, path in `.env`).
   The public key is given to each service.
2. **One note maker**, e.g. `ServiceNote::for(User $user, string $audience, ?Survey $survey)`:
   - runs Laravel's own survey rule (owner, assigned, workspace shared, admin, parent account:
     whatever Nimbli's real rule is). Not allowed → throw 403; **no note is ever made for a
     survey the person can't open**;
   - sets `access` from the same rule (`view` or `edit`), `role` (`admin` for the super admin),
     `exp` = now + 60 s, a fresh `jti`;
   - signs with the private key.
3. **One way of calling each service**, e.g. `Http::etl()` / `Http::surveypoint()`. It always
   attaches a fresh note and uses the **local** address (`http://127.0.0.1:<port>`). Every
   `/etl-ingest/...` route and every Surveypointmaster call goes through it; no route calls a
   service any other way.
4. Every route passes **the survey it is about**: the same number it puts in the address or
   body. Routes about no survey (lists of designs, connectors, Census place search, question
   generation for a survey not created yet) pass `null`.
5. Background tasks (queue workers polling `/jobs/{id}` and similar) use `role: "system"`,
   `sub: "system:<task name>"` and the survey they work for.
6. Never log a note; never send it to the browser.
7. Strongly recommended, outside this design: the same survey rule on Laravel's own survey pages
   (`/etl-survey/<key>/<user>`, dashboards, reports). No check on our side can protect pages
   Laravel serves from MYSQL-A itself.

A test pair (key + a sample note + the expected decoded claims) is published in
`docs/service-auth-contract.md` (§12), so the Laravel team can check that their notes decode in
Python before anything is switched on.

## 7. ETL backend

### 7.1 One check module
`app/core/service_auth.py` (new): verifies the note (§5) and returns a `Caller`
(`sub`, `role`, `survey`, `access`, `jti`). **Loosely coupled (user, 2026-12-16):** this file
imports nothing from `app` (only the standard library and `PyJWT`); it takes its settings as
plain arguments (mode, public keys, audience) and knows nothing of surveys, routes or tables.
The ETL-specific parts (route rules, survey lookups, Nima) live in a separate module
(`app/core/access.py`) that uses it. So Surveypointmaster (or Monitoring) can later take the same
file unchanged and add only its own rules. No shared package for now, because the repos deploy
separately. The file starts with
"contract: docs/superpowers/specs/2026-12-16-service-authentication-design.md §5" and a version
line, and a test in each repo checks the copy against the contract's test vector.

### 7.2 Settings
- `PLATFORM_AUTH_MODE`: `off` | `report` | `enforce`. **Default `enforce`**: a server deployed
  without keys refuses calls instead of quietly staying open. `report` checks everything, lets the
  call through, and logs what would have been refused (for the switch-over, §11). `off` = no
  checks (local development; `tests/conftest.py` sets it, and the auth tests turn it on).
- `PLATFORM_AUTH_PUBLIC_KEYS`: `kid:base64key[,kid:base64key]` (two during a rotation).
- `PLATFORM_AUTH_AUDIENCE`: `etl`.
- `PLATFORM_API_DOCS`: `false` on the server hides `/docs`, `/redoc`, `/openapi.json`.
- CORS: removed. No browser calls the backend directly; the local test portal (`/ui`, test_main
  only) is same-origin.

In `enforce` with no public keys, startup logs an error and every non-open endpoint answers 503
("authentication is not configured"). Nothing is served open.

### 7.3 Every endpoint gets a rule
One rule per route, declared beside the route (a dependency or route marker; the mechanism is the
builder's). Rules:

| Rule | Passes when |
|---|---|
| `open` | always (no note needed) |
| `signed_in` | any valid note (user, admin or system) |
| `survey_view` | every survey the request names (path, query or body `survey_id`) equals `note.survey`, and `access` is `view` or `edit` (or role admin) |
| `survey_edit` | as above, and `access` = `edit` (or role admin) |
| `object_view` / `object_edit` | the object in the path (job, dataset, scan, upload, table, workflow, run, report job, AI fetch, KPI request) belongs to `note.survey` (§7.4), with the same access test |
| `own` | the Nima chat or proposal belongs to `note.sub` (and to `note.survey` when it has one) |
| `admin` | `role` = `admin` |
| `list` | a list that spans surveys today: non-admins get only `note.survey`'s items; a note with no survey gets 403 `survey_required`; admins see all |

**Objects named in a body count too.** A request that lists objects in its body (Merge's
`dataset_ids`, `web_tables`, `upload_tables`; a Save's items) passes only when every one of them
belongs to `note.survey`. *My call:* strict. `report` mode shows whether a real flow (for example a
merge reusing a dataset from another survey) would break before anything is enforced; if one
does, that flow gets a deliberate exception here.

`role: "admin"` passes every survey rule (the super admin can open any survey). `role: "system"`
passes `survey_*`, `object_*` and `list` for its own survey only, never `admin` or `own`.

A test walks every `APIRoute` of the app and fails if one has no rule. This is how
"nothing ships unprotected" holds.

### 7.4 Every object knows its survey
Most tables already carry `survey_id`: `datasets` (nullable), `web_tables`, `upload_tables`,
`workflows` (runs via their workflow), `agent_conversations`, `agent_actions`, `kpi_requests`,
`dash_kpis`, `gemini_fetches`, `dash_*`, `clean_scores`.

Three don't, and get a **nullable `survey_id` column** (one migration, generated, never applied by
us; the user applies it):
- `jobs`: set at `enqueue` from the payload's `survey_id`, else from `note.survey`. Child jobs of
  an HMIS crawl inherit their parent's.
- `scrape_scans`: `POST /scrape/scan` takes the survey from the note (`survey_edit`; no body
  field). `POST /scrape/scans/{id}/import`'s body `survey_id` must equal both.
- `upload_batches`: the same for `POST /uploads` and `/uploads/{id}/import`. Its read job
  (`upload_read`, polled by the portal) gets the batch's survey.

The migration fills existing rows itself (memory: data moves go inside the migration):
`jobs.survey_id` from `result->'request'->>'survey_id'` where it is a number; scans and batches
from their saved `scrape_import` / `upload_import` job's survey. Rows left empty (unsaved scans
expire within 24 h anyway; older `datasets` with no survey) are **admin-only**.

### 7.5 Nima
- The person is `note.sub`. The `user_id` query parameter goes away.
- **Changed after review (2026-12-16):** the old name is taken only from the note's signed
  `legacy_user` claim, never from the address `user_id` (anyone with a valid note could put another
  person's guessable old name there). History moves for `user` and `admin` notes, never `system`,
  and never from a number. The paragraph below describes the first version.
- **Nobody loses their chats.** Today's chats, proposals and limit counts are stored under the
  `user_id` Laravel sent (user names, §1), not `users.id`. *My call:* while both arrive (from
  step 2 of §11, when Laravel sends the note and still sends `user_id`), the first verified call
  with an old `user_id` moves that name's rows (`agent_conversations`, `agent_actions`) to
  `note.sub`, once, and writes it to the audit log. Both values come from Laravel's verified call,
  so nobody can claim someone else's history. Names never seen by the time `user_id` is removed
  keep their old rows (an admin can move them later).
- Daily limits (`agent/limits.py`) count `note.sub`, so nobody can use someone else's 100
  questions.
- `GET /agent/conversations`: `own`; with `survey_id`, also `survey_view`.
- Approve / reject a proposal: the proposal's own person (`action.user_id == note.sub`) **and**
  `edit` on its survey, or an admin. Today only the partner is checked.
- `POST /agent/index`: `admin`.

### 7.6 Answers when refused
JSON `{"detail": <plain sentence>, "code": <code>}`; the note is never echoed.
- 401: `auth_required` (no note), `auth_invalid` (bad stamp, wrong audience/issuer/algorithm,
  unknown key, malformed), `auth_expired`.
- 403: `survey_mismatch` (survey asked for ≠ note), `survey_required`, `edit_required`,
  `admin_only`, `not_yours` (someone else's chat/proposal).
- 503: `auth_not_configured`; `access_unavailable` (the check couldn't look up who owns an
  object, e.g. §7.4's migration not applied yet). In `report` mode such a failure is logged and
  the call goes through; it never blocks.

### 7.7 Audit line
In `report` and `enforce`, one log line per call through `app/core/log.py`: method, path,
`sub`, `role`, `survey`, `access`, `jti`, decision (`allowed` / code), the caller's address and
whether it came through Apache (`X-Forwarded-For` present) or straight from the server, plus a
short user agent. A call arriving through Apache with a browser user agent is a page calling the
service directly: it shows up in `report` mode before the door closes. Never the note or a key.
Repeated `auth_invalid` from one address in a short time is logged as a warning.

## 8. ETL endpoint rules

Grouped; every route in the app appears here. "edit" = `survey_edit` / `object_edit`, "view" =
`survey_view` / `object_view`.

| Endpoints | Rule | Why |
|---|---|---|
| `GET /health`, `GET /dashboards/maps/{name}.geojson`, `GET /dashboard-report/designs`, `GET /dashboard-report/designs/{key}/{which}.png` | open | no survey data (outlines, design pictures) |
| `GET /connectors`, `GET /census/districts`, `GET /census/geosearch`, `GET /kpi/catalog`, `GET /ai-data/columns`, `GET /warehouse/web/years` | signed_in | reference data, the same for everyone |
| `POST /ingest/probe` | signed_in | makes our server visit an address: never for strangers |
| `POST /ingest/url`, `POST /ingest/upload` (old, no survey) | signed_in | kept for the portal; record `sub` in the audit line |
| `POST /dashboards/{id}/view`, `/panel`; `GET /dashboards/{id}/filters`, `/figures`, `/config`, `/forecast`, `/export.csv` | view | reading the Dashboard |
| `PATCH /dashboards/{id}/config`, `POST /dashboards/{id}/prepare`, `POST /dashboards/{id}/forecast` | edit | change settings or start work |
| `GET /dashboard-report/options`, `POST /dashboard-report/summary`, `GET /dashboard-report/reports?survey_id=` | view | Report page |
| `POST /dashboard-report/reports` | view | a viewer may print what they can see (question 5, §14) |
| `GET /dashboard-report/reports/{job_id}`, `…/all.zip`, `…/files/{name}.pdf` | object_view (report job) | |
| `GET /dashboard-report/translations`, `PATCH …/translations/{id}` | admin | corrections are shared by every survey and hold other surveys' sentences |
| `GET /kpi`, `POST /kpi/aggregate`, `/compute`, `/dimensions`, `GET /kpi/dashboard`, `GET /kpi/suggestions` | view | |
| `POST /kpi`, `/kpi/generate`, `/kpi/suggestions`, `/kpi/added`, `DELETE /kpi/added/{id}` | edit | save or cost model tokens |
| `GET /kpi/{kpi_id}`, `GET /kpi/{kpi_id}/export/pdf` | object_view (KPI request) | |
| `POST /ingest/fetch`, `POST /datasets/merge`, `POST /datasets/merge/clean` | edit | |
| `GET /datasets/merge`, `GET /datasets/merge/clean` | view (survey required for non-admins) | |
| `GET /datasets` | list | |
| `GET /datasets/{id}`, `GET /datasets/{id}/rows` | object_view (dataset) | |
| `POST /exports/csv` | list (view, survey required for non-admins) | it exports by its `survey_id` query, not by dataset (corrected while building) |
| `GET /jobs` | list | |
| `GET /jobs/{id}` | object_view (job) | |
| `GET /warehouse/{connector}`, `/rows`, `/quality`, `GET /warehouse/web/tables`, `/web/state-values`, `GET /warehouse/upload/tables` | view (survey required for non-admins) | today "no survey" = every survey; `/rows`' `job_id` query must be the survey's job |
| `POST /warehouse/{connector}/clean`, `/master`, `/export`, `/rebuild` | edit; without `survey_id`: admin | `/export`'s body `job_id` / `dataset_ids` must be the survey's; `table=` is already filtered by `survey_id` in the handlers |
| `PATCH /warehouse/web/tables/{id}`, `PATCH /warehouse/upload/tables/{id}` | object_edit (table) | |
| `POST /scrape/scan` | edit (survey from the note) | |
| `GET /scrape/scans` | list | |
| `GET /scrape/scans/{id}`, `…/findings/{fid}/rows`, `…/findings/{fid}/download` | object_view (scan) | |
| `DELETE /scrape/scans/{id}`, `POST /scrape/scans/{id}/import` | object_edit (scan) | |
| `POST /uploads` | edit (survey from the note) | |
| `GET /uploads/{id}`, `…/files/{fid}`, `…/findings/{fid}/rows` | object_view (batch) | |
| `POST /uploads/{id}/start`, `…/files/{fid}/local`, `…/import`, `DELETE /uploads/{id}` | object_edit (batch) | |
| `POST /ai-data/fetch`, `POST /ai-data/rebuild` | edit | Gemini costs money |
| `GET /ai-data/fetches` | list | |
| `GET /ai-data/indicators`, `/warehouse`, `/warehouse/rows`, `/export` | view | |
| `GET /ai-data/fetches/{id}`, `…/download` | object_view (fetch) | |
| `DELETE /ai-data/fetches/{id}` | object_edit (fetch) | |
| `GET /workflows` | list | |
| `POST /workflows`, `POST /workflows/etl_refresh/adopt` | edit | |
| `GET /workflows/{id}`, `/runs`, `/snapshots`, `/sources/available`, `GET /workflows/runs/{run_id}`, `…/report.pdf` | object_view (workflow / run) | |
| `PUT /workflows/{id}`, `POST /workflows/{id}/run`, `POST /workflows/{id}/sources`, `DELETE /workflows/{id}/sources/{key}` | object_edit (workflow) | |
| `POST /agent/chat` | view + own | the conversation must be the person's |
| `GET /agent/conversations`, `GET /agent/conversations/{id}` | own (+ view when a survey is given) | |
| `POST /agent/actions/{id}/approve`, `/reject` | own + edit | §7.5 |
| `POST /agent/index` | admin | |
| `GET /sources` | signed_in | the shared list of known sources |
| `POST /sources`, `/sources/seed`, `/sources/run-all`, `/sources/{id}/run` | admin | change the shared registry or fetch for no survey |

The builder checks each row against the code while adding the rules. Where a row turns out wrong
(an endpoint reads a survey some other way), the code's real behaviour decides, the rule follows
the table's intent, and the row is corrected here.

## 9. Surveypointmaster (later: not built now)

**Not part of this work (user, 2026-12-16).** Surveypointmaster keeps working exactly as today. This
section is the plan for when it is done, so the contract already fits it. Until then its public
path, its fixed keys, its key printing and its open file path stay as found (§1); the user knows.

- Add `app/service_auth.py` (copy of §7.1, `aud = "surveypoint"`, settings `AUTH_MODE`,
  `AUTH_PUBLIC_KEYS`; same modes, same defaults, same codes).
- Remove the three key checks (`verify_api_key`, `validate_api_key`, the inline
  `VALID_API_KEY` / `API_AUTH_KEY` comparisons) once `enforce` is on. During `report` they keep
  working beside the note.
- Never log or print a key or a note (fix `auth.py`'s warning and `/process-sav`'s `print`
  now, independently of the rest).
- Docs pages off on the server (`docs_url=None`, `openapi_url=None` unless a setting turns them on).

| Endpoint | Rule | Notes |
|---|---|---|
| `GET /`, `GET /health` | open | |
| `POST /generate-survey-questions`, `/generate-word`, `/generate-questions` | signed_in | used while creating a survey (it may not exist yet) |
| `GET /api/v1/charts/{survey_url}/{workspace_id}` | survey_view | despite its name, `survey_url` **is the survey number** (`database_chart.py` queries `WHERE survey_id = :survey_id` with it): it must equal `note.survey`, else 403 `survey_mismatch`. `workspace_id` only picks the research objectives (`section_contents`). *My call:* in `report` mode, log when it differs from MYSQL-A's `survey.workspace_id`; refuse a mismatch only if a week of logs shows they always agree, otherwise the research objectives are read by the survey's own workspace and the path value is ignored |
| `POST /process-sav`, `/process-dta` | signed_in | plus: the path must resolve (real path, links followed) inside one allowed folder (`ALLOWED_DATA_DIR`); anything else = 400. Today any file on the server can be opened |
| `POST /generate-word` (logo) | signed_in | plus: `survey_logo` is downloaded only from `https` addresses on an allowed list of hosts (the portal's own and its S3 bucket), never a private or loopback address. Today it fetches any address |
| `POST /retrain`, `GET /retrain/status`, `/library/*` | admin | retraining and the shared question library (question 4, §14) |

## 10. Server

- **Door:** each service listens on `127.0.0.1` only (`uvicorn --host 127.0.0.1`). Apache stops
  proxying the public `/etl` path (`/surveypointmaster` later, §9). Laravel's ETL address changes
  to `http://127.0.0.1:<port>` **at the same moment** (§11 step 4). All three apps run on one EC2
  machine (user, 2026-12-10). If any of them turns out to run in a container, "127.0.0.1" becomes
  the container network's private address, published to the host's loopback only: same idea,
  the builder adapts the addresses.
- **Databases are doors too:** Postgres (ETL) and MySQL (MYSQL-A, MySQL-B) must listen only on
  the server itself, or only to the security group of the server. If Laravel reads the ETL
  Postgres directly (it may, for the older Public Sector Dashboard), that goes through its own
  database login, which should be read-only on the tables it reads. Notes don't cover database
  connections.
- **Keys:** the private key only on Laravel's side (§6.1). The public key in each service's
  `.env`.
- **Rotation:** make a new pair with a new `kid`; add its public key beside the old one in every
  service; switch Laravel to the new private key; after 10 minutes remove the old public key.
  Rotate at least once a year, and at once if the private key may have leaked.
- Scheduled work (Auto refresh, forecasts, background jobs, startup tasks) runs inside the
  process and never passes through these checks.
- **Operators' tools never need a note.** Only Laravel makes notes, so no "ops key" exists.
  *My call:* maintenance done by hand on the server runs as a command-line tool that does its
  work in its own process, not by calling the HTTP API. `scripts/fix_district_ids.py`, which
  today posts its re-merges to `http://127.0.0.1:8000`, runs the merges itself instead.
  (Later, §9: Surveypointmaster's retraining and question-library ingest get command-line entry points too.)
  Whoever can run a command on the server can already read every database, so this adds no
  new power.

## 11. Rolling it out without breaking the portal

0. **Before anything else, safe now:**
   - Apache refuses public `/etl/docs`, `/etl/redoc`, `/etl/openapi.json` and
     (Surveypointmaster's own docs pages and key printing: later, with §9.)
   - Someone tests with two accounts whether Laravel lets user B open user A's survey through
     an `/etl-ingest/...` address (the answer tells how urgent §6.7 is).
1. **Apply migration `b7e2d4a9c163` (`alembic upgrade head`) first, then ship the ETL code with
   `PLATFORM_AUTH_MODE=report`.** The new code reads `jobs.survey_id` at startup and won't start
   without the migration. Everything still works.
   The audit log shows every call that would be refused.
2. **Laravel ships §6** (key pair, note maker, one client per service).
3. **Watch.** When a full working week of logs shows no would-be refusals except intended ones
   (strangers, tests), go on. Each would-be refusal is a Laravel route still to fix, or a row of
   §8 to correct.
4. **Close the door:** services on `127.0.0.1`, Apache's public `/etl` removed, Laravel's
   addresses local, all in one change window.
5. **`PLATFORM_AUTH_MODE=enforce`**.
6. **Remove** Nima's `user_id` parameter. (Surveypointmaster's old keys: later, §9.)

Going back: set `PLATFORM_AUTH_MODE=report` (one setting, no deploy).

## 12. Testing

- **Note check:** good note; expired; `iat` in the future; lifetime over 120 s; wrong `aud`;
  wrong `iss`; unknown `kid`; a changed claim (stamp broken); `alg: none`; `HS256` signed with the
  public key as a secret; `RS256`; missing header; `Basic` instead of `Bearer`.
- **Rules:** the route walk test (every route has a rule); for each rule a passing and a refused
  call; `survey_mismatch` for path, query and body survey ids; object rules for each object kind;
  `list` filtering; admin passes; system can't reach `admin`/`own`.
- **Modes:** `off` lets all through; `report` lets all through and logs would-be refusals;
  `enforce` refuses; `enforce` without keys = 503.
- **Nima:** chats, limits and approvals use `note.sub`; another person's conversation id starts
  a fresh chat (as today) and reading it is `not_yours`.
- **Migration:** the backfill fills `jobs.survey_id` from payloads and scans/batches from their
  imports (the user applies it; tests build their own database).
- **Contract file** `docs/service-auth-contract.md`: claims, header, codes, the test key pair and
  a sample note. The ETL tests decode the sample note with the test public key (Surveypointmaster's will too, later), so a change
  to the contract breaks both. The Laravel team checks their output against it.
- **Frontend guides:** `docs/frontend-guide.md` and `docs/dashboard-frontend-guide.md` get an
  "Authentication" section (no `user_id` in Nima calls; every call goes through the local client
  with a note; new 401/403 codes).

## 13. Approaches considered

| | Approach | Verdict |
|---|---|---|
| A | Fixed shared key + `X-User-Id` header (what Surveypointmaster does, without the user) | Easiest. But the key never changes; one leak (settings file, a log line, a pasted request) lets anyone act as anyone, forever. Rejected. |
| **B** | **Signed note per call, private key only in Laravel, services hold the public half** | **Chosen.** The secret never travels; a copied note dies in 2 minutes; a broken-into service can't forge notes; small work on each side. |
| B′ | Same, but signed with a shared secret (HS256) | Simpler keys, but every service could then make notes. If one is broken into, the attacker can forge notes for everyone. Rejected. |
| C | Browser calls the services directly with a Laravel/Passport token | Would end Laravel's per-route mapping, but means rewriting every portal route and keeping tokens in the browser. Possible later; the note format would carry over. |
| D | Services decide survey access themselves by reading MYSQL-A (owner / assigned / shared / admin) | Works without Laravel's survey rule, but the rules (`accessType` 1/3, `access` 0/1, parent accounts) are written twice and drift; needs a MYSQL-A login in every service; doesn't protect Laravel's own pages. **Fallback** if the Laravel team can't do §6.2. |
| E | Services read the Laravel session to learn the person | Impossible: sessions aren't in MYSQL-A, the cookie is encrypted with Laravel's master key, and it never reaches the services. |
| F | Network lock only (localhost, no note) | Needed (lock 1) but not enough: any process on the box, or a request-forgery bug in Laravel, could still call as anyone. |

## 14. Open questions (for the user / Laravel team)

1. **Will the Laravel team build §6** (note maker with the survey rule, one client per service,
   local addresses)? If not, §13 option D replaces §6.2 and this design is updated.
2. **Nimbli's real survey rule**: who may open someone else's survey, and who may change it
   (owner, assigned user, workspace shared with `accessType` 1 or 3, parent account, admin)? It
   is Laravel's to implement, but §8's view/edit split assumes Laravel can tell view from edit.
3. **People without a login or without access:** does anything reach either service for them,
   e.g. a shared report link, a public survey (`survey.access = 1`?), an embedded chart? "No access,
   no note" serves nobody outside; if such features exist, the note needs a narrow "shared" form
   (one report, read only) and this design grows a section.
4. **Which Surveypointmaster branch is deployed, and which should the work target?** The local
   checkout is on `poc/word-extraction`; `main` has no `/library/*`. And is the question library /
   retraining admin-only, or for a content team role?
5. Should a person with **view** access be able to generate PDF reports (§8 says yes)?

## 15. Left to the builder

- The route-rule mechanism (dependency per route, router-level dependency plus markers, or a
  table keyed by route name), as long as the route walk test enforces it.
- How body `survey_id`s are compared (a dependency that reads the parsed body model, or a helper
  every handler calls), as long as every survey named anywhere in the request is checked.
- File names, setting parsing, log format.
- Splitting the work into plan parts (likely: ETL check + rules; migration + object surveys;
  Nima; contract file + guides). Surveypointmaster is not part of the plan (§9).
