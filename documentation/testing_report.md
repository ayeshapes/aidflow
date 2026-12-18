# Testing report: ticket A-04 security tests

Date of run: 2026-11-27. Scope: SEC-01, SEC-02, SEC-03, SEC-11 (plus the supporting A-04 tests listed at the end).

## Summary

| ID | Objective | Result |
|---|---|---|
| SEC-01 | Unauthenticated request to every protected route returns 401 | PASS |
| SEC-02 | Field-officer token against admin endpoints returns 403 | PASS |
| SEC-03 | users table holds only bcrypt hashes, no plaintext | PASS |
| SEC-11 | Six rapid bad logins return 429 | PASS |
| SEC-06 | Receipt SHA-256 stored at upload detects a changed file | PASS on the live PostgreSQL stack (2026-12-18): 6 passed, 0 failed -> PASS; documentation/evidence/SEC-06/live_20261218T100622Z.txt |
| SEC-10 | TLS with the CA-issued certificate (check_tls.sh) | DRY RUN ONLY: 14/15 on a throwaway stack 2026-12-08 (5b needs a 3DES-capable OpenSSL); team run pending, see sec10_tls_evidence.md and pki.md |
| SEC-04 | Beneficiary PII encrypted at rest; a field officer sees only their own beneficiaries | PASS on the live PostgreSQL stack (2026-12-18): 6 passed, 0 failed -> PASS; documentation/evidence/SEC-04/live_20261218T100622Z.txt |
| SEC-05 | Tampered beneficiary ciphertext is refused (500 DECRYPTION_FAILED), logged and audited | PASS on the live PostgreSQL stack (2026-12-18): 4 passed, 0 failed -> PASS; documentation/evidence/SEC-05/live_20261218T100622Z.txt |
| SEC-07 | A modified signed distribution acknowledgment fails RSA-PSS verification | PASS at app level (2026-12-10, signing primitives + replay + openssl); API run waits on S-03, see section |
| SEC-08 | An altered audit row fails hash-chain verification | NOT YET RUN (Docker stack); passed on local PostgreSQL 16 and in-process (2026-12-09), see section |
| SEC-12 | Encrypted backup restore (timed) | NOT YET RUN (Rabia, I-04/R-05). W-04 groundwork passed on a Linux Docker stack 2026-12-09: backup, scratch restore, row counts match, tampering refused; see "W-04 backup and restore" below |

Full backend suite at the time of the run:
```text

68 role/capability checks, 0 mismatches
223 passed in 33.82s
```

## Test environment

```text
Python 3.12.3
fastapi 0.165.0
starlette 1.10.0
SQLAlchemy 2.1.9
alembic 1.20.1
bcrypt 5.0.0
PyJWT 2.7.0
pytest 9.2.0
httpx 0.29.0
psql (PostgreSQL) 16.15 (Ubuntu 16.15-0ubuntu0.24.04.1)
```
- Automated tests run with in-memory SQLite and the app imported directly (FastAPI `TestClient`, no network).
- SEC-03 supplementary evidence ran against PostgreSQL 16.15 with the Alembic migrations applied.
- Not yet run inside Docker Compose (the Dockerfile uses Python 3.11; this run used 3.12.3). Re-run with `./scripts/dev.sh test` before relying on it for the final report.
- Tester: automated run by the assistant; a team member should repeat it and initial it.

## How to reproduce

```bash
cd backend
pytest -v app/tests/test_security.py -k sec01          # SEC-01
pytest -v app/tests/test_sec_02_03_11.py -k sec02      # SEC-02
pytest -v app/tests/test_sec_02_03_11.py -k sec03      # SEC-03
pytest -v app/tests/test_sec_02_03_11.py -k sec11      # SEC-11
# log lines, as shown below:
pytest -v -o log_cli=true -o log_cli_level=INFO <same arguments>
```

## SEC-01: Unauthenticated access to every protected route

| Field | Content |
|---|---|
| **ID** | SEC-01 |
| **Objective** | Show that no protected endpoint can be used without credentials, now and for routes added later. |
| **Preconditions** | Application importable; no database content needed. The route list is read automatically from `app.routes` (nothing is hand-listed). Public routes are an explicit allow-list (`PUBLIC_ROUTES` in `test_security.py`): `GET /api/health`, `POST /api/auth/login`, and the Swagger/OpenAPI pages. |
| **Steps** | 1. Enumerate every `(method, path)` in `app.routes`. 2. Remove the allow-listed public routes. 3. Send each remaining request twice: with no `Authorization` header, and with `Authorization: Bearer not.a.real-token`. 4. Check status, body and `WWW-Authenticate` header. |
| **Expected result** | Every protected route returns `401` with `{"error": {"code": "UNAUTHORIZED", ...}}` and `WWW-Authenticate: Bearer`. Guard tests confirm the enumeration found the routes it should. |
| **Actual result** | 8 protected routes x 2 variants = 16 cases, all `401` with the expected body and header. 5 guard/meta tests also pass (OpenAPI cross-check, known routes present, no stale allow-list entries, an unprotected route in a throw-away app is caught, an unrecognised route type fails loudly). |
| **Pass / Fail** | **PASS** |
| **Screenshot** | Not applicable: these are API-level automated tests with no UI. The terminal output below is the evidence. |

**Terminal output (pytest)**
```text
$ pytest -v app/tests/test_security.py -k sec01
test_sec01_protected_route_returns_401_without_credentials[POST /api/auth/logout-no-credentials] PASSED [  4%]
test_sec01_protected_route_returns_401_without_credentials[POST /api/auth/logout-garbage-bearer-token] PASSED [  9%]
test_sec01_protected_route_returns_401_without_credentials[GET /api/auth/me-no-credentials] PASSED [ 14%]
test_sec01_protected_route_returns_401_without_credentials[GET /api/auth/me-garbage-bearer-token] PASSED [ 19%]
test_sec01_protected_route_returns_401_without_credentials[GET /api/users-no-credentials] PASSED [ 23%]
test_sec01_protected_route_returns_401_without_credentials[GET /api/users-garbage-bearer-token] PASSED [ 28%]
test_sec01_protected_route_returns_401_without_credentials[POST /api/users-no-credentials] PASSED [ 33%]
test_sec01_protected_route_returns_401_without_credentials[POST /api/users-garbage-bearer-token] PASSED [ 38%]
test_sec01_protected_route_returns_401_without_credentials[GET /api/users/{user_id}-no-credentials] PASSED [ 42%]
test_sec01_protected_route_returns_401_without_credentials[GET /api/users/{user_id}-garbage-bearer-token] PASSED [ 47%]
test_sec01_protected_route_returns_401_without_credentials[POST /api/users/{user_id}/activate-no-credentials] PASSED [ 52%]
test_sec01_protected_route_returns_401_without_credentials[POST /api/users/{user_id}/activate-garbage-bearer-token] PASSED [ 57%]
test_sec01_protected_route_returns_401_without_credentials[POST /api/users/{user_id}/deactivate-no-credentials] PASSED [ 61%]
test_sec01_protected_route_returns_401_without_credentials[POST /api/users/{user_id}/deactivate-garbage-bearer-token] PASSED [ 66%]
test_sec01_protected_route_returns_401_without_credentials[PATCH /api/users/{user_id}/role-no-credentials] PASSED [ 71%]
test_sec01_protected_route_returns_401_without_credentials[PATCH /api/users/{user_id}/role-garbage-bearer-token] PASSED [ 76%]
test_sec01_every_openapi_operation_was_enumerated PASSED [ 80%]
test_sec01_the_protected_set_is_not_empty_and_has_the_known_routes PASSED [ 85%]
test_sec01_public_allowlist_has_no_stale_entries PASSED [ 90%]
test_sec01_checker_catches_an_unprotected_route PASSED [ 95%]
test_sec01_enumerator_fails_loudly_on_a_route_it_cannot_test PASSED [100%]
============================== 21 passed in 1.03s ==============================
```

**Observed HTTP exchange** (captured separately by replaying the scenario against the real app)
```text
# SEC-01  GET /api/users, no Authorization header
HTTP 401
Www-Authenticate: Bearer
{"error": {"code": "UNAUTHORIZED", "message": "Not authenticated"}} 

# SEC-01  POST /api/users/1/deactivate, no Authorization header
HTTP 401
Www-Authenticate: Bearer
{"error": {"code": "UNAUTHORIZED", "message": "Not authenticated"}}
```

**Relevant log lines** (the only lines emitted are from the test client; see Observation 1)
```text
client: POST http://testserver/api/auth/logout "HTTP/1.1 401 Unauthorized"
client: POST http://testserver/api/auth/logout "HTTP/1.1 401 Unauthorized"
client: GET http://testserver/api/auth/me "HTTP/1.1 401 Unauthorized"
```

**Detection check** (a defect was injected on purpose to prove the test can fail; source was restored afterwards)
```text
Planted bug 1: a new `GET /api/auth/oops-new-endpoint` with no auth dependency -> 2 FAILED (both variants), 21 passed.
Planted bug 2: `dependencies=[Depends(can_manage_users)]` removed from the users router -> 4 FAILED (the GET routes that relied on it), 17 passed.
```


## SEC-02: Field-officer token against admin endpoints

| Field | Content |
|---|---|
| **ID** | SEC-02 |
| **Objective** | Show that a logged-in field officer cannot use endpoints that need a capability the field role lacks, and that the refused action does not happen. |
| **Preconditions** | User `officer1` with role `field` exists and logs in through `POST /api/auth/login` to obtain a real token. Target routes are discovered from the live app: every route whose dependency tree requires a capability the field role does not hold (today: the 6 `/api/users` operations, all `manage_users`). |
| **Steps** | 1. Log in as the field officer. 2. Call each discovered admin endpoint with that token. 3. Call the same `GET /api/users` as an admin (control). 4. Try three damaging calls as the field officer (create an admin user, promote self to admin, deactivate the admin) and then read the database. |
| **Expected result** | Every admin endpoint returns `403` with `{"error": {"code": "FORBIDDEN", ...}}`. Admin gets `200` on the same endpoint. The database is unchanged after the refused calls. |
| **Actual result** | 6 of 6 discovered endpoints returned `403` with the standard body. Admin control returned `200`. After the refused calls no `backdoor` user existed, the officer's role was still `field`, and the admin was still active. |
| **Pass / Fail** | **PASS** |
| **Screenshot** | Not applicable: these are API-level automated tests with no UI. The terminal output below is the evidence. |

**Terminal output (pytest)**
```text
$ pytest -v app/tests/test_sec_02_03_11.py -k sec02
test_sec02_discovery_found_the_admin_endpoints PASSED [ 11%]
test_sec02_field_officer_token_gets_403_on_admin_endpoints[GET /api/users] PASSED [ 22%]
test_sec02_field_officer_token_gets_403_on_admin_endpoints[POST /api/users] PASSED [ 33%]
test_sec02_field_officer_token_gets_403_on_admin_endpoints[GET /api/users/{user_id}] PASSED [ 44%]
test_sec02_field_officer_token_gets_403_on_admin_endpoints[POST /api/users/{user_id}/activate] PASSED [ 55%]
test_sec02_field_officer_token_gets_403_on_admin_endpoints[POST /api/users/{user_id}/deactivate] PASSED [ 66%]
test_sec02_field_officer_token_gets_403_on_admin_endpoints[PATCH /api/users/{user_id}/role] PASSED [ 77%]
test_sec02_the_same_endpoint_works_for_an_admin PASSED [ 88%]
test_sec02_forbidden_requests_change_nothing PASSED [100%]
======================= 9 passed, 6 deselected in 4.05s ========================
```

**Observed HTTP exchange** (captured separately by replaying the scenario against the real app)
```text
# SEC-02  GET /api/users, field-officer token
HTTP 403
{"error": {"code": "FORBIDDEN", "message": "You do not have permission to do this"}} 

# SEC-02  PATCH /api/users/1/role {role: admin}, field-officer token
HTTP 403
{"error": {"code": "FORBIDDEN", "message": "You do not have permission to do this"}}
```

**Relevant log lines** (first parametrised case: the login that creates the token, then the refused request; see Observation 1)
```text

```

**Detection check** (a defect was injected on purpose to prove the test can fail; source was restored afterwards)
```text
Defect: `manage_users` granted to `ADMIN, FIELD` in `core/permissions.py` -> `test_sec02_discovery_found_the_admin_endpoints`, `test_sec02_the_same_endpoint_works_for_an_admin` and `test_sec02_forbidden_requests_change_nothing` FAILED (3 failed). The per-route cases were skipped because nothing remained to discover, so the discovery guard is what reports it.

39:    "manage_users":                   frozenset({ADMIN, FIELD}),  # users, roles, activation
FAILED app/tests/test_sec_02_03_11.py::test_sec02_discovery_found_the_admin_endpoints
FAILED app/tests/test_sec_02_03_11.py::test_sec02_the_same_endpoint_works_for_an_admin
FAILED app/tests/test_sec_02_03_11.py::test_sec02_forbidden_requests_change_nothing
3 failed, 1 skipped, 6 deselected, 1 warning in 2.58s
```


## SEC-03: Password storage format

| Field | Content |
|---|---|
| **ID** | SEC-03 |
| **Objective** | Show that the users table stores only bcrypt hashes and no plaintext password anywhere. |
| **Preconditions** | Five users with known passwords (including symbols, spaces and non-ASCII): one made by direct insert (as `create_admin` does), the rest through `POST /api/users`. Real bcrypt cost 12 is used (the test does not use the cheap hashes of other test files). |
| **Steps** | 1. Query the table directly with raw SQL (`SELECT * FROM users`), bypassing the ORM. 2. Check every `password_hash` against `^\$2[aby]\$12\$[./A-Za-z0-9]{53}$` and length 60. 3. Check that no known plaintext appears in any column of any row. 4. Verify each hash with `bcrypt.checkpw` against its own user's password and no one else's. 5. Check two users with the same password get different hashes. 6. Check passwords and hashes do not appear in captured logs. |
| **Expected result** | All hashes are cost-12 bcrypt, no plaintext in the table, hashes verify only for their owner, hashes are salted, logs are clean. |
| **Actual result** | 5 of 5 rows matched the bcrypt pattern (60 characters). No plaintext found in any column. Each hash verified for its own password only. Same password -> different hashes. No password or `$2b$` string in the log output. |
| **Pass / Fail** | **PASS** |
| **Screenshot** | Not applicable: these are API-level automated tests with no UI. The terminal output below is the evidence. |

**Terminal output (pytest)**
```text
$ pytest -v app/tests/test_sec_02_03_11.py -k sec03
test_sec03_every_stored_hash_is_bcrypt_and_none_contains_the_plaintext PASSED [ 33%]
test_sec03_same_password_gets_different_hashes PASSED [ 66%]
test_sec03_plaintext_and_hashes_do_not_reach_the_logs PASSED [100%]
====================== 3 passed, 12 deselected in 10.81s =======================
```

**Observed HTTP exchange** (captured separately by replaying the scenario against the real app)
```text
(not applicable: no HTTP response is the subject of this test)
```

**Relevant log lines** (user creation events; they record the role only, never a password or hash)
```text
aidflow.audit:INFO:audit action=login_success actor_id=1 target=admin1 outcome=success details={}
client: POST http://testserver/api/auth/login "HTTP/1.1 200 OK"
aidflow.audit:INFO:audit action=user_create actor_id=1 target=carol outcome=success details={'role': 'field'}
client: POST http://testserver/api/users "HTTP/1.1 201 Created"
aidflow.audit:INFO:audit action=user_create actor_id=1 target=dave outcome=success details={'role': 'field'}
client: POST http://testserver/api/users "HTTP/1.1 201 Created"
aidflow.audit:INFO:audit action=user_create actor_id=1 target=erin outcome=success details={'role': 'field'}
client: POST http://testserver/api/users "HTTP/1.1 201 Created"
```

**Detection check** (a defect was injected on purpose to prove the test can fail; source was restored afterwards)
```text
Defect: `create_user` stores `data.password` instead of its hash -> 2 FAILED:

19:        password_hash=data.password,
E           AssertionError: carol: not a cost-12 bcrypt hash: Tr0ub4dor&3-...
E           assert None
E       AssertionError: assert (2 == 2 and 'shared-password-123' != 'shared-password-123')
FAILED app/tests/test_sec_02_03_11.py::test_sec03_every_stored_hash_is_bcrypt_and_none_contains_the_plaintext
FAILED app/tests/test_sec_02_03_11.py::test_sec03_same_password_gets_different_hashes
2 failed, 1 passed, 12 deselected, 1 warning in 2.51s
```

**Supplementary evidence on PostgreSQL 16** (the project's real database engine; the automated test itself uses in-memory SQLite). Migrations were applied, users were created through the API, and the table was queried directly with `psql`:
```text
$ alembic upgrade head          (no output on success; the table below exists, so it ran)
POST /api/users carol -> 201
POST /api/users dave -> 201
POST /api/users erin -> 201

$ psql -d aidflow -c "SELECT id, username, role, length(password_hash) AS len, password_hash FROM users ORDER BY id"
 id | username | role  | len |                        password_hash                         
----+----------+-------+-----+--------------------------------------------------------------
  1 | admin1   | admin |  60 | $2b$12$IFZj3hhDLcej5VBg6x9HQejtbiw9oNOKIB7ajr8ZoGMwaFMe1bqF6
  2 | carol    | field |  60 | $2b$12$rMba3n9E6izG9TuwN0A3lO1/Y8aZfbwsubkUnZVC1jSigxVphct8K
  3 | dave     | field |  60 | $2b$12$EDbCSmdx9Qaq9pPkAIUx/OBv.TadHWGd9qiAlWQUUk9okF.5GSTCG
  4 | erin     | field |  60 | $2b$12$qifb0LrMY/wyOehTwvBxj.kMuBTwVfbSnvhy8xS/HpzKZizPE6ELm
(4 rows)


$ psql -d aidflow -c "rows whose hash is NOT cost-12 bcrypt (want 0)"
 not_bcrypt12 
--------------
            0
(1 row)


$ psql -d aidflow -c "rows where ANY column contains a known plaintext (want 0)"
 plaintext_hits 
----------------
              0
(1 row)

$ psql -d aidflow -c "control: same row-as-text LIKE technique, for a username that IS in the table"
 control_hits_for_username_carol 
---------------------------------
                               1
(1 row)
```
The control shows the row-as-text `LIKE` search does find text that is in the table, so the `0` above is a real negative rather than a broken query.


## SEC-11: Brute-force login is rate limited

| Field | Content |
|---|---|
| **ID** | SEC-11 |
| **Objective** | Show that six rapid bad logins from one client for one username are refused with 429, in the standard error shape with a `Retry-After` header. |
| **Preconditions** | Fresh limiter state (reset before each test). Case A: existing user `alice`. Case B: username `ghost` that does not exist. Same client IP in both. Limit: 5 attempts per minute per IP + username. |
| **Steps** | 1. Send 6 `POST /api/auth/login` requests in a row with a wrong password. 2. Record each status. 3. Inspect the 6th response. 4. Send the CORRECT password immediately afterwards. |
| **Expected result** | Attempts 1-5 return `401`; attempt 6 returns `429`, `RATE_LIMITED`, with a `Retry-After` of 1-60 seconds and no token. The same happens for an unknown user. The correct password is also refused while the limit holds. |
| **Actual result** | Statuses were `[401, 401, 401, 401, 401, 429]` for both the existing and the unknown user. The 6th response carried `Retry-After: 59` and the standard body. The correct password was refused with `429` too. |
| **Pass / Fail** | **PASS** |
| **Screenshot** | Not applicable: these are API-level automated tests with no UI. The terminal output below is the evidence. |

**Terminal output (pytest)**
```text
$ pytest -v app/tests/test_sec_02_03_11.py -k sec11
test_sec11_six_rapid_bad_logins_return_429[existing-user] PASSED [ 33%]
test_sec11_six_rapid_bad_logins_return_429[unknown-user] PASSED [ 66%]
test_sec11_the_block_holds_even_for_the_right_password PASSED [100%]
======================= 3 passed, 12 deselected in 5.32s =======================
```

**Observed HTTP exchange** (captured separately by replaying the scenario against the real app)
```text
# SEC-11  bad login #1 -> HTTP 401
# SEC-11  bad login #2 -> HTTP 401
# SEC-11  bad login #3 -> HTTP 401
# SEC-11  bad login #4 -> HTTP 401
# SEC-11  bad login #5 -> HTTP 401

# SEC-11  bad login #6
HTTP 429
Retry-After: 59
{"error": {"code": "RATE_LIMITED", "message": "Too many login attempts. Try again later."}}
```

**Relevant log lines** (existing-user case: five `login_failure` events, one `account_locked` event on the 5th failure, and no audit event for the rate-limited 6th request; see Observation 2)
```text
aidflow.audit:INFO:audit action=login_failure actor_id=None target=alice outcome=failure details={'reason': 'bad_password'}
client: POST http://testserver/api/auth/login "HTTP/1.1 401 Unauthorized"
aidflow.audit:INFO:audit action=login_failure actor_id=None target=alice outcome=failure details={'reason': 'bad_password'}
client: POST http://testserver/api/auth/login "HTTP/1.1 401 Unauthorized"
aidflow.audit:INFO:audit action=login_failure actor_id=None target=alice outcome=failure details={'reason': 'bad_password'}
client: POST http://testserver/api/auth/login "HTTP/1.1 401 Unauthorized"
aidflow.audit:INFO:audit action=login_failure actor_id=None target=alice outcome=failure details={'reason': 'bad_password'}
client: POST http://testserver/api/auth/login "HTTP/1.1 401 Unauthorized"
aidflow.audit:INFO:audit action=login_failure actor_id=None target=alice outcome=failure details={'reason': 'bad_password'}
aidflow.audit:INFO:audit action=account_locked actor_id=None target=alice outcome=failure details={'failed_attempts': 5, 'locked_minutes': 15, 'locked_until': '2026-11-27T05:17:34.374283+00:00'}
client: POST http://testserver/api/auth/login "HTTP/1.1 401 Unauthorized"
client: POST http://testserver/api/auth/login "HTTP/1.1 429 Too Many Requests"
```

**Detection check** (a defect was injected on purpose to prove the test can fail; source was restored afterwards)
```text
Defect: `LOGIN_MAX_ATTEMPTS = 6` -> 2 FAILED:

93:LOGIN_MAX_ATTEMPTS = 6
E       assert [401, 401, 401, 401, 401, 401] == [401, 401, 401, 401, 401, 429]
E       assert [401, 401, 401, 401, 401, 401] == [401, 401, 401, 401, 401, 429]
FAILED app/tests/test_sec_02_03_11.py::test_sec11_six_rapid_bad_logins_return_429[existing-user]
FAILED app/tests/test_sec_02_03_11.py::test_sec11_six_rapid_bad_logins_return_429[unknown-user]
2 failed, 1 passed, 12 deselected, 1 warning in 6.36s
```


## SEC-06: Receipt hash detects a changed file

| Field | Content |
|---|---|
| **ID** | SEC-06 |
| **Objective** | From AGENTS.md section 11: "receipt hash detects a changed file". A supplier receipt uploaded by the warehouse has its SHA-256 stored at upload; if the stored file is later changed or removed, `GET /api/receipts/{id}/verify` and `python -m app.verify_receipts` report it. (AGENTS.md says the SEC-04 to 08 objectives are inferred from tickets; confirm in the Implementation Plan.) |
| **Preconditions** | Stack running with the `aidflow_receipts` volume mounted at `/data/receipts`; migrations applied; seed users `warehouse1` and `auditor1` (`python -m app.seed`); one purchase in `ordered` state; nginx `client_max_body_size` at least `6m` for `/api/`. Synthetic PDF only. |
| **Steps** | 1. As warehouse, upload a small PDF to `POST /api/purchases/{id}/receipts`. 2. As auditor, `GET /api/receipts/{rid}/verify`. 3. Change one byte of the stored file inside the volume. 4. Verify again. 5. Run `python -m app.verify_receipts`. |
| **Expected result** | Step 1: `201` with `sha256` and `size_bytes`; the file in `/data/receipts` has a 32-hex-character server name. Step 2: `valid: true`, stored = computed. Step 4: `200`, `valid: false`, `reason: HASH_MISMATCH`, computed hash differs; an audit record `receipt_verify` with `outcome=failure`. Step 5: line `TAMPERED receipt=<rid>`, exit code `1`. |
| **Actual result (Docker stack)** | Not run: Docker was not available in the environment that built this feature. |
| **Pass / Fail** | **PASS** on the live PostgreSQL stack (2026-12-18): 6 passed, 0 failed -> PASS. Evidence: `documentation/evidence/SEC-06/live_20261218T100622Z.txt`. |
| **Date** | 2026-12-05 (app-level checks only) |
| **Tester** | App-level run by the assistant. Team member to repeat on the stack and initial: ________ |

**Commands for the Docker stack run** (from the repo root; replace `<token>`, `<pid>`, `<rid>`)
```bash
docker compose up -d --build
docker compose exec backend alembic upgrade head
# 1. upload (warehouse token)
curl -sk -H "Authorization: Bearer <token>" -F "file=@sample_receipt.pdf;type=application/pdf" \
     https://localhost/api/purchases/<pid>/receipts
# 2. verify (auditor token)
curl -sk -H "Authorization: Bearer <token>" https://localhost/api/receipts/<rid>/verify
# 3. tamper with the stored file inside the volume
docker compose exec backend sh -c 'f=$(ls /data/receipts | head -1); printf X >> /data/receipts/$f'
# 4. verify again
curl -sk -H "Authorization: Bearer <token>" https://localhost/api/receipts/<rid>/verify
# 5. whole-store check
docker compose exec backend python -m app.verify_receipts; echo "exit code: $?"
```

**App-level evidence (real run, in-process, not the Docker stack)**

Python 3.13.18, fastapi 0.165.1, starlette 1.10.0, SQLAlchemy 2.1.10, python-multipart 0.0.34, pytest 9.2.0; SQLite file database; `RECEIPT_DIR=/tmp/sec06/receipts`. The Dockerfile uses Python 3.11, so this does not replace the stack run.

Automated tests: [evidence/SEC-06/pytest_test_receipts.txt](evidence/SEC-06/pytest_test_receipts.txt)
```text
$ cd backend && pytest -v app/tests/test_receipts.py
======================== 61 passed, 2 warnings in 4.01s ========================
```

Replay of steps 1 to 5 against the real app (FastAPI `TestClient`, script [evidence/SEC-06/sec06_replay.py](evidence/SEC-06/sec06_replay.py), output [evidence/SEC-06/app_replay.txt](evidence/SEC-06/app_replay.txt)):
```text
# SEC-06 upload (filename ../../invoice.pdf)
HTTP 201
{"id": 1, "purchase_id": 1, "original_filename": "invoice.pdf", "content_type": "application/pdf", "size_bytes": 55, "sha256": "1facbce67c9de3bb41886061cb6d93c20503a485a5f9ab6cae3d8494e22cfcfd", "uploaded_by": 1, "uploaded_at": "2026-12-05T07:41:42.662838"}

# SEC-06 verify before tampering
HTTP 200
{"receipt_id": 1, "valid": true, "stored_sha256": "1facbce67c9de3bb41886061cb6d93c20503a485a5f9ab6cae3d8494e22cfcfd", "computed_sha256": "1facbce67c9de3bb41886061cb6d93c20503a485a5f9ab6cae3d8494e22cfcfd", "reason": null}

# files in RECEIPT_DIR: ['afff0c2927b1474980be23f0438ed2e7.pdf']
# tampered: changed '10.00' to '99.00' in the stored file

# SEC-06 verify after tampering
HTTP 200
{"receipt_id": 1, "valid": false, "stored_sha256": "1facbce67c9de3bb41886061cb6d93c20503a485a5f9ab6cae3d8494e22cfcfd", "computed_sha256": "823135ddc076dac84db50f6b7925bf41c180edaab95883a8df4d287498cbd066", "reason": "HASH_MISMATCH"}

# SEC-06 upload text/html renamed .pdf
HTTP 415
{"error": {"code": "FILE_TYPE_NOT_ALLOWED", "message": "Only PDF, PNG and JPEG receipts are allowed"}}

# SEC-06 upload HTML declared as application/pdf
HTTP 400
{"error": {"code": "FILE_CONTENT_MISMATCH", "message": "File content does not match its declared type"}}

$ python -m app.verify_receipts
TAMPERED     receipt=1 purchase=1 stored_sha256=1facbce67c9de3bb41886061cb6d93c20503a485a5f9ab6cae3d8494e22cfcfd
1 receipt(s) checked, 1 problem(s)
exit code: 1
```

**Notes**
- The 5 MB limit is enforced while the backend copies the upload; Starlette has already received the whole request body by then, so nginx `client_max_body_size` is the outer limit (open question for the nginx owner: at least `6m` for `/api/`).
- `audit.record` is still a stub that only logs, so the `outcome=failure` record is checked by a test spy, not in an `audit_logs` table.

## SEC-04: Beneficiary fields encrypted at rest; officer sees own only

| Field | Content |
|---|---|
| **ID** | SEC-04 |
| **Objective** | From AGENTS.md section 11 and the Progress Report (C1): beneficiary PII (`full_name`, `national_id`, `phone`, `address`) is stored only as AES-256-GCM `v1:` tokens, so a raw `SELECT` shows no plaintext; field officer A cannot read field officer B's beneficiary (404, not 403, D8). (Objective inferred from tickets; confirm in the Implementation Plan.) |
| **Preconditions** | Stack running; migrations applied; `FIELD_ENCRYPTION_KEY` set to base64 of 32 bytes (`openssl rand -base64 32`); two active field users (e.g. `field1`, `field2`) and an admin. Synthetic data only. |
| **Steps** | 1. As `field1`, `POST /api/beneficiaries` with a synthetic person. 2. In psql, `SELECT full_name_enc, national_id_enc, phone_enc, address_enc FROM beneficiaries WHERE id = <id>;` 3. As `field2`, `GET /api/beneficiaries/<id>`. 4. As `field2`, `GET /api/beneficiaries`. 5. As `field1`, `GET /api/beneficiaries/<id>`. 6. As admin and as auditor, `GET /api/beneficiaries/<id>`. |
| **Expected result** | Step 1: `201`, `assigned_officer_id` = field1, full values returned. Step 2: every column starts with `v1:`; the submitted values appear nowhere. Step 3: `404 BENEFICIARY_NOT_FOUND`, the same body as for id 999999. Step 4: the row is not listed. Step 5: `200` with full values, and a `beneficiary_view` audit entry. Step 6: admin sees masked values (last 4 characters), auditor sees `null` for all four PII fields. |
| **Actual result (Docker stack)** | Not run: Docker was not available in the environment that built this feature. |
| **Pass / Fail** | **PASS** on the live PostgreSQL stack (2026-12-18): 6 passed, 0 failed -> PASS. Evidence: `documentation/evidence/SEC-04/live_20261218T100622Z.txt`. |
| **Date** | 2026-12-08 (app-level checks only) |
| **Tester** | App-level run by the assistant. Team member to repeat on the stack and initial: ________ |

**Commands for the Docker stack run** (from the repo root; replace `<token-f1>`, `<token-f2>`, `<id>`)
```bash
curl -sk -X POST https://localhost/api/beneficiaries -H "Authorization: Bearer <token-f1>" \
  -H "Content-Type: application/json" \
  -d '{"full_name":"Synthetic Person Alpha","national_id":"00000-0000000-1","phone":"+92 300 0000001","address":"House 1, Synthetic Street","household_size":5,"region":"Test Region North"}'
docker compose exec db psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" \
  -c "SELECT id, full_name_enc, national_id_enc, phone_enc, address_enc FROM beneficiaries WHERE id = <id>;"
curl -sk https://localhost/api/beneficiaries/<id> -H "Authorization: Bearer <token-f2>"   # expect 404
curl -sk https://localhost/api/beneficiaries -H "Authorization: Bearer <token-f2>"        # row not listed
```

**App-level evidence** (`app/tests/test_beneficiaries.py`, `app/tests/test_crypto.py`; output in
`documentation/evidence/SEC-04/pytest_sec04.txt`, 22 passed on 2026-12-08):
- `test_sec04_raw_select_shows_only_v1_tokens`: registers through the API, then `SELECT * FROM beneficiaries` with raw SQL; every PII column starts with `v1:`, no submitted value appears in the row, and the name token does not decrypt with the address context.
- `test_sec04_officer_a_cannot_read_officer_b_beneficiary`: 404 with a body identical to a missing id; no audit entry; officer B still gets 200.
- `test_sec04_officer_list_contains_only_own_rows`: the list is scoped, and filtering by another officer's id returns nothing.
- `test_sec04_no_pii_in_audit_details`: no PII value and no `v1:` token reaches `audit.record`.
- `test_tampered_row_is_refused_not_shown`: a token moved to another column (raw `UPDATE`) gives `500 DECRYPTION_FAILED`, never the data.
- `test_crypto.py`: round trip, random nonce, flipped bytes at 7 positions, wrong context, wrong key, truncated and malformed tokens all raise `ValueError`; a bad `FIELD_ENCRYPTION_KEY` stops startup.

**Notes**
- `audit.record` is still a stub that only logs, so `beneficiary_view` is checked by a test spy, not in an `audit_logs` table.
- Key rotation is not implemented: the `v1:` prefix leaves room for a `v2:` format or key id later.

## SEC-05: Tampered ciphertext rejected

| Field | Content |
|---|---|
| **ID** | SEC-05 |
| **Objective** | Implementation Plan section 7: "Tampered ciphertext rejected" (Saleha, pytest). If an encrypted beneficiary field is changed in the database, AidFlow refuses the record with one fixed error (`500 DECRYPTION_FAILED`) instead of returning wrong or partial data, echoes neither token nor plaintext, and leaves a log line and an audit entry. Design: [cryptography.md](cryptography.md) section 2.4. |
| **Preconditions** | Stack running; migrations applied; `FIELD_ENCRYPTION_KEY` set; an active field officer (e.g. `field1`). Synthetic data only. |
| **Steps** | 1. As `field1`, `POST /api/beneficiaries` with a synthetic person; note `<id>`. 2. In psql, save the token: `SELECT phone_enc FROM beneficiaries WHERE id = <id>;` 3. Change one character of the token inside the base64 part (not the `v1:` prefix): `UPDATE beneficiaries SET phone_enc = <changed token> WHERE id = <id>;` 4. As `field1`, `GET /api/beneficiaries/<id>`. 5. As `field1`, `GET /api/beneficiaries`. 6. `docker compose logs backend` and, as auditor, `GET /api/audit-logs?page_size=3`. 7. Put the saved token back and repeat step 4. |
| **Expected result** | Step 4 and 5: `500` with body `{"error":{"code":"DECRYPTION_FAILED","message":"Stored beneficiary data failed its integrity check"}}`; no name, phone or token in the body. Step 6: log line `beneficiary <id>: phone_enc failed decryption (integrity check)`; newest audit row `beneficiary_view`, `outcome=failure`, `details={"error":"DECRYPTION_FAILED"}`. Step 7: `200` with the original phone. |
| **Actual result (Docker stack)** | Not run: Docker was not available in the environment that built these tests. |
| **Pass / Fail** | **PASS** on the live PostgreSQL stack (2026-12-18): 4 passed, 0 failed -> PASS. Evidence: `documentation/evidence/SEC-05/live_20261218T100622Z.txt`. |
| **Date** | 2026-12-10 (app-level checks only) |
| **Tester** | App-level run by the assistant. Team member to repeat on the stack and initial: ________ |

**Commands for the Docker stack run** (Git Bash, from the repo root; replace `<token-f1>`, `<id>`)
```bash
curl -sk -X POST https://localhost/api/beneficiaries -H "Authorization: Bearer <token-f1>" -H "Content-Type: application/json" -d '{"full_name":"Synthetic Sec Five Person","phone":"+92 300 0000005","household_size":4,"region":"Test Region SEC05"}'
docker compose exec db psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -c "SELECT phone_enc FROM beneficiaries WHERE id = <id>;"
docker compose exec db psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -c "UPDATE beneficiaries SET phone_enc = overlay(phone_enc placing (CASE WHEN substr(phone_enc, 10, 1) = 'A' THEN 'B' ELSE 'A' END) from 10 for 1) WHERE id = <id>;"
curl -sk https://localhost/api/beneficiaries/<id> -H "Authorization: Bearer <token-f1>"
docker compose logs backend --tail 20
```

**App-level evidence** (`app/tests/test_sec05_tampered_ciphertext.py`, 24 tests; output in
`documentation/evidence/SEC-05/pytest_sec05.txt`; API replay in `evidence/SEC-05/app_replay.txt`, made by `sec05_replay.py`):
- `test_sec05_every_single_bit_flip_is_rejected`: every one of the 8 bits of every byte (nonce, ciphertext, tag) of a real token is flipped in turn; all 424 variants (53 bytes x 8 bits) raise `ValueError`.
- `test_sec05_each_part_of_the_token_is_protected`, `..._tag_cannot_be_stripped_or_shortened`, `..._token_made_with_another_key_is_rejected`.
- `test_sec05_ciphertext_cannot_be_edited_to_a_chosen_value`: the XOR "bit-flipping" attack on a stream cipher (turn `AAAA` into `BBBB`) is stopped by the GCM tag.
- `test_sec05_one_flipped_bit_in_any_pii_column_is_refused` (all four columns): registered through the API, one bit changed with raw SQL, `GET` answers `500 DECRYPTION_FAILED` with no PII or token; putting the original token back makes it readable again.
- `test_sec05_other_tampering_of_the_name_column_is_refused`: plaintext written into the column, a token moved from another column, a token made with another key, a truncated token, invalid base64.
- Admin (masked) view and the list are refused too; the auditor, who never decrypts (D7), still gets `200` without PII.
- `test_sec05_failure_is_logged_without_the_token` and `test_sec05_failure_is_recorded_in_the_audit_chain` (real hash-chained audit row, chain still valid).

**Notes**
- Swapping the same column between two rows is **not** detected by the encryption (the AAD names the column, not the row). See cryptography.md section 7, limitation 1.

## SEC-07: Modified signed distribution fails verification

| Field | Content |
|---|---|
| **ID** | SEC-07 |
| **Objective** | Implementation Plan section 7: "Modified signed distribution fails verification" (Saleha, pytest + live demo). After a field officer signs the acknowledgment of a completed distribution (RSA-PSS, SHA-256, officer certificate from the project CA), any change to the signed payload, the signature, the distribution rows it describes, or the certificate it is checked against makes verification fail; the untouched original keeps verifying. Design: [cryptography.md](cryptography.md) section 3. |
| **Preconditions** | Backend dependencies installed (or the backend container). The acknowledgment endpoints are S-03 and not built yet, so this test runs against `services/signing.py` with a throw-away test CA, not through the API. Synthetic data only. |
| **Steps** | 1. Run `sec07_replay.py` (signs a synthetic acknowledgment with an RSA 3072 officer key, verifies it, then modifies it seven ways). 2. Check the original and the modified payload independently with `openssl dgst` (commands printed by the script). |
| **Expected result** | Step 1: case 1 (original) and case 8 (only key order changed) `VALID`; cases 2 to 7 `INVALID`. Step 2: `Verified OK` (exit 0) for `ack.json`, `Verification failure` (exit 1) for `ack_modified.json`. |
| **Actual result** | As expected; see `documentation/evidence/SEC-07/app_replay.txt`. |
| **Pass / Fail** | **PASS (app level, 2026-12-10).** End-to-end through the API waits on S-03. |
| **Date** | 2026-12-10 |
| **Tester** | Run by the assistant. Team member to repeat for the live demo and initial: ________ |

**Commands for the live demo** (Git Bash, from `backend/`, one per line)
```bash
mkdir -p /tmp/sec07
export JWT_SECRET=test-only-secret-test-only-secret-0123456789 BACKUP_KEY=x DATABASE_URL=sqlite:// OUT_DIR=/tmp/sec07
export FIELD_ENCRYPTION_KEY=$(openssl rand -base64 32)
PYTHONPATH=$PWD python ../documentation/evidence/SEC-07/sec07_replay.py
cd /tmp/sec07
openssl dgst -sha256 -sigopt rsa_padding_mode:pss -sigopt rsa_pss_saltlen:32 -verify officer_pub.pem -signature ack.sig ack.json
openssl dgst -sha256 -sigopt rsa_padding_mode:pss -sigopt rsa_pss_saltlen:32 -verify officer_pub.pem -signature ack.sig ack_modified.json
```
(or inside Docker: `docker compose run --rm backend python -m pytest app/tests/test_sec07_signatures.py -v`)

**App-level evidence** (`app/tests/test_sec07_signatures.py`, 38 tests; output in `documentation/evidence/SEC-07/pytest_sec07.txt`):
- Primitive: unchanged payload verifies; nine kinds of payload change (quantity, item, added or removed line, beneficiary, officer, distribution id, date, version) fail; every single flipped payload byte fails; flipped, truncated, extended, empty and zero signatures fail; officer B's signature fails against officer A's certificate; version 1's signature never covers the version 2 correction; a PKCS #1 v1.5 signature with the same key fails (algorithm pinned); bad or EC certificates return `False` without raising; `sign` refuses 1024-bit, EC, encrypted and malformed keys; `openssl` agrees with the code.
- Stored rows (SQLite, real `acknowledgments` and `certificates` tables): a changed `distribution_items.quantity` or `distributions.beneficiary_id` no longer matches the signed payload; an edited stored payload fails signature and hash; an edited payload **with a recomputed SHA-256** still fails the signature; officer B's signature pasted in fails; B's signature **and** B's certificate pasted in are caught because the certificate no longer belongs to `signed_by`.

**Notes**
- Revocation (`pki.is_valid`) is not part of SEC-07; it is combined with signature checks in I-02 (open question O3 in cryptography.md).

## SEC-08: Altered audit row fails chain verification

| Field | Content |
|---|---|
| **ID** | SEC-08 |
| **Objective** | Implementation Plan section 9: "Altered audit row fails chain verification" (Warisha, script). Every `audit_logs` row stores `prev_hash` and `entry_hash = SHA-256(prev_hash + canonical entry)`; changing any value of a row directly in the database makes `POST /api/audit-logs/verify` and `python -m app.verify_audit` report that row as the first broken one. Design: [audit_chain.md](audit_chain.md). |
| **Preconditions** | Stack running; migrations applied; seed users `admin1` and `auditor1` (`python -m app.seed`); a few audited actions done (log in, create a user, one failed login). Synthetic data only. |
| **Steps** | 1. As auditor, `GET /api/audit-logs?page_size=5` and note the id of a middle row. 2. As auditor, `POST /api/audit-logs/verify`. 3. `python -m app.verify_audit` and save the head hash. 4. In psql, change that row: `UPDATE audit_logs SET outcome = 'success' WHERE id = <id>;` 5. Verify again over the API. 6. `python -m app.verify_audit`. |
| **Expected result** | Step 2: `200`, `valid: true`, `first_bad_id: null`. Step 3: `RESULT : OK - chain intact`, exit code `0`. Step 5: `200`, `valid: false`, `first_bad_id` = the changed id; a new `audit_chain_verify` entry with `outcome=failure`. Step 6: `TAMPERED - first broken row id = <id>`, exit code `1`. |
| **Actual result (Docker stack)** | Not run: Docker was not available in the environment that built this feature. |
| **Pass / Fail** | **NOT YET RUN** (Docker stack). Real-PostgreSQL and in-process checks below passed. |
| **Date** | 2026-12-09 (local PostgreSQL 16 and in-process) |
| **Tester** | Run by the assistant. Team member to repeat on the stack and initial: ________ |

**Commands for the Docker stack run** (from the repo root; replace `<token>` and `<id>`)
```bash
curl -sk -H "Authorization: Bearer <token>" "https://localhost/api/audit-logs?page_size=5"
curl -sk -X POST -H "Authorization: Bearer <token>" https://localhost/api/audit-logs/verify
docker compose run --rm backend python -m app.verify_audit; echo "exit code: $?"
docker compose exec db psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" \
  -c "UPDATE audit_logs SET outcome = 'success' WHERE id = <id>;"
curl -sk -X POST -H "Authorization: Bearer <token>" https://localhost/api/audit-logs/verify
docker compose run --rm backend python -m app.verify_audit; echo "exit code: $?"
```
After the demo the chain stays broken in that database (rows cannot be fixed without
rebuilding it). Use a throwaway database for the demo, or reset the dev database with
`docker compose down -v` afterwards.

**Real-PostgreSQL evidence** (PostgreSQL 16.15 on the build machine, not the Docker stack;
migrations 0001 to 0003 applied; script [evidence/SEC-08/sec08_replay.py](evidence/SEC-08/sec08_replay.py),
full output [evidence/SEC-08/app_replay.txt](evidence/SEC-08/app_replay.txt)):
```text
# SEC-08 verify before tampering (auditor)
HTTP 200
{"valid": true, "checked": 3, "first_bad_id": null, "head_hash": "b9895c2d818704fdee35d522cabcef8002925fd0ed5e7c98ecf6cb131ff4093a"}

# tampered: raw SQL UPDATE audit_logs SET outcome='success' ... WHERE id = 2

# SEC-08 verify after tampering (auditor)
HTTP 200
{"valid": false, "checked": 2, "first_bad_id": 2, "head_hash": "20720b5b0d8a0609fde6bfc269c60bf28027b7dff3245d1d6cb59f9c6ab4e0dd"}

$ python -m app.verify_audit
rows checked : 2
head hash    : 20720b5b0d8a0609fde6bfc269c60bf28027b7dff3245d1d6cb59f9c6ab4e0dd
RESULT       : TAMPERED - first broken row id = 2
exit code: 1
```

**Automated tests** (`app/tests/test_audit.py`; output in
[evidence/SEC-08/pytest_test_audit_sqlite.txt](evidence/SEC-08/pytest_test_audit_sqlite.txt), 43 passed, and
[evidence/SEC-08/pytest_concurrency_postgres.txt](evidence/SEC-08/pytest_concurrency_postgres.txt), 1 passed on PostgreSQL):
- `test_sec08_altered_audit_row_fails_chain_verification`: changing `details`, `action`, `target`, `outcome`, `actor_id` or `created_at` of row 3 of 6 with raw SQL is reported as `first_bad_id` = row 3.
- `test_sec08_recomputing_the_altered_rows_own_hash_is_caught_at_the_next_row`, `..._deleting_a_middle_row_...`, `..._swapping_two_rows_...`: forging the row's own hash, deleting a row and swapping two rows are all caught.
- `test_sec08_verify_endpoint_reports_tampering_with_200_and_a_failure_entry`: the API answers 200 with `valid: false` and writes `audit_chain_verify` with `outcome=failure` (D9).
- `test_cli_ok_tampered_and_head_checks`: exit codes 0 and 1, and `--expect-head` catches rows cut off the end.
- `test_concurrent_writers_never_chain_from_the_same_row` (PostgreSQL only): 30 parallel writers, no forked chain. With the advisory lock removed this test failed, so the lock is what prevents it.

**Notes**
- `audit.record` is now real, so the `outcome=failure` records mentioned for SEC-06 and the `beneficiary_view` entry in SEC-04 are written to `audit_logs` too. Those module tests still check them with a spy.
- Limitations (full database control can rebuild the chain; a cut tail needs `--expect-head`) are in [audit_chain.md](audit_chain.md).

## W-04 backup and restore (groundwork for SEC-12)

Not the SEC-12 test itself: SEC-12 is the timed, manual restore owned by Rabia (with Warisha) and
needs the I-04 page and the R-05 timing log. This section records what the W-04 scripts showed.

| Field | Content |
|---|---|
| **Ticket** | W-04: backup/restore scripts (pg_dump, AES-GCM encrypt, SHA-256; restore to scratch DB with hash verification). Done when: restore reproduces row counts. |
| **Environment** | Linux, Docker 29.9.3, `postgres:16` (16.16), backend image from `backend/requirements.txt`, migrations 0001 to 0004, synthetic data (4 users, 25 beneficiaries, 29 audit rows). Not Windows Git Bash. |
| **Steps** | `./scripts/backup.sh --actor admin1`, `./scripts/restore.sh --actor admin1`, then five negative cases. Full output: [evidence/W-04/e2e_run.txt](evidence/W-04/e2e_run.txt). |
| **Result** | Backup 68,680 bytes in 0.09 s. Restore check: 18 tables, 59/59 rows, 0 tables differ, audit chain valid and ending at the backup's head, beneficiary field decrypts; steps verify 2.23 s, create_db 0.29 s, pg_restore 1.68 s, check 0.17 s (total 4.37 s, mostly container start-up). Wrong `BACKUP_KEY`, a flipped bit in the file, a deleted row plus an edited audit row in the restored copy, a failing pg_dump and a non-admin actor were all refused with exit code 1 or 2 and audited as failures. `verify_audit` afterwards: chain intact. |
| **Pass / Fail** | **PASS** for W-04 on Linux. To repeat on each team laptop (Git Bash): ________ |
| **Date / Tester** | 2026-12-09, run by the assistant. |

Automated: `app/tests/test_backups.py` (72 tests, in the backend suite) and
`scripts/test_backup_scripts.sh` (23 checks, output in [evidence/W-04/test_backup_scripts.txt](evidence/W-04/test_backup_scripts.txt)).

## Observations and limitations

1. **Denied requests are not audited.** A `401` or `403` on a protected route produces no application log line or audit record; the only lines in the SEC-01 and SEC-02 logs come from the test client. If the Access Control Policy requires access-denied events in the audit log, that is not implemented yet.
2. **Rate-limited requests are not audited, by design.** Auditing every refused attempt would let an attacker flood the audit log. The lockout (`account_locked`) and each failed login are recorded.
3. **SEC-11 and account lockout overlap.** For an existing user, the 5th bad password locks the account, and the 6th request is then stopped by the rate limiter first (`429`). For an unknown user only the rate limiter acts. Both give the same `429` shape.
4. **The rate limiter keeps its counters in process memory.** With more than one uvicorn worker an attacker gets that many times the limit. Move the counters to Redis or the database first. Lockout is stored in the database and is unaffected.
5. **SEC-03 checks storage, not password strength.** It confirms cost-12 bcrypt format and absence of plaintext, not password policy.
6. **No screenshots.** None of these tests has a user interface.

## Supporting A-04 tests (not part of the IDs above)

`app/tests/test_login_protection.py` (23 tests): sliding-window behaviour, per-IP and per-username keys, `Retry-After`, lockout after 5 consecutive failures, 15-minute expiry, reset on success, lockout audit event, identical responses for locked and unknown accounts.
Migration `0002` was checked on SQLite and PostgreSQL (upgrade, downgrade, existing-row backfill, no model/migration drift), and 12 simultaneous wrong guesses on PostgreSQL were counted exactly (no lost updates, one lockout event).

## Supporting S-02 tests (distributions, 2026-12-09)

Not a SEC id. The S-02 "done when" is: over-distribution returns 409 and leaves stock unchanged.
Evidence: [evidence/distribution_concurrency.md](evidence/distribution_concurrency.md).

- `app/tests/test_distributions.py` (69 tests, SQLite): every route for every role and no token
  (field 2xx, others 403, no token 401); completing writes one OUT movement per line and the status
  change in one commit; over-distribution is 409 `STOCK_TOO_LOW` with no movement, no stock change and
  the draft kept; an injected failure on the second line rolls back the first; another officer's
  distribution is 404 exactly like a missing one (D8); the beneficiary must be own and active at create
  and at complete; audit entries carry ids and quantities only (no PII, no free-text reason); the real
  hash-chained audit row is written and the chain still verifies.
- `app/tests/test_distribution_concurrency.py` (PostgreSQL only): 25 parallel completions against 10
  units, exactly 10 succeed. Passed on local PostgreSQL 16; Docker stack run pending.
- Migration 0004 was checked on SQLite (model/migration drift test, downgrade to 0002 and up again)
  and on PostgreSQL 16 (upgrade, downgrade to 0003, upgrade).


## Final test run, 2026-12-18

Command: `./scripts/dev.sh test` on the Docker stack, output in `documentation/evidence/final_test_run.txt`.

| Suite | Result |
|---|---|
| Backend pytest | 1586 passed, 2 skipped, 4 warnings (4 min 40 s) |
| Frontend vitest | 225 passed, 3 skipped (17 test files) |

SEC-04, SEC-05 and SEC-06 were run in-process inside the backend container against the real PostgreSQL database (not through nginx/HTTPS); each tampers with data and restores it.