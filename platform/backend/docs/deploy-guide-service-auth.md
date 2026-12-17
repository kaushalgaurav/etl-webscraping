# Deployment guide: the login check (and everything it sits on) to `main` and the server

Date: 2026-12-16. Audience: whoever builds the release and runs the server. The portal team's
part is `docs/frontend-guide.md` §11 and `docs/service-auth-contract.md`.

The login check (signed notes from Laravel, spec
`docs/superpowers/specs/2026-12-16-service-authentication-design.md`) was built on top of work that
is **not on `main` yet**. So this release carries all of it. Nothing here is optional: the login
check's rules cover the upload and forecast endpoints, and its migration sits at the end of their
migration chain.

## 1. What this release contains

`main` today ends at PR #7 (`release/prod-09-dec-2026`, 2026-12-09); its newest migration is
`a1476127a2c0` (dash_kpis). The release adds 77 commits, plus your uncommitted work (§2):

| Area | What people see | Migration |
|---|---|---|
| Merged tables as a figures bundle | no 1,600-column limit; every screen reads only its survey's figures | `d7a3c51e9f20` (moves the data) |
| File uploads | Fetch Data → Uploads: several files straight to S3, review, Save, Clean, merge | `e0c701367a2e` |
| Save without forms, years as written | one-line Save from the server's proposals; part years ("2024 (till April)") | `b4d82f6e1a93` |
| Predictive estimates | Dashboard and PDF "Looking ahead" (chronos-3-mini) | `f3a91c7e2d54` |
| Part years in Auto refresh history | long period names fit | `a9e4c2f71d38` (**uncommitted today**, §2) |
| Login check | every call needs Laravel's signed note | `b7e2d4a9c163` |
| Also | Sambodhi logo on report covers, Nima fixes, central logging | none |

Not in the release: the local test portal (`/ui`: 9 commits marked "(test_main only)").

## 2. Before you start (on your machine)

1. **Commit the uncommitted work.** About 62 files are modified on `feat/predictive-estimates` /
   `feat/service-auth`, including the migration `alembic/versions/a9e4c2f71d38_widen_metric_snapshots_period.py`
   (untracked). The login check's migration `b7e2d4a9c163` builds on it: **without it, no
   checkout can run `alembic upgrade head`**. Commit it **on `feat/service-auth`**, where the
   working tree already holds both (switching to `feat/predictive-estimates` first is refused:
   seven of these files also changed on the login branch):
   ```bash
   git checkout feat/service-auth
   git status                                  # read it first
   git add -A platform/backend/app platform/backend/tests platform/backend/alembic \
           platform/backend/docs platform/backend/scripts platform/backend/pytest.ini \
           platform/backend/CLAUDE.md
   git commit -m "…"                           # your message
   ```
   Leave out scratch files (`context*.md`, `query-trial*.json`, `data/`, `.playwright-mcp/`,
   `.DS_Store`, `test_access.py`, `scraping_apis_details.txt`, `Sambodhi_Summary_Report_HTML/`).
   `feat/predictive-estimates` is then simply behind `feat/service-auth`; release from the latter.
2. **The suite must be green** on `feat/service-auth`:
   ```bash
   cd platform/backend && venv/bin/python -m pytest -q
   ```
   Today one test fails in the uncommitted Save-without-forms work
   (`tests/e2e/test_save_without_forms.py::test_a_table_that_is_not_about_places_is_marked_skip_and_never_merges`);
   fix it before releasing. `tests/auth/test_survey_columns.py::test_one_migration_head` must pass:
   it fails exactly when the migration chain is broken.

## 3. Build the release branch from `main`

Same pattern as `release/prod-09-dec-2026`: a branch from `main`, with every commit except the
test portal's cherry-picked in order. (Checked on 2026-12-16 in a throwaway copy: 77 commits
apply; the only stop is the one below; the result equals `feat/service-auth` minus the 6 test
portal files.)

```bash
git fetch origin
git checkout -b release/prod-<dd>-dec-2026 origin/main
git log --reverse --format=%H origin/main..feat/service-auth \
    --invert-grep --grep="test_main only" > /tmp/release-commits.txt
wc -l /tmp/release-commits.txt          # 79+ : 77 checked on 2026-12-16, plus this guide's and §2's commits
git cherry-pick -x $(cat /tmp/release-commits.txt)
```

**One expected stop:** commit `60d41a36` ("feat(forecast): no estimates for years already past…")
also edits the test portal's `app/static/ui/app.js`, which isn't on `main`. Answer:

```bash
git rm platform/backend/app/static/ui/app.js
git cherry-pick --continue
```

Any other stop is unexpected: `git cherry-pick --abort`, find out why, start again.

Then check:
```bash
git ls-tree -r --name-only HEAD | grep -E "static/ui|local_ui|main_local"   # must print nothing
cd platform/backend && venv/bin/python -m pytest -q                         # must be green
venv/bin/python -c "from alembic.config import Config; from alembic.script import ScriptDirectory as S; \
c=Config('alembic.ini'); c.set_main_option('script_location','alembic'); print(S.from_config(c).get_heads())"
# must print ['b7e2d4a9c163']
```

Push the branch, open the pull request to `main`, merge it. (`test_local_ui.py` doesn't exist on
the release, so it isn't run there.)

## 4. Deploy to the server, in watch-only mode

Everything keeps working in this step: the backend checks notes but refuses nothing.

### 4.1 Back up and stop
```bash
pg_dump -Fc -f ~/platform-before-auth-$(date +%F).dump <database>    # the ETL Postgres
```
**Stop the backend** (uvicorn and its job workers) before the migrations: `d7a3c51e9f20` renames
and rebuilds `dashboard_master` / `dashboard_state` and holds a lock until it ends.

### 4.2 Code and packages
```bash
cd <repo> && git checkout main && git pull
cd platform/backend
venv/bin/pip install -r requirements.txt          # new: PyJWT[crypto]
venv/bin/python -m playwright install chromium    # only if Chromium was never installed
```

**Predictive estimates (once per machine; optional: without it "Looking ahead" says estimates
are unavailable and nothing else is affected):**
```bash
python3.12 -m venv venv-forecast
venv-forecast/bin/pip install -r requirements-forecast.txt
venv-forecast/bin/python scripts/forecast_setup.py     # downloads the model into data/models/ (once)
```
Then `PLATFORM_FORECAST_PYTHON=<absolute path>/venv-forecast/bin/python` in `.env` (§4.4).

### 4.3 Migrations (**you apply them**; read each file first)
```bash
venv/bin/alembic current        # expect a1476127a2c0; if older, upgrade head also applies main's earlier ones
venv/bin/alembic upgrade head
venv/bin/alembic current        # expect b7e2d4a9c163 (head)
```
In order:

| Revision | Does | Notes |
|---|---|---|
| `d7a3c51e9f20` | moves merged data into the figures bundle, survey by survey, and checks each | the slow one; any mismatch rolls everything back; rows without a survey are kept in `<table>_unsurveyed` |
| `e0c701367a2e` | upload tables, `clean_scores.upload_table_id` | new tables only |
| `b4d82f6e1a93` | widens Website/upload `year` to 40 characters | |
| `f3a91c7e2d54` | forecast tables | new tables only |
| `a9e4c2f71d38` | widens `metric_snapshots.period` to 64 | |
| `b7e2d4a9c163` | `survey_id` on `jobs`, `scrape_scans`, `upload_batches`, filled from saved requests | **the new code won't start before this one**: the startup job reaper reads `jobs.survey_id` |

### 4.4 Settings (`platform/backend/.env`)
New since `main` (see `.env.example`):

```ini
# Login check: watch-only for now
PLATFORM_AUTH_MODE=report
PLATFORM_AUTH_PUBLIC_KEYS=<from §4.5>
PLATFORM_API_DOCS=false            # hide /etl/docs and /etl/openapi.json

# Uploads (defaults shown; files go to the reports' bucket under this prefix)
# PLATFORM_UPLOADS_S3_PREFIX=nimbli-uploads/

# Predictive estimates
PLATFORM_FORECAST_PYTHON=<absolute path>/venv-forecast/bin/python
# PLATFORM_FORECAST_ENABLED=true

# PLATFORM_LOG_LEVEL=INFO
```
Never set `PLATFORM_AUTH_MODE=off` on the server. Unset means `enforce`.

**S3 bucket, once, before uploads are switched on.** Checked on 2026-12-17 (`surveypoint-images`):
CORS allowed only `GET`/`HEAD`, and anyone could list the bucket and open any file in it without
logging in. Both need changing. Note down the current settings first, so they can be put back.

*1. CORS: let the portal's page send files.* Saving CORS **replaces every rule already there**, so
keep the first rule (it is the one in place today) and add the second:
```json
[ { "AllowedOrigins": ["*"], "AllowedMethods": ["GET", "HEAD"], "AllowedHeaders": ["*"] },
  { "AllowedOrigins": ["https://research.nimbli.ai"], "AllowedMethods": ["POST"],
    "AllowedHeaders": ["*"], "MaxAgeSeconds": 3000 } ]
```

*2. Make uploads and reports private.* The bucket policy today has only the first statement below
(everything is public). Saving a policy also replaces the old one, so save both; put the AWS account's
12-digit number in place of `<ACCOUNT_ID>` (the account `AWS_ACCESS_KEY_ID` belongs to):
```json
{ "Version": "2012-10-17",
  "Statement": [
    { "Sid": "PublicReadGetObject", "Effect": "Allow", "Principal": "*",
      "Action": "s3:GetObject", "Resource": "arn:aws:s3:::surveypoint-images/*" },
    { "Sid": "NimbliFilesNeedASignedLink", "Effect": "Deny", "Principal": "*",
      "Action": "s3:GetObject",
      "Resource": [ "arn:aws:s3:::surveypoint-images/nimbli-uploads/*",
                    "arn:aws:s3:::surveypoint-images/nimbli-reports/*" ],
      "Condition": { "StringNotEquals": { "aws:PrincipalAccount": "<ACCOUNT_ID>" } } } ] }
```
Our own calls and signed links are made with that account's key, so they keep working. A wrong account
number blocks them too: run the checks below straight away. If `PLATFORM_UPLOADS_S3_PREFIX` or
`PLATFORM_REPORTS_S3_PREFIX` is changed, change the folders here as well. The rest of the bucket
stays public because the portal may show pictures from it; ask the portal team before closing more.
A separate private bucket for uploads and reports is the cleaner long-term answer.

*3. Stop public listing of the whole bucket.* The policy above doesn't grant listing, so it most
likely comes from the bucket's access control list: S3 → the bucket → Permissions → Access control
list → Everyone (public access) → untick **List** (and anything else ticked for Everyone).

*Check, from any computer, without keys:*
```bash
B=https://surveypoint-images.s3.ap-south-1.amazonaws.com
curl -s -o /dev/null -w "%{http_code}\n" "$B/?list-type=2&max-keys=1"          # 403 (was 200)
curl -s -o /dev/null -w "%{http_code}\n" "$B/<key of an uploaded file>"         # 403 (was 200)
curl -s -o /dev/null -w "%{http_code}\n" -X OPTIONS "$B/" \
  -H "Origin: https://research.nimbli.ai" -H "Access-Control-Request-Method: POST"   # 200 (was 403)
```
Then in the portal: download a report, open the report design pictures, upload one small file and use
**open original**. All four must work.

### 4.5 The signing keys
On the server:
```bash
venv/bin/python scripts/make_service_keys.py --kid etl-2026-12
```
It prints three lines and writes nothing:
- `PLATFORM_AUTH_PUBLIC_KEYS=etl-2026-12:…` → into the backend's `.env` (§4.4);
- `LARAVEL_PRIVATE_KEY=…` → **to the Laravel team only**, through a channel that isn't chat or
  email (a file on the server only Laravel's user can read, `chmod 600`, or your secrets store);
- `KID=etl-2026-12` → to the Laravel team (it goes in every note's header).

Never use the key pair printed in `docs/service-auth-contract.md`: it is public, and the server
ignores it.

### 4.6 Start and check
Start the backend as before. In its log:
- `access PLATFORM_AUTH_PUBLIC_KEYS is empty…` → the key is missing from `.env` (fix, restart);
- one line per call: `access decision=<allowed|code> mode=report method=… path=… sub=… …`.

From outside the server:
```bash
curl -s -o /dev/null -w "%{http_code}\n" https://research.nimbli.ai/etl/health   # 200
curl -s -o /dev/null -w "%{http_code}\n" https://research.nimbli.ai/etl/docs     # 404
```
In the portal, open a survey's Dashboard, Fetched Data and Nima: all must work as before (watch-only).
Until Laravel sends notes, the log shows `decision=auth_required` for every call: expected.

## 5. Laravel starts sending notes (portal team)

They follow `docs/frontend-guide.md` §11 with the private key and kid from §4.5. When it's live,
watch the backend log for **a full working week**. What would be refused:
```bash
grep "access decision=" <backend log> | grep -v "decision=allowed" \
  | sed -E 's/.*decision=([a-z_]+).*method=([A-Z]+) path=([^ ]+).*via=([a-z]+).*/\1 \2 \3 \4/' \
  | sort | uniq -c | sort -rn
```

| You see | Means | Who fixes |
|---|---|---|
| `auth_required … via=local` | a Laravel route calling without a note | portal |
| `auth_required … via=apache` | something calling our public address (a browser page, an old script) | portal / whoever owns the caller |
| `survey_mismatch`, `survey_required` | a route sending a different survey than the note's, or none | portal |
| `auth_invalid` | wrong key, wrong `aud`/`iss`, bad claims | portal (check against the contract file) |
| `auth_expired` | clocks apart, or a note reused after its minute | server time (NTP) / portal |
| `access_unavailable` | an owner lookup failed (should not happen after §4.3) | backend |
| `edit_required`, `admin_only`, `not_yours` | a person trying what their access doesn't allow | nobody: the check working |

Go on only when the first five rows are empty for a week.

## 6. Close the door

One change window, all three together:
1. **Backend listens on the server only:** start uvicorn with `--host 127.0.0.1 --port <port>`.
2. **Apache stops publishing `/etl`:** remove the `ProxyPass /etl …` / `ProxyPassReverse` lines
   (or wrap the location in `Require local`), then `apachectl configtest && apachectl graceful`.
3. **Laravel's backend address becomes `http://127.0.0.1:<port>`** (their `.env`), cache cleared.

Check from outside: `curl -s -o /dev/null -w "%{http_code}\n" https://research.nimbli.ai/etl/health`
→ 404 (or 403). In the portal: Dashboard, Fetch, Merge, Reports, Nima still work.

Databases too: Postgres (and MySQL) must listen only on the server itself or the server's
security group; check `listen_addresses` / `bind-address` and the EC2 security group.

## 7. Enforce
```ini
PLATFORM_AUTH_MODE=enforce
```
Restart. Check: a call without a note is refused, from the server itself:
```bash
curl -s http://127.0.0.1:<port>/connectors            # {"detail": "…", "code": "auth_required"} (401)
curl -s http://127.0.0.1:<port>/health                # {"status": "ok"}
```
Then the portal once more (Dashboard, Fetch, Merge, Reports, Nima, a shared report link).

## 8. If something goes wrong

| Problem | Do |
|---|---|
| Portal calls refused after enforce | `PLATFORM_AUTH_MODE=report`, restart (no deploy). Read the log (§5), fix, enforce again |
| Server won't start: `no such column: jobs.survey_id` | §4.3 wasn't applied: `alembic upgrade head` |
| Every call 503 `auth_not_configured` | `PLATFORM_AUTH_PUBLIC_KEYS` empty or wrong format (`kid:base64`) |
| Laravel's private key may have leaked | new pair (§4.5) with a new kid; put **both** public keys in `.env` (`old:…,new:…`), switch Laravel, remove the old one 10 minutes later |
| Need the whole release out | prefer restoring the §4.1 dump, then redeploy the previous `main` commit. `alembic downgrade a1476127a2c0` also works but **loses data made since**: it drops the upload and forecast tables, refuses while a part year longer than 9 characters is stored, and rebuilds the wide merged tables |

## 9. Known limits (not blockers)
- Surveypointmaster is unchanged: it is still public at `/surveypointmaster` with its fixed keys
  (spec §9 is its plan).
- Nima's `?user_id=` stays readable until the portal has switched; removing it is a later change.
- Upload links the browser follows and report Share must go through portal routes (§11.5 of the
  frontend guide) before §6.
- Smaller items left from the reviews are listed in the spec's history and the branch's commit
  messages.

## 10. Checklist
- [ ] §2 uncommitted work committed, `feat/service-auth` rebased, suite green, one migration head
- [ ] §3 release branch built, no test portal files, suite green, PR merged to `main`
- [ ] §4.1 database dumped, backend stopped
- [ ] §4.2 code pulled, `pip install -r requirements.txt`, forecast environment (optional)
- [ ] §4.3 `alembic upgrade head` → `b7e2d4a9c163`
- [ ] §4.4 `.env`: `PLATFORM_AUTH_MODE=report`, keys, `PLATFORM_API_DOCS=false`, forecast path
- [ ] §4.4 S3 bucket: CORS has both rules, uploads and reports private, public listing off, checks pass
- [ ] §4.5 key pair made, private key handed to Laravel safely
- [ ] §4.6 started; `/etl/health` 200, `/etl/docs` 404; portal works
- [ ] §5 Laravel sends notes; a clean week of logs
- [ ] §6 uvicorn on 127.0.0.1, Apache `/etl` removed, Laravel on the local address, databases private
- [ ] §7 `PLATFORM_AUTH_MODE=enforce`; refusal and portal checks
