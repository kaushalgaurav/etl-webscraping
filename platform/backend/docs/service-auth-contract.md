# Signed notes from the portal: the contract (for the Laravel team)

Every call the portal (Laravel) makes to the ETL backend must carry a **signed note** saying who is
asking and for which survey. The backend checks the note and refuses everything else.
Design and reasons: `docs/superpowers/specs/2026-12-16-service-authentication-design.md`.

```
Browser ──login cookie──▶ Laravel ──Authorization: Bearer <note>──▶ ETL backend (127.0.0.1)
                          checks the person and their access         checks the note and the survey
                          to the survey, then signs the note
```

## 1. The header

`Authorization: Bearer <note>` on **every** call. Nothing else (no `user_id`, no key header) is
trusted for identity.

## 2. The note

A JWT signed with **EdDSA (Ed25519)**. Header: `{"alg": "EdDSA", "kid": "<key name>"}`
(`typ` may be present). Any other algorithm is refused.

| Claim | Value | Notes |
|---|---|---|
| `iss` | `"nimbli-portal"` | exactly |
| `aud` | `"etl"` | a note for another service is refused |
| `sub` | MYSQL-A `users.id` as a string, e.g. `"113"` | the person; `"system:<task>"` for Laravel's background tasks |
| `role` | `"user"`, `"admin"` or `"system"` | `admin` = the super admin (`users.type = 1` today); `system` = a background task acting for one survey |
| `survey` | MYSQL-A `survey.id` (a number) or `null` | the survey this call is about; `null` only for calls about no survey |
| `access` | `"view"`, `"edit"` or `null` | what the person may do on `survey`; `null` exactly when `survey` is `null` |
| `partner` | `null` | reserved for white-label (optional claim) |
| `legacy_user` | the `user_id` the portal used to send Nima (the person's old user name), or absent | optional; send it on Nima calls during the switch-over so the person's old chats move to `sub` once. Build it from the logged-in session, never from the browser |
| `iat`, `exp` | Unix seconds | `exp − iat` at most **120**; use 60. 30 s clock leeway |
| `jti` | a fresh random id (UUID) per note | appears in both sides' logs to trace one call |

No names, emails or other personal details in the note. A `system` note always names its survey.
The same note may be reused for several calls within its minute.

## 3. Keys

- Make a pair on the server: `venv/bin/python scripts/make_service_keys.py --kid etl-2026-12`.
  It prints:
  - `PLATFORM_AUTH_PUBLIC_KEYS=<kid>:<base64 raw 32-byte public key>` → the backend's `.env`;
  - `LARAVEL_PRIVATE_KEY=<base64 64-byte secret (seed + public key)>` → **Laravel only**;
  - `KID=<kid>` → Laravel puts it in every note's header.
- Keep the private key in a file only Laravel's user can read (`chmod 600`, outside the web root).
  Never log it, never commit it.
- Rotation: new pair with a new kid; the backend gets both public keys
  (`PLATFORM_AUTH_PUBLIC_KEYS=old:…,new:…`); Laravel switches to the new private key; remove the
  old public key 10 minutes later.

Signing in PHP (`firebase/php-jwt` 6.x, needs PHP's `sodium` extension):

```php
use Firebase\JWT\JWT;

$now = time();
$claims = [
    'iss' => 'nimbli-portal', 'aud' => 'etl',
    'sub' => (string) $user->id, 'role' => $user->type == 1 ? 'admin' : 'user',
    'survey' => $survey?->id, 'access' => $survey ? $access : null,   // 'view' | 'edit'
    'iat' => $now, 'exp' => $now + 60, 'jti' => (string) Str::uuid(),
];
$note = JWT::encode($claims, config('services.etl.private_key'), 'EdDSA', config('services.etl.kid'));
Http::withToken($note)->post('http://127.0.0.1:8000/dashboards/636/view', $body);
```

## 4. Laravel's part

1. **One note maker** that first runs Nimbli's own survey rule (owner, assigned user, shared
   workspace, admin…). If the person may not open the survey, **no note is made** (403 in the
   portal). It sets `access` (`view` / `edit`) from the same rule.
2. **One way of calling the backend** (e.g. `Http::etl()`): always attaches a fresh note, always
   uses the local address `http://127.0.0.1:<port>`. Every `/etl-ingest/...` route uses it.
3. Each route passes **the survey it is about**: the same number it puts in the address or body.
   Routes about no survey (design list, connectors, Census place search) pass `null`.
4. Background tasks use `role: "system"`, `sub: "system:<task name>"` and their survey.
5. Never log a note, never send it to the browser.

## 5. Answers when refused

JSON `{"detail": "<plain sentence>", "code": "<code>"}`:

| Status | `code` | Meaning | What the portal does |
|---|---|---|---|
| 401 | `auth_required` | no note | setup fault: log it, show a generic error |
| 401 | `auth_invalid` | bad signature, wrong `aud`/`iss`/algorithm, unknown key, bad claims | setup fault |
| 401 | `auth_expired` | note too old (clock or reuse past its minute) | make a fresh note and retry once |
| 403 | `survey_mismatch` | the survey (or an object of it) in the call is not the note's survey | the route passed the wrong survey |
| 403 | `survey_required` | the call needs a survey and the note has none | pass the survey |
| 403 | `edit_required` | the person has view access only | "You can view this survey but not change it." |
| 403 | `admin_only` | admin endpoint | "Only an administrator can do this." |
| 403 | `not_yours` | another person's chat or proposal | "This belongs to someone else." |
| 503 | `auth_not_configured` | the backend has no public key set | setup fault |
| 503 | `access_unavailable` | the backend couldn't check who owns an object | retry later; tell the backend team |

## 6. Test vector (TEST ONLY: never use these keys in production)

Use it to check that your notes decode on our side. The same values are in
`tests/auth/contract_vector.json`; our tests decode this note on every run.

- kid: `test-contract`
- public key: `zf3SvRLvKr8xuWuY74QI5vKRy7B2iolkwVaxg8shu9I=`
- Laravel secret (test only: for re-checking this note; **a server ignores this key pair**, so make a
  separate pair with `scripts/make_service_keys.py` for a test server):
  `semOfI5hMz1rOqVAydakZfAup7hzlivFSa0SnhkBuvjN/dK9Eu8qvzG5a5jvhAjm8pHLsHaKiWTBVrGDyyG70g==`
- "now" for checking it: `1797000000`
- note:

```
eyJhbGciOiJFZERTQSIsImtpZCI6InRlc3QtY29udHJhY3QiLCJ0eXAiOiJKV1QifQ.eyJpc3MiOiJuaW1ibGktcG9ydGFsIiwiYXVkIjoiZXRsIiwic3ViIjoiMTEzIiwicm9sZSI6InVzZXIiLCJzdXJ2ZXkiOjYzNiwiYWNjZXNzIjoidmlldyIsInBhcnRuZXIiOm51bGwsImlhdCI6MTc5NzAwMDAwMCwiZXhwIjoxNzk3MDAwMDYwLCJqdGkiOiI2ZjFjMmE5ZS0zYjdkLTRlNTgtOWExMC0yYzRkOGU3ZjViMzEifQ.Z-RS4KLHqP_uP9xmiho72eYAJ7XHAA4bQdqaxRbAoy98U1xyMdJU13EPfDyeWJVQjIBLDaum7H7fCjAxxnV0Bw
```

- decodes to:

```json
{"iss": "nimbli-portal", "aud": "etl", "sub": "113", "role": "user", "survey": 636,
 "access": "view", "partner": null, "iat": 1797000000, "exp": 1797000060,
 "jti": "6f1c2a9e-3b7d-4e58-9a10-2c4d8e7f5b31"}
```

## 7. Sector insights (`/sectors/...`)

Sector insights calls (`docs/sectors-frontend-guide.md`) take **the same note**, naming a
**`sector`** (the portal's sector id, a number) instead of a survey, with `survey: null`. `access`
(`view` | `edit`) is the person's access to that sector. A note names a survey or a sector, never
both; an admin note may name neither.

```json
{"iss": "nimbli-portal", "aud": "etl", "sub": "113", "role": "user", "survey": null,
 "sector": 41, "access": "edit", "iat": 1766300000, "exp": 1766300060, "jti": "…"}
```

Laravel decides who may open a sector, as for surveys. A call for another sector is refused with
403 `sector_mismatch`.
