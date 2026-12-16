# Service Authentication (ETL backend) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task, inline in this session (user preference: never subagent-driven). Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Every call to the ETL backend must carry a signed note from Laravel. The backend checks the note and refuses any survey, object or admin action the note doesn't allow.

**Architecture:**
- **The note check:** a self-contained module (`app/core/service_auth.py`) verifies the note. It imports nothing from `app`, so Surveypointmaster can reuse it later.
- **The rules:** a central table (`app/core/access_rules.py`) gives every endpoint one rule. One dependency on the shared router (`app/core/access.py`) applies that rule on every call, looking up object owners through `app/core/owners.py`.
- **Modes:** `off` (dev and tests), `report` (check and log only, for the switch-over) and `enforce`.
- **Survey links:** three tables (`jobs`, `scrape_scans`, `upload_batches`) get a `survey_id`, so their objects can be checked against the note.

**Tech Stack:** FastAPI, SQLAlchemy 2, Alembic, PyJWT[crypto] (EdDSA / Ed25519 via `cryptography`), pytest.

**Spec:** `docs/superpowers/specs/2026-12-16-service-authentication-design.md` (approved 2026-12-16). §8 is the endpoint table, §5 is the note contract.

## Global Constraints

- **Header:** `Authorization: Bearer <note>`. Nothing else is trusted for identity.
- **The note:**
  - `alg` must be exactly `EdDSA`.
  - `iss` = `nimbli-portal`, `aud` = `etl`.
  - `exp − iat` ≤ 120 s, with 30 s leeway on time checks.
  - Required claims: `iss aud sub role survey access iat exp jti` (`partner` optional).
- **Claim values:** `role` ∈ `user|admin|system`; `access` ∈ `view|edit|null`; `survey` null ⇔ `access` null; `system` notes carry a survey.
- **Keys:** public key = base64 of the raw 32-byte Ed25519 key. Setting format: `kid:base64[,kid:base64]`.
- **Refusal codes:**
  - 401: `auth_required`, `auth_invalid`, `auth_expired`
  - 403: `survey_mismatch`, `survey_required`, `edit_required`, `admin_only`, `not_yours`
  - 503: `auth_not_configured`, `access_unavailable`
- **Refusal body:** `{"detail": <sentence>, "code": <code>}`. The note is never echoed.
- **Settings:**
  - `PLATFORM_AUTH_MODE` (`off|report|enforce`), **default `enforce`**
  - `PLATFORM_AUTH_PUBLIC_KEYS` (default `""`)
  - `PLATFORM_AUTH_AUDIENCE` (default `etl`)
  - `PLATFORM_API_DOCS` (default `true`; the server sets `false`)
- `app/core/service_auth.py` imports only the standard library, `jwt` and `cryptography`. Never `app.*`.
- Never log, store or return a note or a key.
- **Migrations:** generate or hand-write them, never apply them (the user's global rule). Tell the user the file and `alembic upgrade head`.
- **Surveypointmaster repo:** untouched (user, 2026-12-16).
- **Commits:** no Co-Authored-By or "Generated with" lines (user memory). The user pushes.
- **Before the first `.py` edit:** tell the user that editing `.py` files restarts their `--reload` server and fails running scans and saves (memory `reload-kills-jobs`). The working tree is on `feat/predictive-estimates` with uncommitted work. Ask which branch to build on (memory: branch in the same repo, no worktrees).

## Review Focus

1. **Laravel sends `survey_id` as text** (`"636"` in JSON or query). It must match a note with `survey: 636`, not be refused. Test in Task 4 (`test_text_survey_id_matches`).
2. **File uploads (multipart) under the check.** Reading the body for `survey_id` must never consume or break a multipart stream. Test in Task 5 (`test_multipart_upload_passes_in_enforce`).
3. **Server running new code before the migration is applied.** The owner lookup on `jobs.survey_id` fails. `report` must let the call through (and log); `enforce` must answer 503 `access_unavailable`, never 500. Test in Task 4 (`test_lookup_failure_report_passes_enforce_503`).
4. **Clock edges.** `iat` 29 s ahead passes and 31 s ahead fails; a note 1 s past `exp` passes inside the leeway. Test in Task 1 (`test_clock_leeway_edges`).
5. **Laravel reuses one note for several calls within its minute.** That must work (there's no replay block). Test in Task 1 (`test_same_note_twice`).

---

### Task 1: The note checker, key tool and contract file

**Files:**
- Create: `app/core/service_auth.py`
- Create: `scripts/make_service_keys.py`
- Create: `docs/service-auth-contract.md`
- Create: `tests/auth/__init__.py`, `tests/auth/notes.py` (test helper: key pair + `sign(**claims)`), `tests/auth/contract_vector.json`, `tests/auth/test_service_auth.py`
- Modify: `requirements.txt` (add `PyJWT[crypto]>=2.8`)

**Interfaces:**
- Produces (all in `app/core/service_auth.py`):
  - `ISSUER = "nimbli-portal"`, `ALGORITHM = "EdDSA"`, `MAX_LIFETIME = 120`, `LEEWAY = 30`
  - `@dataclass(frozen=True) class Caller: sub: str; role: str; survey: int | None; access: str | None; jti: str; partner: int | None = None`, with property `is_admin -> bool` (`role == "admin"`)
  - `class AuthError(Exception)`, with attributes `code: str` (`auth_required|auth_invalid|auth_expired`) and `detail: str`
  - `def parse_public_keys(text: str) -> dict[str, Ed25519PublicKey]`. Raises `ValueError` on a bad entry; `""` gives `{}`.
  - `def verify(authorization: str | None, *, keys: Mapping[str, Ed25519PublicKey], audience: str, now: float | None = None) -> Caller`
- Produces (tests): `tests/auth/notes.py`
  - `PRIVATE`, `PUBLIC_B64`, `KID = "test-1"`
  - `KEYS_SETTING = f"{KID}:{PUBLIC_B64}"`
  - `def sign(*, sub="113", role="user", survey=636, access="view", aud="etl", iss="nimbli-portal", iat=None, exp=None, kid=KID, alg="EdDSA", key=None, **extra) -> str`. `iat` defaults to now and `exp` to `iat + 60`.
  - `def bearer(**claims) -> dict` returns `{"Authorization": "Bearer " + sign(**claims)}`.

- [ ] **Step 1: Write the failing tests** in `tests/auth/test_service_auth.py`. Use `notes.sign` and `verify(..., keys=parse_public_keys(notes.KEYS_SETTING), audience="etl")`:
  - `test_good_note` returns `Caller(sub="113", role="user", survey=636, access="view", …)`.
  - `test_missing_header` → `auth_required`. `test_basic_not_bearer` → `auth_invalid`.
  - `test_expired` (`exp` = now − 31) → `auth_expired`.
  - `test_clock_leeway_edges`:
    - `iat` = now + 29 passes; `iat` = now + 31 → `auth_invalid`.
    - `exp` = now − 1 passes.
  - `test_lifetime_over_120` (`exp − iat` = 121) → `auth_invalid`.
  - `test_wrong_audience`, `test_wrong_issuer`, `test_unknown_kid`, `test_tampered_claim` (change one character of the payload part) → all `auth_invalid`.
  - `test_alg_none` (unsigned token, header `{"alg":"none","kid":"test-1"}`) → `auth_invalid`.
  - `test_hs256_with_public_key_as_secret` (`jwt.encode(claims, PUBLIC_B64, algorithm="HS256", headers={"kid": KID})`) → `auth_invalid`.
  - `test_bad_claims`: role `"root"`; access `"edit"` with survey `None`; survey 636 with access `None`; role `"system"` with survey `None`; missing `jti` → each `auth_invalid`.
  - `test_same_note_twice`: verifying the same token twice returns equal callers.
  - `test_parse_public_keys`: two entries give two kids; `"nokid"` raises `ValueError`; `""` gives `{}`.
  - `test_no_app_imports`: walk `ast.parse(Path("app/core/service_auth.py").read_text())` imports. Every module must be in `{"__future__", "base64", "dataclasses", "time", "typing", "collections.abc", "jwt", "cryptography…"}`, and none may start with `app`.
  - `test_contract_vector`: load `tests/auth/contract_vector.json` (`public_key`, `kid`, `note`, `now`, `claims`). `verify(..., now=vector["now"])` equals `vector["claims"]`. `docs/service-auth-contract.md` contains `vector["note"]` and `vector["public_key"]` verbatim.

- [ ] **Step 2: Run the tests to verify they fail**

Run: `venv/bin/pip install "PyJWT[crypto]>=2.8" && venv/bin/python -m pytest tests/auth/test_service_auth.py -q`
Expected: FAIL (`ModuleNotFoundError: app.core.service_auth`).

- [ ] **Step 3: Implement `app/core/service_auth.py`**
  - Read the header with `jwt.get_unverified_header`.
  - Refuse unless `alg == "EdDSA"` and `kid in keys`.
  - Then `jwt.decode(token, keys[kid], algorithms=["EdDSA"], audience=audience, issuer=ISSUER, options={"verify_exp": False, "verify_iat": False, "require": [...]})`.
  - Check `exp`/`iat`/lifetime yourself against `now or time.time()` with `LEEWAY`, so tests can fix the time.
  - Map `jwt.InvalidTokenError` subclasses to `auth_invalid`.
  - In `parse_public_keys`, load each key with `Ed25519PublicKey.from_public_bytes(base64.b64decode(...))`.

- [ ] **Step 4: Implement `scripts/make_service_keys.py`**
  - It takes `--kid` (default `etl-YYYY-MM`).
  - It prints three lines:
    - `PLATFORM_AUTH_PUBLIC_KEYS=<kid>:<base64 raw public>`
    - `LARAVEL_PRIVATE_KEY=<base64 of seed(32)+public(32)>` (the firebase/php-jwt EdDSA secret)
    - `KID=<kid>`
  - It writes nothing to disk.
  - Then generate `tests/auth/contract_vector.json` once from a fresh **test-only** pair: a note with `sub "113"`, `role "user"`, `survey 636`, `access "view"`, a `jti`, `iat` = `now`, `exp` = `now + 60`, and `now` fixed (e.g. `1797000000`).

- [ ] **Step 5: Write `docs/service-auth-contract.md`** for the Laravel team:
  - header and claims table (spec §5);
  - key formats and `make_service_keys.py`;
  - refusal codes;
  - "Laravel's part" (spec §6, condensed);
  - the test public key, kid, sample note and its decoded claims, copied from `contract_vector.json`, marked **test only, never use in production**;
  - a PHP snippet: `JWT::encode($claims, $base64SecretKey, 'EdDSA', $kid)`.

- [ ] **Step 6: Run the tests to verify they pass**

Run: `venv/bin/python -m pytest tests/auth/test_service_auth.py -q`
Expected: all pass.

- [ ] **Step 7: Commit**

```bash
git add requirements.txt app/core/service_auth.py scripts/make_service_keys.py docs/service-auth-contract.md tests/auth/
git commit -m "feat(auth): verify Laravel's signed note (EdDSA), key tool and contract file"
```

### Task 2: Jobs, Website searches and upload batches know their survey

**Files:**
- Modify: `app/models/job.py` (`Job`), `app/models/scrape.py` (`ScrapeScan`), `app/models/upload.py` (`UploadBatch`)
- Modify: `app/modules/jobs/service.py` (`enqueue`, HMIS child jobs near line 291)
- Modify: `app/modules/scraping/service.py:49` (`create_scan`), `app/modules/uploads/service.py:120` (`create_batch`)
- Create: `alembic/versions/b7e2d4a9c163_survey_on_jobs_scans_uploads.py` (hand-written; `revision = "b7e2d4a9c163"`, `down_revision = "a9e4c2f71d38"`)
- Test: `tests/auth/test_survey_columns.py`

**Interfaces:**
- Produces:
  - `Job.survey_id`, `ScrapeScan.survey_id`, `UploadBatch.survey_id`, each `Mapped[int | None]` (Integer, nullable, indexed)
  - `enqueue(db, job_type, source_id=None, payload=None, survey_id: int | None = None) -> Job`. The `survey_id` argument wins; otherwise it comes from `int(payload["survey_id"])` when that is a whole number; otherwise `None`.
  - `create_scan(db, url, include_files, render="auto", survey_id: int | None = None)`
  - `create_batch(db, files, survey_id: int | None = None)`
  - Migration module function `backfill(conn) -> dict[str, int]` (rows filled per table).

- [ ] **Step 1: Write the failing tests:**
  - `test_enqueue_takes_survey_from_payload`: `{"survey_id": 636}` → 636; `{"survey_id": "636"}` → 636.
  - `test_enqueue_argument_wins`: `survey_id=7` with payload 636 → 7.
  - `test_enqueue_without_survey`: → `None`.
  - `test_hmis_children_inherit_survey`: drive the crawl's child enqueue with a parent of survey 636 (reuse the HMIS crawl test helpers in `tests/`); every child's `survey_id` is 636.
  - `test_create_scan_and_batch_store_survey`.
  - `test_backfill`:
    - load the migration module with `importlib.util.spec_from_file_location`;
    - on the test database, insert jobs with `result={"request": {"survey_id": 5}}`, `{"request": {"survey_id": "x"}}` and `None`;
    - insert a `scrape_import` job with payload `{"scan_id": <scan key>, "survey_id": 5}` and an `upload_import` job with `{"upload_id": <batch key>, "survey_id": 5}`;
    - after `backfill(conn)`: the first job → 5, the others → `None`; the scan and the batch → 5; returned counts match.

- [ ] **Step 2: Run them to verify they fail**

Run: `venv/bin/python -m pytest tests/auth/test_survey_columns.py -q`
Expected: FAIL (no `survey_id` attribute / unexpected keyword).

- [ ] **Step 3: Implement the columns, `enqueue`, the child jobs, `create_scan`, `create_batch`**
  - Child jobs pass `survey_id=job.survey_id`.
  - The routers keep calling without the new argument for now; Task 5 passes the note's survey.

- [ ] **Step 4: Write the migration**
  - `upgrade()` adds the three nullable indexed columns (`op.add_column` + `op.create_index`), then calls `backfill(op.get_bind())`.
  - `backfill` works in Python, so it's the same on Postgres and SQLite:
    - select `id, job_type, result` from `jobs`;
    - set each job's `survey_id` from `result["request"]["survey_id"]` when it is a whole number;
    - map `scrape_import` payloads `scan_id → survey_id` onto `scrape_scans.external_id`, and `upload_import` payloads `upload_id → survey_id` onto `upload_batches.external_id`.
  - `downgrade()` drops the indexes and columns.
  - The module docstring says: hand-written, apply with `alembic upgrade head`.

- [ ] **Step 5: Run the tests to verify they pass, then the full suite**

Run: `venv/bin/python -m pytest tests/auth/test_survey_columns.py -q && venv/bin/python -m pytest -q -x`
Expected: all pass.

- [ ] **Step 6: Commit**

```bash
git add app/models/job.py app/models/scrape.py app/models/upload.py app/modules/jobs/service.py app/modules/scraping/service.py app/modules/uploads/service.py alembic/versions/b7e2d4a9c163_survey_on_jobs_scans_uploads.py tests/auth/test_survey_columns.py
git commit -m "feat(auth): jobs, Website searches and upload batches record their survey (migration b7e2d4a9c163)"
```

### Task 3: Who owns an object

**Files:**
- Create: `app/core/owners.py`
- Test: `tests/auth/test_owners.py`

**Interfaces:**
- Consumes: Task 2's columns.
- Produces:
  - `@dataclass(frozen=True) class Owner: found: bool; survey: int | None = None; user: str | None = None`
  - `MISSING = Owner(found=False)`
  - `KINDS: frozenset[str]`
  - `def lookup(db: Session, kind: str, key: str) -> Owner`. An unknown `kind` raises `ValueError`. A database error is **not** caught here (Task 4 decides).

Kind → how the router finds it → survey (and user):

| kind | looked up by | survey from |
|---|---|---|
| `job` | `Job.id` | `Job.survey_id` |
| `dataset` | `Dataset.id` | `Dataset.survey_id` |
| `scan` | `ScrapeScan.external_id` | `.survey_id` |
| `upload` | `UploadBatch.external_id` | `.survey_id` |
| `web_table` | `WebTable.external_id` | `.survey_id` |
| `upload_table` | `UploadTable.external_id` | `.survey_id` |
| `workflow` | `Workflow.id` | `.survey_id` |
| `run` | `WorkflowRun.id` | its workflow's `survey_id` |
| `ai_fetch` | `gemini_fetches.id` (raw SQL, as in `ai_data/store.py`) | `survey_id` |
| `kpi_request` | `KpiRequest.id` | `.survey_id` |
| `kpi_added` | the `dash_kpis` row the DELETE removes (same lookup as `kpi/suggestions.remove`) | `.survey_id` |
| `conversation` | `AgentConversation.id` | `.survey_id`, user `.user_id` |
| `action` | `AgentAction.id` | `.survey_id`, user `.user_id` |

Before writing each lookup, check that the router really uses that column. `web_table_id`, `upload_table_id`, `scan_id` and `upload_id` are external ids (`row.key`). If one differs, follow the router and correct the table here.

- [ ] **Step 1: Write the failing tests:**
  - `test_lookup_each_kind`: create one row of each kind with survey 636 (and user `"113"` for conversation/action); `lookup` returns `Owner(True, 636, …)`.
  - `test_lookup_missing`: an unknown key gives `MISSING`.
  - `test_unknown_kind_raises`.

- [ ] **Step 2: Run them to verify they fail**

Run: `venv/bin/python -m pytest tests/auth/test_owners.py -q`
Expected: FAIL (module missing).

- [ ] **Step 3: Implement `app/core/owners.py`.** One small function per kind, dispatched from a dict.

- [ ] **Step 4: Run them to verify they pass**

Run: `venv/bin/python -m pytest tests/auth/test_owners.py -q`
Expected: pass.

- [ ] **Step 5: Commit**

```bash
git add app/core/owners.py tests/auth/test_owners.py
git commit -m "feat(auth): look up which survey (and person) owns an object"
```

### Task 4: The rule engine and the request check

**Files:**
- Modify: `app/core/config.py` (four settings, Global Constraints)
- Create: `app/core/access.py`
- Test: `tests/auth/test_access.py` (a tiny FastAPI app built in the test, not the real one)

**Interfaces:**
- Consumes: `service_auth.verify`, `parse_public_keys`, `AuthError`, `Caller` (Task 1); `owners.lookup`, `Owner` (Task 3).
- Produces (in `app/core/access.py`):
  - `@dataclass(frozen=True) class Rule` with fields:
    - `kind: str` (`open|signed_in|survey|object|own|admin|list`)
    - `access: str | None = None` (`view|edit`)
    - `obj: str | None = None` (owners kind)
    - `param: str | None = None` (path parameter holding the object key)
    - `body_objects: tuple[tuple[str, str], ...] = ()` (body field → owners kind; the field holds one key or a list)
    - `query_objects: tuple[tuple[str, str], ...] = ()`
    - `admin_without_survey: bool = False`
  - Shorthands:
    - `OPEN`, `SIGNED_IN`, `ADMIN`, `LIST`
    - `view(**kw)`, `edit(**kw)` (survey rules)
    - `obj_view(kind, param)`, `obj_edit(kind, param)`
    - `own(kind=None, param=None, access=None)`
  - `@dataclass class Facts`, with fields `surveys: set[int]`, `path_object: tuple[str, str] | None`, `other_objects: list[tuple[str, str]]` (kind, key)
  - `def decide(rule: Rule, caller: Caller, facts: Facts, lookup: Callable[[str, str], Owner]) -> str | None`, returning a refusal code or `None`
  - `class AccessDenied(Exception)`, with attributes `status: int`, `code: str`, `detail: str`
  - `def access_denied_handler(request, exc: AccessDenied) -> JSONResponse` (body `{"detail", "code"}`)
  - `def make_check(rule_for: Callable[[str, str], Rule | None]) -> Callable` returns the async FastAPI dependency `check(request: Request, db: Session = Depends(get_db)) -> None`
  - `def caller_of(request: Request) -> Caller | None` (set on `request.state.caller`, also in `report` mode)

How `decide` works, in order:
1. `open` → `None`.
2. `caller.is_admin` → `None`.
3. `admin` → `admin_only`.
4. `signed_in` → `None`.
5. A `system` caller asking for `own` → `not_yours`.
6. Any survey in `facts.surveys` other than `caller.survey` → `survey_mismatch`.
7. `survey` and `list` with no survey named:
   - `admin_without_survey` → `admin_only`;
   - `list` → `survey_required`;
   - `survey` with `caller.survey is None` → `survey_required`. Otherwise the survey comes from the note.
8. `object` / `own` with `path_object`: `lookup`.
   - Not found → skip (the handler answers 404).
   - `object`: an owner survey `None` or ≠ `caller.survey` → `survey_mismatch`.
   - `own`: owner user ≠ `caller.sub` → `not_yours`; owner survey set and ≠ `caller.survey` (when the caller has one) → `survey_mismatch`.
9. Each of `facts.other_objects` found with survey ≠ `caller.survey` (or `None`) → `survey_mismatch`.
10. `rule.access == "edit"` and `caller.access != "edit"` → `edit_required`.
11. Otherwise `None`.

Statuses: `auth_*` → 401; `auth_not_configured` and `access_unavailable` → 503; every other code → 403.

What the check does:
- It reads the rule with `rule_for(request.method, request.scope["route"].path)`. A missing rule is treated as `ADMIN` (fail closed).
- Mode `off` → it returns at once. `OPEN` → it returns without reading the header.
- `enforce` with no keys → 503 `auth_not_configured`.
- It verifies the note, then gathers `Facts`:
  - `survey_id` from path params, query params, and the top-level JSON body. The body is read only when `content-type` starts with `application/json`; a non-integer is skipped, since the handler answers 422.
  - The path object from `rule.param`, and the other objects from `body_objects` / `query_objects`.
- Then it calls `decide`. If `owners.lookup` raises `SQLAlchemyError`, the code is `access_unavailable`.
- It writes one audit line with `get_logger("app.access")`:
  `access decision=<allowed|code> mode=<m> method=<M> path=<route path> sub=<…> role=<…> survey=<…> access=<…> jti=<…> via=<apache if X-Forwarded-For else local> ua=<first 40 chars>`
  It never includes the header or the token.
- It counts `auth_invalid` per caller address in memory, over a 60 s window. The 10th within the window logs one warning: `access repeated auth_invalid from <address> count=<n>`. That warning is logged once per window per address.
- `report` → it continues after a refusal. `enforce` → it raises `AccessDenied`.

- [ ] **Step 1: Write the failing tests.**
  - **`decide` tests** (no HTTP, a fake `lookup`):
    - `test_open_passes`, `test_admin_passes_everything`, `test_admin_rule_refuses_user`, `test_signed_in_passes_any_role`
    - `test_survey_mismatch_path_query_body` (three cases)
    - `test_text_survey_id_matches` (Review Focus 1: the check turns `"636"` into 636 before `decide`; tested through the tiny app)
    - `test_survey_from_note_when_none_named`, `test_survey_required_without_note_survey`
    - `test_edit_required_for_viewer`
    - `test_object_other_survey`, `test_object_without_survey_admin_only`, `test_object_missing_passes_to_handler`
    - `test_body_objects_all_must_belong` (a list holding one key from survey 5 → `survey_mismatch`)
    - `test_own_other_person_not_yours`, `test_system_cannot_own_or_admin`
    - `test_list_requires_survey`, `test_admin_without_survey`
  - **Tiny-app tests:** build `FastAPI()` with three routes and `make_check` using a dict of rules; send `notes.bearer(...)` headers; switch mode and keys by monkeypatching `settings.auth_mode` / `settings.auth_public_keys`.
    - `test_off_mode_lets_all_through`
    - `test_report_mode_passes_and_logs_refusal` (with `caplog`: line contains `decision=survey_mismatch`, and no `Bearer` or token text)
    - `test_enforce_refuses_with_code_body` (401 `auth_required` body equals `{"detail": …, "code": "auth_required"}`)
    - `test_enforce_without_keys_503`
    - `test_missing_rule_is_admin_only`
    - `test_lookup_failure_report_passes_enforce_503` (Review Focus 3: a lookup raising `OperationalError`)
    - `test_via_apache_logged` (`X-Forwarded-For` → `via=apache`)
    - `test_repeated_invalid_warns_once` (10 bad notes from one address → exactly one warning line; the 11th adds none)

- [ ] **Step 2: Run them to verify they fail**

Run: `venv/bin/python -m pytest tests/auth/test_access.py -q`
Expected: FAIL (module missing).

- [ ] **Step 3: Add the settings to `app/core/config.py`:**
  - `auth_mode: Literal["off", "report", "enforce"] = "enforce"`
  - `auth_public_keys: str = ""`
  - `auth_audience: str = "etl"`
  - `api_docs: bool = True`

  Each gets a one-line comment, in the file's existing style. Parse keys once per distinct string (`functools.lru_cache` on a helper in `access.py`).

- [ ] **Step 4: Implement `app/core/access.py`** as specified above.

- [ ] **Step 5: Run the tests to verify they pass**

Run: `venv/bin/python -m pytest tests/auth/test_access.py -q`
Expected: pass.

- [ ] **Step 6: Commit**

```bash
git add app/core/config.py app/core/access.py tests/auth/test_access.py
git commit -m "feat(auth): rule engine and request check (off/report/enforce), audit line, refusal codes"
```

### Task 5: Every endpoint gets its rule; wire the check into the app

**Files:**
- Create: `app/core/access_rules.py`
- Modify: `app/routes/__init__.py` (`api_router = APIRouter(dependencies=[Depends(make_check(rule_for))])`)
- Modify: `app/main.py`:
  - remove `CORSMiddleware`;
  - `docs_url`, `redoc_url` and `openapi_url` become `None` when `settings.api_docs` is false;
  - `app.add_exception_handler(AccessDenied, access_denied_handler)`.
- Modify: `app/modules/jobs/router.py:14` (`list_jobs`), `app/modules/datasets/router.py:15` (`list_datasets`), `app/modules/scraping/router.py:69` (`list_scans`). Each gets `survey_id: int | None = Query(None)` and filters by it when given.
- Modify: `app/modules/scraping/router.py` (`POST /scrape/scan`) and `app/modules/uploads/router.py` (`POST /uploads`) to pass `survey_id=caller.survey if caller else None` (from `access.caller_of(request)`) to `create_scan` / `create_batch` and to `enqueue`.
- Modify: `tests/conftest.py`: `os.environ["PLATFORM_AUTH_MODE"] = "off"`, with a comment that auth tests switch it on.
- Modify: `app/core/api_docs.py`: replace "There is **no authentication** yet…" with one paragraph on the note (pointing to `docs/service-auth-contract.md`).
- Test: `tests/auth/test_rules.py`

**Interfaces:**
- Consumes: Task 4's `Rule` shorthands, `make_check`, `caller_of`, `AccessDenied`, `access_denied_handler`.
- Produces:
  - `RULES: dict[tuple[str, str], Rule]`, keyed `(method, route path)` exactly as FastAPI stores them (e.g. `("POST", "/dashboards/{survey_id}/view")`)
  - `def rule_for(method: str, path: str) -> Rule | None`

Encode spec §8 row by row (117 routes plus `/health`). Exact object rules:
- **Reports:** `/dashboard-report/reports/{job_id}…` → `obj_view("job", "job_id")`.
- **Jobs and datasets:** `/jobs/{job_id}` → `obj_view("job", "job_id")`; `/datasets/{dataset_id}`, `/rows` → `obj_view("dataset", "dataset_id")`; `POST /exports/csv` → find the field holding the dataset in its body and use `view(body_objects=(("<field>", "dataset"),))`.
- **Website searches:**
  - `/scrape/scans/{scan_id}…` → `obj_view` / `obj_edit("scan", "scan_id")`;
  - `POST /scrape/scan` → `edit()`;
  - `POST /scrape/scans/{scan_id}/import` → `obj_edit("scan", "scan_id")` (its body `survey_id` is checked automatically).
- **Uploads:** `/uploads/{upload_id}…` → `obj_view` / `obj_edit("upload", "upload_id")`; `POST /uploads` → `edit()`.
- **Warehouse:**
  - `PATCH /warehouse/web/tables/{web_table_id}` → `obj_edit("web_table", "web_table_id")`, upload likewise;
  - `GET /warehouse/{connector}`, `/rows`, `/quality`, `/web/tables`, `/web/state-values`, `/upload/tables` → `LIST`;
  - `POST /warehouse/{connector}/clean|master|export|rebuild` → `edit(admin_without_survey=True)`.
  - Read the warehouse handlers: if `table=` isn't filtered by `survey_id`, add `query_objects=(("table", "web_table"),)` (or `upload_table` for the upload connector, by a second rule keyed on the literal `/warehouse/upload/...` path if present).
- **Merge:** `POST /datasets/merge` → `edit(body_objects=(("dataset_ids", "dataset"), ("web_tables", "web_table"), ("upload_tables", "upload_table")))`. Same for `/datasets/merge/clean` if its body has those fields.
- **AI fetches:** `/ai-data/fetches/{fetch_id}…` → `obj_view` / `obj_edit("ai_fetch", "fetch_id")`; `GET /ai-data/fetches` → `LIST`.
- **KPIs:** `/kpi/{kpi_id}`, `/kpi/{kpi_id}/export/pdf` → `obj_view("kpi_request", "kpi_id")`; `DELETE /kpi/added/{kpi_id}` → `obj_edit("kpi_added", "kpi_id")`.
- **Auto refresh:** `/workflows/{workflow_id}…` → `obj_view` / `obj_edit("workflow", "workflow_id")`; `/workflows/runs/{run_id}…` → `obj_view("run", "run_id")`; `GET /workflows` → `LIST`.
- **Nima:**
  - `GET /agent/conversations` → `own()`;
  - `GET /agent/conversations/{conversation_id}` → `own("conversation", "conversation_id")`;
  - `POST /agent/chat` → `view()`;
  - approve/reject → `own("action", "action_id", access="edit")`;
  - `POST /agent/index` → `ADMIN`.
- **Admin-only:** `GET /dashboard-report/translations`, `PATCH …/{translation_id}` → `ADMIN`. `POST /sources`, `/sources/seed`, `/sources/run-all`, `/sources/{source_id}/run` → `ADMIN`.
- **Open:** `/health`, `GET /dashboards/maps/{name}.geojson`, `GET /dashboard-report/designs`, `GET /dashboard-report/designs/{key}/{which}.png`.

Where the code contradicts a §8 row, follow the row's intent and correct §8 in the spec in the same commit.

- [ ] **Step 1: Write the failing tests** in `tests/auth/test_rules.py`. The real app runs with `monkeypatch.setattr(settings, "auth_mode", "enforce")` and `auth_public_keys = notes.KEYS_SETTING`.
  - `test_every_route_has_a_rule`: every `APIRoute` in `app.main.app.routes`, for each method, is in `RULES`. The failure message lists the missing pairs.
  - `test_no_stale_rules`: every `RULES` key matches a real route.
  - **Open and signed-in:** `test_open_routes_need_no_note` (`GET /health` → 200; `GET /dashboards/maps/in-states.geojson` → not 401); `test_signed_in_route` (`GET /connectors` with a no-survey note → 200, without a note → 401).
  - **Survey rules:**
    - `test_dashboard_view_other_survey` (note survey 636, `POST /dashboards/5/view` → 403 `survey_mismatch`);
    - `test_viewer_cannot_patch_config` (`PATCH /dashboards/636/config` with access view → 403 `edit_required`);
    - `test_text_survey_id_matches` (`GET /dashboard-report/options?survey_id=636` passes the check: not 401/403).
  - **Object rules:**
    - `test_job_of_other_survey` (a job with survey 5; `GET /jobs/{id}` with note 636 → 403);
    - `test_jobs_list_needs_survey` (`GET /jobs` → 403 `survey_required`; `GET /jobs?survey_id=636` → 200 and only survey 636's jobs);
    - `test_scan_records_note_survey` (`POST /scrape/scan` with note 636 → the created scan's `survey_id == 636`; stub the scan job as the existing scraping router tests do);
    - `test_merge_body_dataset_other_survey` (`dataset_ids=[<survey 5 dataset>]` → 403).
  - **Admin:** `test_sources_seed_admin_only` (user → 403 `admin_only`; admin → passes the check).
  - **Uploads:** `test_multipart_upload_passes_in_enforce` (Review Focus 2: `POST /uploads/{id}/files/{fid}/local` with a multipart file, under a note owning that batch → not 401/403/500, and the file is received).
  - **Docs:** `test_docs_off_when_setting_false`. With `settings.api_docs = False`, `importlib.reload(app.main)`; `/docs` and `/openapi.json` → 404. Reload again with `True` in the test's teardown.
  - `test_cors_header_absent` (`GET /health` with `Origin: https://evil.example` → no `access-control-allow-origin` header).

- [ ] **Step 2: Run them to verify they fail**

Run: `venv/bin/python -m pytest tests/auth/test_rules.py -q`
Expected: FAIL (module missing).

- [ ] **Step 3: Implement `app/core/access_rules.py`**, the router dependency, the `main.py` changes, the three list filters, the scan/upload survey wiring, the conftest line and the `api_docs.py` text.

- [ ] **Step 4: Run the new tests, then the full suite** (every existing test runs with mode `off`)

Run: `venv/bin/python -m pytest tests/auth -q && venv/bin/python -m pytest -q`
Expected: all pass. Fix any existing test that relied on CORS.

- [ ] **Step 5: Commit**

```bash
git add app/core/access_rules.py app/routes/__init__.py app/main.py app/core/api_docs.py app/modules/jobs/router.py app/modules/datasets/router.py app/modules/scraping/router.py app/modules/uploads/router.py tests/conftest.py tests/auth/test_rules.py docs/superpowers/specs/2026-12-16-service-authentication-design.md
git commit -m "feat(auth): a rule for every endpoint, the check on every call, docs switch, no CORS"
```

### Task 6: Nima takes the person from the note, and keeps their history

**Files:**
- Create: `app/modules/agent/identity.py`
- Modify: `app/modules/agent/router.py`: `UserParam` becomes optional; add `_person(request, user_id, db) -> str` and use it in `chat`, `list_conversations`, `get_conversation`, `_decide`, `reindex`
- Test: `tests/agent/test_identity.py`

**Interfaces:**
- Consumes: `access.caller_of` (Task 4).
- Produces:
  - `identity.adopt(db: Session, old: str, new: str, partner_id: int | None) -> int`. It moves `agent_conversations.user_id` and `agent_actions.user_id` from `old` to `new` for that partner, commits, logs `nima user adopted old=<old> new=<new> rows=<n>` via `get_logger`, and returns the rows moved. It's idempotent: 0 the second time.
  - `_person`:
    - with a caller, the result is `caller.sub`. If `user_id` is also given and differs, it calls `identity.adopt(db, user_id, caller.sub, PARTNER)` first.
    - without a caller (mode `off`), the result is `user_id`, or 400 `"user_id is required"` when it's missing.

- [ ] **Step 1: Write the failing tests:**
  - `test_adopt_moves_rows_once`: two conversations and one action under `"lokesh.sa"` → `adopt(..., "113")` returns 3, then 0.
  - `test_chat_uses_note_person` (mode enforce, note sub `"113"`, `FakeLlm` as the agent tests use): the stored conversation's `user_id == "113"`, even with `?user_id=someone`.
  - `test_old_history_follows_person`: a conversation under `"lokesh.sa"`; call `GET /agent/conversations?user_id=lokesh.sa&survey_id=636` with note sub `"113"` → it's listed, and its row now says `"113"`.
  - `test_limits_count_note_person`: 100 questions stored for `"113"` → `POST /agent/chat` → 429 even with `?user_id=other`.
  - `test_approve_other_persons_action` → 403 `not_yours`. `test_viewer_cannot_approve` → 403 `edit_required`.
  - `test_off_mode_still_takes_user_id` (existing behaviour) and `test_off_mode_without_user_id_400`.

- [ ] **Step 2: Run them to verify they fail**

Run: `venv/bin/python -m pytest tests/agent/test_identity.py -q`
Expected: FAIL.

- [ ] **Step 3: Implement `identity.adopt` and `_person`; update the five routes**
  - Route signatures add `request: Request`.
  - The docstrings say `user_id` is only read while Laravel moves to notes.

- [ ] **Step 4: Run the tests to verify they pass, then the agent suite**

Run: `venv/bin/python -m pytest tests/agent -q`
Expected: all pass.

- [ ] **Step 5: Commit**

```bash
git add app/modules/agent/identity.py app/modules/agent/router.py tests/agent/test_identity.py
git commit -m "feat(agent): Nima takes the person from the note and moves their old chats to it"
```

### Task 7: The district-id fix script merges by itself

**Files:**
- Modify: `scripts/fix_district_ids.py` (`remerge`, the `--server` option, the docstring's step 3)
- Modify: `tests/test_fix_district_ids.py`

**Interfaces:**
- Consumes: `app.modules.jobs.service._run(job_id)`, `Job` (with Task 2's `survey_id`).
- Produces: `remerge(requests: dict[int, dict]) -> list[str]`.
  - For each survey: create `Job(job_type="merge", result={"request": req}, survey_id=sid)`, commit, call `_run(job.id)` in this process.
  - Report `"<sid>: <status>"`.
  - `--server` is removed. The docstring says the merges run inside the script, so the server's login check doesn't apply.

- [ ] **Step 1: Write the failing test.** `test_remerge_runs_in_process`: monkeypatch `jobs.service._run` to record ids and set the job `succeeded`; `remerge({5: {...}})` returns `["5: succeeded"]`, and the job row has `survey_id == 5`.

- [ ] **Step 2: Run it to verify it fails**

Run: `venv/bin/python -m pytest tests/test_fix_district_ids.py -q`
Expected: FAIL (`remerge()` signature).

- [ ] **Step 3: Implement it.** Remove the `urllib` HTTP call.

- [ ] **Step 4: Run it to verify it passes**

Run: `venv/bin/python -m pytest tests/test_fix_district_ids.py -q`
Expected: pass.

- [ ] **Step 5: Commit**

```bash
git add scripts/fix_district_ids.py tests/test_fix_district_ids.py
git commit -m "chore(scripts): fix_district_ids merges in its own process (no HTTP, no note needed)"
```

### Task 8: Guides, settings example and CLAUDE.md

**Files:**
- Modify: `docs/frontend-guide.md` and `docs/dashboard-frontend-guide.md`. Each gets an "Authentication" section:
  - every call goes through Laravel's one service client with `Authorization: Bearer <note>`, to the local address;
  - the 401/403/503 codes and what to show (a 401/503 is a setup fault, never shown raw; a 403 means "You don't have access to this survey");
  - `user_id` on Nima calls is only read during the switch-over;
  - `/jobs`, `/datasets`, `/scrape/scans` now take `survey_id`;
  - pointer to `docs/service-auth-contract.md`.

  Remove "No login, no partner" / "No login: anyone who can…" lines.
- Modify: `.env.example`: `PLATFORM_AUTH_MODE=off` for local development, with comments that the server uses `report` then `enforce`. Also `PLATFORM_AUTH_PUBLIC_KEYS=`, `PLATFORM_AUTH_AUDIENCE=etl`, and `PLATFORM_API_DOCS=false` on the server.
- Modify: `CLAUDE.md`. Add an "Authentication" section:
  - the module split;
  - the modes and their defaults (default `enforce`; local `.env` needs `off`);
  - the rules table and route walk test ("a new endpoint needs a `RULES` entry");
  - Nima's person;
  - migration `b7e2d4a9c163`;
  - the spec path.

  Correct the lines saying no endpoint checks the caller ("no auth").

- [ ] **Step 1: Write the sections.** Every claim must match the code from Tasks 1–7: codes, setting names, and the three list endpoints.

- [ ] **Step 2: Verify**

Run: `venv/bin/python -m pytest -q && grep -n "no authentication\|No login" docs/frontend-guide.md docs/dashboard-frontend-guide.md app/core/api_docs.py CLAUDE.md`
Expected: the suite passes; the grep finds nothing (or only historical notes that are clearly dated).

- [ ] **Step 3: Commit**

```bash
git add docs/frontend-guide.md docs/dashboard-frontend-guide.md .env.example CLAUDE.md
git commit -m "docs: authentication for the Laravel team, settings example, CLAUDE.md"
```

### After the plan (tell the user; not code)

- **Apply the migration:** `alembic upgrade head` (file `alembic/versions/b7e2d4a9c163_survey_on_jobs_scans_uploads.py`). Until it's applied, object checks answer `access_unavailable`: they're logged in `report` mode, and enforce answers 503.
- **Local `.env`:** add `PLATFORM_AUTH_MODE=off`, or the local server refuses every call (the default is `enforce`).
- **Server rollout:** spec §11. Set `report` first, and send the Laravel team `docs/service-auth-contract.md`. Then wait a week of clean logs, close `/etl` in Apache, and switch to `enforce`. Removing Nima's `user_id` parameter (§11 step 6) is a later change.
