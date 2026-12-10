# AGENTS.md: AidFlow project context

Read this file first. It tells you what the project is, where things are, the rules that
always apply, and what is built or not. Do not scan the whole repository: read only the
files your task names plus the files they import.

## 1. What AidFlow is

AidFlow is a lab-scale web application for a CS-353 Information Security semester project
(NUST SEECS). It models an NGO donation supply chain: donor pledge, supplier purchase,
warehouse stock, distribution to beneficiaries. Its purpose is to demonstrate security
controls that protect Confidentiality, Integrity and Availability (CIA):

- Confidentiality: AES-256-GCM encryption of beneficiary fields and backups, HTTPS/TLS with
  certificates from the project's own CA, role-based access control with least privilege,
  optional TOTP for admins.
- Integrity: SHA-256 hash of every supplier receipt, RSA digital signatures on distribution
  acknowledgments, hash-chained append-only audit log.
- Availability: encrypted scheduled backups with a timed restore, rate limiting, lockout.
  Targets: max downtime 4 h, max data loss (RPO) 24 h, full restore within 2 h.

Everything runs in Docker on a developer laptop with SYNTHETIC data only. It is never
deployed with real beneficiary data. A risk assessment (NIST SP 800-30) and two policies
(Access Control; Backup and Recovery) complete the project.

## 2. Stack and how to run

Python 3.11 (Docker) / FastAPI / SQLAlchemy 2 / Alembic / PostgreSQL 16 / Pydantic v2 /
bcrypt / PyJWT (HS256) / pytest + httpx. Frontend: React 18 + Vite + React Router +
Tailwind + Vitest + Testing Library. Infrastructure: Docker Compose, nginx (TLS).

```
cp .env.example .env                       # replace every CHANGE_ME; never commit .env
./scripts/dev_self_signed_cert.sh          # TEMPORARY cert until the CA-issued one exists
./scripts/dev.sh up                        # https://localhost ; API docs /api/docs
docker compose run --rm backend alembic upgrade head
docker compose run --rm backend python -m app.create_admin <name>
./scripts/dev.sh test                      # backend (pytest) + frontend (vitest)
python scripts/permission_sweep.py         # route x role sweep (needs backend deps)
./scripts/backup.sh --actor <admin>       # encrypted backup (W-04); restore.sh checks it in a scratch DB
```

The backend container mounts ONLY ./backend (at /app). Anything the container must run
(seed, verify scripts) lives under backend/app/ and runs as `python -m app.<name>`.
Backend tests run on in-memory SQLite, so models must use portable types (JSON not JSONB).

## 3. Repository map

```
backend/app/main.py            FastAPI app; every route is under /api
backend/app/api/               routers: auth, health, users, ..., beneficiaries, distributions (mount new ones in api/__init__.py)
backend/app/core/              config.py (settings from env), errors.py (AppError), permissions.py
                               (THE capability table), rate_limit.py, security.py (bcrypt, JWT)
backend/app/models/            user.py, token_denylist.py (register every model in __init__.py)
backend/app/schemas/           Pydantic models; pagination.py defines Page[T]
backend/app/services/          audit.py (hash chain, verify_chain), auth.py, users.py, pagination.py,
                               crypto.py (AES-GCM fields), signing.py (RSA-PSS primitives)
backend/app/db/                base.py (Base), session.py (get_db)
backend/app/create_admin.py    first admin, hidden password prompt
backend/app/verify_audit.py    audit chain check (SEC-08): python -m app.verify_audit
backend/app/backup.py          backups CLI (W-04): python -m app.backup create|list|latest|verify|decrypt|check
backend/app/tests/             pytest suite (244 tests passed on the merged tree)
backend/alembic/versions/      0001 users+denylist, 0002 login lockout, 0003 all tables, 0004 distribution 'completed' (next: 0005)
frontend/src/api/client.js     apiFetch: the only place that talks to the backend
frontend/src/auth/             AuthContext, ProtectedRoute, permissions.js (mirror of backend
                               table), navigation.js (menu entries)
frontend/src/pages/            Login, Dashboard, Users, Health, Forbidden, NotFound
frontend/src/test-utils.jsx    mockApi, json, apiError, page helpers for page tests
nginx/                         aidflow.conf, snippets/ (TLS 1.2/1.3, security headers)
scripts/                       dev.sh, dev_self_signed_cert.sh, generate_certificates.sh (CA),
                               permission_sweep.py, check_no_private_keys.sh, check_tls.sh, test_*.sh,
                               backup.sh, restore.sh (W-04, documentation/backup_restore.md)
documentation/                 HANDOFF.md, testing_report.md, sec10_tls_evidence.md, audit_chain.md, backup_restore.md, cryptography.md, evidence/
secrets/                       git-ignored; only README.md is tracked
```

Ignore unless a task names them: frontend/node_modules, backend/.pytest_cache,
documentation/evidence/, package-lock.json.

## 4. Roles and the permission matrix

Roles: admin, warehouse, field, auditor (CHECK constraint on users.role). Endpoints never
test role names. They use `Depends(require_capability("<capability>"))`. The table is
backend/app/core/permissions.py; a hand-kept mirror is frontend/src/auth/permissions.js; the
expected matrix is in backend/app/tests/test_permissions.py. Change all three together.

| Capability | Roles |
|---|---|
| manage_users | admin |
| edit_donations | admin |
| view_donations | admin, warehouse, auditor |
| manage_procurement (suppliers, purchases, receipt upload) | warehouse |
| view_purchases, verify_receipt_hash | admin, warehouse, auditor |
| record_stock_movements (IN / adjust) | warehouse |
| view_inventory | admin, warehouse, field, auditor |
| register_beneficiary | admin, field |
| assign_beneficiary | admin |
| view_beneficiary | admin, field (own assigned only), auditor |
| sign_distribution (create/sign, own only) | field |
| verify_distribution_signature | admin, field, auditor |
| view_audit_log | admin, auditor |
| view_certificates | admin, field (own only), auditor |
| revoke_certificates, manage_backups | admin |

Beneficiary PII visibility (BENEFICIARY_PII): admin masked, field full (own people),
auditor none. Helpers: OWN_ONLY, is_own_only (permissions.py). Unknown role = no access.

## 5. Conventions already in the code (copy them)

- Errors: `raise AppError(status, "CODE", "message")` -> body `{"error": {"code", "message"}}`.
  Never return raw exceptions or submitted values.
- Lists: `params: PageParams = Depends()`, `paginate(db, select(M).order_by(M.id), ...)`,
  `response_model=Page[Out]`. order_by is required.
- Routers: one file per module in api/, `APIRouter(prefix=..., tags=[...])`, capability
  dependency on every route, mounted in api/__init__.py. See api/users.py.
- Schemas: Create models use `ConfigDict(extra="forbid")`; Out models use from_attributes.
- Models: `Mapped[...]`, named CheckConstraints, `_utcnow` default, timezone-aware DateTime.
- Audit: `audit.record(db, action, *, actor_id, target, outcome="success", details=None)`
  is called after every state change. It appends a hash-chained row to audit_logs and
  COMMITS (so failure records survive the error that follows); pass `commit=False` only to
  keep it inside your own single transaction (app.seed). Never put passwords, tokens,
  hashes, keys or PII in details. Tests that only check the call keep using a spy on
  audit.record. Design: documentation/audit_chain.md.
- Tests: copy the fixtures in tests/test_permissions.py (StaticPool SQLite engine, one user
  per role, create_access_token, get_db override). SEC-01 (test_security.py) fails any route
  without an auth dependency; deliberately public routes go in PUBLIC_ROUTES.
- Frontend: copy pages/Users.jsx (paging, ErrorAlert, apiFetch). Add the route in App.jsx
  inside `<ProtectedRoute capability="...">`, add an entry in auth/navigation.js only after
  the page exists, test with mockApi from test-utils.jsx.
- Migrations: Alembic only, revision ids are 4 digits ("0001"), one reviewed migration per
  change, working downgrade.

## 6. Non-negotiable rules

1. No secrets, keys, certificates or .env in Git (scripts/check_no_private_keys.sh).
2. Authorization by capability; server-side checks always; UI hiding is cosmetic.
3. Every state-changing endpoint calls the audit service. 401/403 denials are not audited yet
   (known limitation).
4. Money is NUMERIC(12,2) / Decimal, never float. Quantities are integers.
5. No hard deletes on donations, purchases, stock_movements, distributions or audit_logs: use
   status columns. stock_movements and audit_logs are append-only (no UPDATE/DELETE).
6. Schema changes only through Alembic migrations; the lead reviews them.
7. Validate all input (Pydantic, allow-lists, size limits); file names never come from clients.
8. Synthetic data only; no real PII in the repo, tests or screenshots.
9. Passwords: bcrypt cost 12, 12 to 72 bytes. Login limiter is in-process (one worker only).
10. Lab-only security tools (Hashcat, John, ZAP, nmap) run against our own lab stack only.

## 7. Status

Updated 2026-12-05 (see AidFlow_Progress_Report.docx). "In-process" = pytest on SQLite, not the
Docker stack. None of the 2026-12-05 work has been run on the Docker stack.

| Area | Status |
|---|---|
| Docker, FastAPI and React skeletons, health, error format | Done |
| JWT login/logout, bcrypt, user management, token denylist | Done |
| Permission matrix, SEC-01/02/03/11, lockout, permission sweep | Done and tested (sweep: 45 routes, PASS) |
| Frontend shell: login, route guards, Users page, Dashboard | Done; plus Donations, Suppliers, Purchases, Inventory pages |
| nginx HTTPS | Done; CA-issued certificate via generate_certificates.sh (2026-12-08); client_max_body_size 6m on /api/ |
| Schema doc, API contracts, models beyond users, migration 0003 | Done (drafts; D1-D16 unconfirmed; 0003 verified on local PostgreSQL, not Docker) |
| Donations, procurement, inventory, receipts | In progress: core backend + pages built and tested in-process; deactivate routes, receipt list/get, donation_receipt/adjustment_damage endpoints, purchases.donation_id missing |
| Seed script (app.seed), sha256_file helper | Done |
| Beneficiaries, AES-GCM field encryption | In progress (2026-12-08): services/crypto.py, register/list/get/assign API and Beneficiaries page built and tested in-process; PATCH and deactivate wait for Q6 |
| Distributions, RSA signatures | Distributions built and tested (2026-12-09, S-02): create/list/get/update/cancel/complete API and Distributions page; complete writes OUT movements in one transaction, over-distribution 409 STOCK_TOO_LOW with stock unchanged (parallel test passed on local PostgreSQL); migration 0004 adds status `completed` (D6 revised, confirm). Reads limited to the field officer until Q6. RSA signing: primitives `services/signing.py` (RSA-PSS SHA-256, canonical_json) built and SEC-07-tested 2026-12-10; acknowledgment endpoints and officer key storage (S-03) not started, wait on D2/D3/Q6 |
| CA, certificates, CRL, mTLS | CA script, pki.is_valid, certificate list/get/revoke + CRL built and tested (2026-12-08, documentation/pki.md); issue endpoint and cert-login wait for Q6/Q2; mTLS is I-03 |
| Real audit log and hash chain | Built and tested (2026-12-09, W-02): audit.record writes chained rows under a PostgreSQL advisory lock; GET /audit-logs, POST /audit-logs/verify, python -m app.verify_audit; documentation/audit_chain.md. SEC-08 passed on local PostgreSQL, Docker run pending. Audit page (frontend) not built |
| Backups and timed restore | Scripts built (2026-12-09, W-04): scripts/backup.sh (pg_dump in the db container, AES-256-GCM with BACKUP_KEY, SHA-256, aidflow_backups volume, backups row + audit) and scripts/restore.sh (verify, restore into a scratch DB, row counts + audit chain match, timed steps); documentation/backup_restore.md, decisions B1-B8. Real run on Docker/PostgreSQL 16 (Linux) passed; not yet run on Windows Git Bash. Backup API/page and timed SEC-12 restore are I-04/R-05 (Rabia) |
| Admin TOTP (pyotp is installed) | Not started (lowest priority) |
| Risk assessment (documentation/risk/) | In progress: draft, scores are starting values for team review |
| Access Control Policy, Backup and Recovery Policy | Not started |
| Password-cracking lab (LAB-HASH) | In progress: script done, cracking runs NOT YET RUN |

SEC evidence: SEC-01, 02, 03, 11 PASSED in-process; SEC-04 and SEC-06 NOT YET RUN on Docker (app-level
evidence only); SEC-10 dry run passed on a throwaway stack (team run pending, documentation/pki.md); SEC-08 passed on local PostgreSQL 16 (Docker stack run pending, documentation/audit_chain.md); SEC-05 app-level checks pass (2026-12-10; Docker run pending); SEC-07 passed at app level on the signing primitives (2026-12-10; API run waits on S-03); SEC-12 NOT YET RUN; SEC-09 undefined in the repository.

## 8. Planned data model (owners agree details in the schema workshop)

users, token_denylist (exist). Planned: donors, donations, suppliers, purchases,
purchase_items, inventory_items (quantity_on_hand), receipts (sha256, stored_filename),
stock_movements (IN/OUT + reason), beneficiaries (encrypted fields, assigned_officer_id),
distributions, distribution_items, acknowledgments (versioned, signature, certificate_id),
certificates (serial, status), audit_logs (prev_hash, entry_hash), backups.

## 9. Design defaults (change only by team decision, recorded in api_contracts.md)

- Distributions: draft -> completed (stock OUT, services/distributions.complete) -> signed (S-03, no
  stock movement), or draft -> cancelled. Completed rows are corrected, never cancelled (D13).
- Stock: quantity_on_hand is changed ONLY by `services/stock.apply_movement`, which also
  writes the stock_movements row; callers commit once. OUT uses a conditional UPDATE
  (`WHERE quantity_on_hand >= :q`) so stock never goes negative; failure is 409 STOCK_TOO_LOW.
- Receipts: files in a Docker volume at /data/receipts (setting receipt_dir), PDF/PNG/JPEG
  only, 5 MB, magic-byte check, server-generated name, SHA-256 stored at upload.
- Field encryption: AES-256-GCM, random 12-byte nonce, key from FIELD_ENCRYPTION_KEY
  (base64 of 32 random bytes: `openssl rand -base64 32`), output `v1:` + base64(nonce +
  ciphertext + tag); the optional `context` (table.column) is bound as AAD so ciphertext
  cannot be moved between fields.
- Signing: RSA-PSS (SHA-256) with the officer's certificate key; acknowledgment is a
  canonical JSON payload; corrections create a new version, never an overwrite.
- Audit chain: entry_hash = SHA-256(prev_hash + canonical entry); appended under a lock.

## 10. Function signatures other code will call (create them exactly like this)

```
services/integrity.py  sha256_file(path: str | Path, chunk_size: int = 1 << 20) -> str
services/stock.py      apply_movement(db, item_id, movement_type, quantity, *, reason,
                                      user_id, reference_id=None) -> None   # caller commits
services/crypto.py     encrypt_field(plaintext: str, *, context: str = "") -> str
                       decrypt_field(token: str, *, context: str = "") -> str
                       (decrypt raises ValueError on tampered or malformed input)
services/signing.py    sign(private_key_pem: bytes, payload: bytes) -> bytes
                       verify(certificate_pem: bytes, payload: bytes, signature: bytes) -> bool
                       canonical_json(data) -> bytes   # sorted keys, no spaces, no floats (SEC-07)
services/pki.py        is_valid(db, serial: str) -> bool   # active, not expired, not in CRL
services/audit.py      record(db, action, *, actor_id, target, outcome="success", details=None)
                       (optional keyword commit=True; app.seed passes False)
                       verify_chain(db, from_id=None, to_id=None) -> {valid, checked, first_bad_id, head_hash}
services/backups.py    create_backup(db, source, *, actor_id) -> dict      # source = pg_dump stream + OK marker
                       verify_backup(db, filename, *, actor_id) -> {ok, hash_match, decrypts, ...}
                       check_restore(db, scratch, filename, *, actor_id, scratch_db, steps=None) -> dict
                       (BackupError on failure; see documentation/backup_restore.md, "For I-04")
```

The handoff guide calls some of these "frozen stubs"; in the merged tree only audit.py
exists. Create the others with exactly these signatures so callers never change.

## 11. Security tests (evidence goes in documentation/testing_report.md)

SEC-01 unauthenticated 401 (done); SEC-02 wrong role 403 (done); SEC-03 only bcrypt hashes
stored (done); SEC-11 rate limit 429 (done); SEC-04 beneficiary fields encrypted at rest and
officer sees own only; SEC-05 tampered ciphertext refused (500 DECRYPTION_FAILED, logged, audited); SEC-07 modified signed acknowledgment fails RSA-PSS verification; SEC-06
receipt hash detects a changed file; SEC-08 audit chain detects tampering; SEC-10 TLS with the
CA-issued certificate; SEC-12 timed restore. SEC-09 is not described in the repo; ask. The
objectives of SEC-04 to 08 and 12 are inferred from tickets; confirm in the Implementation Plan.

## 12. Definition of done (every task)

1. Tests written first and passing: `./scripts/dev.sh test` (or `pytest` / `npm test`).
2. New routes use require_capability; `python scripts/permission_sweep.py` re-run, report
   committed to documentation/evidence/permission_sweep.md.
3. Audit call on every state change; no secrets in the diff.
4. Docs updated (README section, documentation/*.md); evidence entry if a SEC test applies.
5. Branch feature/<ticket>-short-name off develop; pull request with the template; never push
   to main.

## 13. Known limitations (do not "fix" silently)

Denied requests are not audited; the login limiter is per-process memory; there is no admin
unlock for a locked account (locks expire after 15 minutes); nginx blanks the
X-SSL-Client-Verify and X-SSL-Client-S-DN headers until mTLS is implemented (I-03); the
backend holds the intermediate CA key (read-only) to sign the CRL (documentation/pki.md);
the audit chain can be rebuilt by someone with full database control, and rows cut off its
end are only caught with `verify_audit --expect-head` (documentation/audit_chain.md);
backups are manual, have one key version, cover the database only (not receipt files or
secrets/), and restore only into a scratch database so far (documentation/backup_restore.md).
