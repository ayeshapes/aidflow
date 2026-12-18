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
cp .env.example .env                       # replace every CHANGE_ME in the VALUE lines; never commit .env
./scripts/generate_certificates.sh init    # CA (root passphrase); then: ... server  -> nginx cert
#   (or ./scripts/dev_self_signed_cert.sh   TEMPORARY 30-day cert if the CA step is not possible)
./scripts/dev.sh up                        # https://localhost (Windows: https://127.0.0.1, see below)
docker compose run --rm backend alembic upgrade head
docker compose run --rm backend python -m app.seed [--demo-data]   # admin1, warehouse1, field1, auditor1
#   (or: python -m app.create_admin <name> for the first admin only)
./scripts/dev.sh test                      # backend (pytest) + frontend (vitest) inside Docker
python scripts/permission_sweep.py         # route x role sweep (needs backend deps; see script docstring for Docker form)
./scripts/backup.sh --actor <admin>        # encrypted backup (W-04); restore.sh checks it in a scratch DB
```

The backend container mounts ONLY ./backend (at /app). Anything the container must run
(seed, verify scripts) lives under backend/app/ and runs as `python -m app.<name>`.
Backend tests run on in-memory SQLite, also when run inside the Docker container, so models
must use portable types (JSON not JSONB). PostgreSQL-only behaviour (advisory lock, real
concurrency, DB roles) is not covered by `dev.sh test` and needs a live-stack check.

Windows (Docker Desktop + Git Bash, no WSL distro) notes, verified 2026-12-12:
- Work in Git Bash from /d/aidflow. The key-scan hook is a COPY, not a symlink:
  `cp scripts/check_no_private_keys.sh .git/hooks/pre-commit && chmod +x .git/hooks/pre-commit`.
- `localhost` can resolve to IPv6 (::1) first and get "connection reset" even though the stack is
  healthy. Use `https://127.0.0.1` (the server certificate has IP:127.0.0.1 in its names) and
  `./scripts/check_tls.sh secrets/pki/root_ca.crt 127.0.0.1` (host is the 2nd argument).
- Git Bash hidden prompts can fail inside openssl. Pass the root CA passphrase through the
  environment for one command: `read -rs ROOT_CA_PASSPHRASE; export ROOT_CA_PASSPHRASE;
  ./scripts/generate_certificates.sh init; unset ROOT_CA_PASSPHRASE`.
- Docker needs drive D: shared (Settings > Resources > File sharing). `dev.sh up` prints
  "still contains CHANGE_ME placeholders" while a comment line mentions the word; harmless.
- Prefix `MSYS_NO_PATHCONV=1` to docker commands that mount host paths (permission sweep).
- An interrupted image pull ("short read ... unexpected EOF") is a network problem; rerun
  `./scripts/dev.sh up` or `docker pull <image>` (images: postgres:16, nginx:1.27-alpine,
  python:3.11-slim, node:20).

## 3. Repository map

```
backend/app/main.py            FastAPI app; every route is under /api
backend/app/api/               routers: auth, health, users, donors, donations, suppliers, items, purchases,
                               receipts, inventory, certificates, beneficiaries, distributions, acknowledgments, audit_logs
                               (mount new ones in api/__init__.py)
backend/app/core/              config.py (settings from env), errors.py (AppError), permissions.py
                               (THE capability table), rate_limit.py, security.py (bcrypt, JWT)
backend/app/models/            user, token_denylist, donor, donation, supplier, inventory_item, purchase,
                               purchase_item, receipt, stock_movement, beneficiary, distribution,
                               distribution_item, acknowledgment, certificate, audit_log, backup
                               (register every model in __init__.py)
backend/app/schemas/           Pydantic models; pagination.py defines Page[T]
backend/app/services/          audit.py (hash chain, verify_chain), auth.py, users.py, pagination.py,
                               crypto.py (AES-GCM fields), signing.py (RSA-PSS primitives), pki.py,
                               certificates.py, integrity.py (sha256_file), stock.py (apply_movement),
                               donations.py, suppliers.py, items.py, purchases.py, receipts.py,
                               beneficiaries.py, distributions.py, backups.py
backend/app/db/                base.py (Base), session.py (get_db)
backend/app/create_admin.py    first admin, hidden password prompt
backend/app/seed.py            dev users (one per role) + optional demo data: python -m app.seed [--demo-data]
backend/app/verify_audit.py    audit chain check (SEC-08): python -m app.verify_audit
backend/app/verify_receipts.py receipt hash check (SEC-06)
backend/app/officer_keys.py    protect an officer key under their login password (python -m app.officer_keys protect)
backend/app/pki_admin.py       register an officer certificate in the DB: python -m app.pki_admin register
backend/app/backup.py          backups CLI (W-04): python -m app.backup create|list|latest|verify|decrypt|check
backend/app/tests/             pytest suite (35 test files; last full Docker run 1586 passed, 2 skipped on 2026-12-13)
backend/alembic/versions/      0001 users+denylist, 0002 login lockout, 0003 all tables, 0004 distribution 'completed', 0005 purchases.donation_id (next: 0006)
frontend/src/api/              client.js (apiFetch: the only place that talks to the backend), errors.js
frontend/src/auth/             AuthContext, ProtectedRoute, permissions.js (mirror of backend
                               table), navigation.js (menu entries)
frontend/src/components/       Layout.jsx, ErrorAlert.jsx
frontend/src/pages/            Login, Home, Dashboard, Users, Donations, Suppliers, Purchases, Inventory,
                               Beneficiaries, Distributions, Health, Forbidden, NotFound
                               (Audit, Certificates and Backups pages built)
frontend/src/test-utils.jsx    mockApi, json, apiError, page helpers for page tests
nginx/                         aidflow.conf, snippets/ (TLS 1.2/1.3, security headers)
scripts/                       dev.sh, dev_self_signed_cert.sh, generate_certificates.sh (CA),
                               permission_sweep.py, check_no_private_keys.sh, check_tls.sh, test_*.sh,
                               backup.sh, restore.sh (W-04, documentation/backup_restore.md),
                               hash_comparison.py, risk_heatmap.py
documentation/                 HANDOFF.md, api_contracts.md, database_schema.md, testing_report.md,
                               sec10_tls_evidence.md, audit_chain.md, backup_restore.md, cryptography.md,
                               pki.md, how_to_guard_endpoints.md, CHANGES_*.md, risk/, evidence/
secrets/                       git-ignored; only README.md is tracked (pki/ holds the CA, officer keys)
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

The observed matrix (68 role/capability checks, 0 mismatches) is printed at the end of the
pytest run. Distribution READS (GET /distributions, /{id}) use `verify_distribution_signature`
(plan P1-06): admin and auditor see all, a field officer only their own.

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
- Audit: `audit.record(db, action, *, actor_id=None, target=None, outcome="success",
  details=None, commit=True)` is called after every state change. It appends a hash-chained
  row to audit_logs and COMMITS (so failure records survive the error that follows); pass
  `commit=False` only to keep it inside your own single transaction (app.seed). Never put
  passwords, tokens, hashes, keys or PII in details. Tests that only check the call keep using
  a spy on audit.record. Design: documentation/audit_chain.md.
- Tests: copy the fixtures in tests/test_permissions.py (StaticPool SQLite engine, one user
  per role, create_access_token, get_db override). SEC-01 (test_security.py) fails any route
  without an auth dependency; deliberately public routes go in PUBLIC_ROUTES there.
- Frontend: copy pages/Users.jsx (paging, ErrorAlert, apiFetch). Add the route in App.jsx
  inside `<ProtectedRoute capability="...">`, add an entry in auth/navigation.js only after
  the page exists, test with mockApi from test-utils.jsx.
- Migrations: Alembic only, revision ids are 4 digits ("0001"), one reviewed migration per
  change, working downgrade.

## 6. Non-negotiable rules

1. No secrets, keys, certificates or .env in Git (scripts/check_no_private_keys.sh; install it
   as the pre-commit hook, see section 2).
2. Authorization by capability; server-side checks always; UI hiding is cosmetic.
3. Every state-changing endpoint calls the audit service. 401/403 denials are not audited yet
   (known limitation).
4. Money is NUMERIC(12,2) / Decimal, never float. Quantities are integers.
5. No hard deletes on donations, purchases, stock_movements, distributions or audit_logs: use
   status columns. stock_movements and audit_logs are append-only (no UPDATE/DELETE); this is
   enforced in application code only until the database role from plan P1-07 exists.
6. Schema changes only through Alembic migrations; the lead reviews them.
7. Validate all input (Pydantic, allow-lists, size limits); file names never come from clients.
8. Synthetic data only; no real PII in the repo, tests or screenshots.
9. Passwords: bcrypt cost 12, 12 to 72 bytes, no other composition rules
   (schemas/user.py validate_password_policy). Login limiter is in-process (one worker only).
10. Lab-only security tools (Hashcat, John, ZAP, nmap) run against our own lab stack only.

## 7. Status

Updated 2026-12-14. "In-process" = pytest on SQLite (also when run inside the Docker backend
container). "Live stack" = the Docker Compose stack with PostgreSQL behind nginx.

**Docker baseline, 2026-12-12 (Windows, Docker Desktop, Git Bash):** the stack starts (db healthy,
backend, frontend, nginx); migrations applied; seed run; /api/health answers through nginx (use
127.0.0.1, section 2). `./scripts/dev.sh test`: backend pytest 1327 passed, 2 skipped (the two
permission-sweep script tests skip because scripts/ is not mounted in the container); RBAC matrix 68
checks, 0 mismatches; frontend vitest 214 passed, 3 skipped (14 files). Script tests pass:
test_check_no_private_keys, test_f02_config, test_a05_config, test_backup_scripts,
test_generate_certificates; test_check_tls ran with its end-to-end part SKIPPED (no nginx binary
on the host). The permission sweep report in documentation/evidence/ was last regenerated 2026-12-13
(78 routes, 390 checks, 0 mismatches).

| Area | Status |
|---|---|
| Docker, FastAPI and React skeletons, health, error format | Done; runs on the Docker stack (2026-12-12) |
| JWT login/logout, bcrypt, user management, token denylist | Done |
| Permission matrix, SEC-01/02/03/11, lockout, permission sweep | Done and tested (pytest: 68 matrix checks, 0 mismatches) |
| Frontend shell: login, route guards, Users page, Dashboard | Done; plus Donations, Suppliers, Purchases, Inventory, Beneficiaries, Distributions pages |
| nginx HTTPS | Done; CA-issued certificate via generate_certificates.sh; client_max_body_size 6m on /api/. SEC-10 live run done 2026-12-12 (14 passed, 1 not verifiable) |
| Schema doc, API contracts, models, migrations 0001 to 0006 | Done (D1-D16 and Q2-Q16 confirmed 2026-12-14; Q1 submission date still to be filled in) |
| Donations, procurement, inventory, receipts | Core backend + pages built and tested. Deactivate routes for donors/suppliers/items built 2026-12-13 (P1-04, `POST /{id}/deactivate` with `{reason}`, `tests/test_deactivate.py`; tests pass in Docker). P1-01 (purchases.donation_id) and P1-03 (`POST /inventory/donation-receipts`, `POST /inventory/damage`) built 2026-12-13, `tests/test_stock_receipts.py`; confirm with `./scripts/dev.sh test`. P1-02 built 2026-12-13: `GET /purchases/{id}/receipts`, `GET /receipts/{id}` with `last_verify` read from the audit log (no new columns, receipts stay append-only), `tests/test_receipt_reads.py`. |
| Seed script (app.seed), sha256_file helper | Done |
| Beneficiaries, AES-GCM field encryption | Built and tested: services/crypto.py, register/list/get/assign API, Beneficiaries page. PATCH and deactivate built 2026-12-13 (P1-05, `tests/test_beneficiary_update.py`; PATCH = `register_beneficiary` and own rows only, deactivate = admin via `assign_beneficiary`, no body). |
| Distributions, RSA signatures | Distributions built and tested (S-02). **Signing built and tested in-process 2026-12-12 (S-03, Phase 2 P2-01 to P2-05, P2-07):** `POST /distributions/{id}/signing-payload`, `POST /distributions/{id}/sign` (body `{password}`; server-held officer key encrypted under the officer's login password, `services/officer_keys.py`, `python -m app.officer_keys protect`), `GET /distributions/{id}/acknowledgments`, `POST /acknowledgments/{id}/verify`; completed -> signed, no stock movement; API-level SEC-07 in `tests/test_sec07_api.py`; details in `documentation/signing.md` (D7 revised: key custody server-side). SEC-07 run on the live stack 2026-12-12 with officer field1 (documentation/evidence/SEC-07/live_*). Signing UI on the Distributions page (sign, history, verify; read-only for admin and auditor) tested with mocks; browser walk-through pending. Corrections (P2-06) built 2026-12-13, API only. MISSING: second officer, live revocation check |
| CA, certificates, CRL, mTLS | CA script, pki.is_valid, certificate list/get/revoke + CRL built and tested (documentation/pki.md); CA created on the dev laptop 2026-12-12. The intermediate CRL's nextUpdate is 2027-01-11 (30-day CRL): regenerate if the demo is later. **mTLS (nginx client-certificate verification) and certificate login were cut (Phase 6 not built, decision 2026-12-18, demo and submission 2026-12-21)**; nginx still blanks the X-SSL-Client-* headers. Certificates page added 2026-12-13 |
| Real audit log and hash chain | Built and tested: audit.record writes chained rows under a PostgreSQL advisory lock; GET /audit-logs, POST /audit-logs/verify, python -m app.verify_audit; documentation/audit_chain.md. SEC-08 passed on local PostgreSQL; live chain verify passed 2026-12-13 (344 entries, documentation/evidence/SEC-08). Audit and Certificates pages and app/tests/test_audit_coverage.py (static check) added 2026-12-13 |
| Backups and timed restore | Scripts (W-04) and API (I-04: GET/POST /backups, verify, restore into a scratch database) plus Backups page. postgresql-client-16 is in backend/Dockerfile. Real backup and restore passed on a local PostgreSQL 16. SEC-12 timed restore passed, median of 3 runs 1.363 s (1398 of 1398 rows; documentation/evidence/SEC-12). BACKUP_KEY copy kept off the laptop. Note for P1-07: the restore needs a role with CREATEDB (decision B8) |
| Append-only database role (stock_movements, audit_logs) | Built 2026-12-13 (P1-07): migration 0006 (role aidflow_app, no UPDATE/DELETE/TRUNCATE on the two tables), app/db_role.py, APP_DATABASE_URL in compose, `./scripts/dev.sh migrate` runs migrations as the owner. Tested on PostgreSQL 16 and on the live stack 2026-12-13 (documentation/evidence/P1-07). The role has CREATEDB for the test restore (B8) |
| Admin TOTP (pyotp is installed) | Not started (lowest priority) |
| Risk assessment (documentation/risk/) | In progress: draft, scores are starting values for team review |
| Access Control Policy, Backup and Recovery Policy | Not started |
| Password-cracking lab (LAB-HASH) | In progress: script done, cracking runs NOT YET RUN |

SEC evidence: SEC-01, 02, 03, 11 PASSED (pytest, in-process, rerun inside Docker 2026-12-12);
SEC-04, SEC-05, SEC-06 pass at app level (in-process), live-stack runs pending; SEC-07 also passed on the live stack;
SEC-07 live-stack run passed 2026-12-12; SEC-08 passed on local PostgreSQL 16 and on the live stack 2026-12-13;
SEC-10 live run 2026-12-12: 14 passed, 1 not verifiable (3DES); SEC-12 passed 2026-12-13;
SEC-09 undefined in the repository.

## 8. Planned data model (owners agree details in the schema workshop)

users, token_denylist, donors, donations, suppliers, purchases, purchase_items, inventory_items
(quantity_on_hand), receipts (sha256, stored_filename), stock_movements (IN/OUT + reason),
beneficiaries (encrypted fields, assigned_officer_id), distributions, distribution_items,
acknowledgments (versioned, signature, certificate_id), certificates (serial, status),
audit_logs (prev_hash, entry_hash), backups: all exist (migration 0003). Migration 0005
(2026-12-13) added purchases.donation_id.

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
  canonical JSON payload; corrections create a new version, never an overwrite. The private key is
  server-held, encrypted under the officer's login password (documentation/signing.md).
- Audit chain: entry_hash = SHA-256(prev_hash + canonical entry); appended under a lock.
- Secrets: BACKUP_KEY and FIELD_ENCRYPTION_KEY exist only in .env. Keep a copy outside the
  laptop (password manager or USB): without BACKUP_KEY no backup opens, without
  FIELD_ENCRYPTION_KEY encrypted beneficiary data is unreadable. Never regenerate them on a
  database that already holds data.

## 10. Function signatures other code will call

```
services/integrity.py  sha256_file(path: str | Path, chunk_size: int = 1 << 20) -> str
services/stock.py      apply_movement(db, item_id, movement_type, quantity, *, reason,
                                      user_id, reference_id=None, note=None) -> None   # caller commits
services/crypto.py     encrypt_field(plaintext: str, *, context: str = "") -> str
                       decrypt_field(token: str, *, context: str = "") -> str
                       (decrypt raises ValueError on tampered or malformed input)
services/signing.py    sign(private_key_pem: bytes, payload: bytes) -> bytes
                       verify(certificate_pem: bytes, payload: bytes, signature: bytes) -> bool
                       canonical_json(data) -> bytes   # sorted keys, no spaces, no floats (SEC-07)
services/pki.py        is_valid(db, serial: str) -> bool   # active, not expired, not in CRL
services/audit.py      record(db, action, *, actor_id=None, target=None, outcome="success",
                              details=None, commit=True)
                       verify_chain(db, from_id=None, to_id=None) -> {valid, checked, first_bad_id, head_hash}
services/backups.py    create_backup(db, source, *, actor_id, directory=None) -> dict   # source = pg_dump stream + OK marker
                       verify_backup(db, filename, *, actor_id, ...) -> {ok, hash_match, decrypts, ...}
                       check_restore(db, scratch, filename, *, actor_id, scratch_db, steps=None) -> dict
                       (BackupError on failure; see documentation/backup_restore.md, "For I-04")
```

All of these exist in the tree. Keep the signatures stable so callers never change.

## 11. Security tests (evidence goes in documentation/testing_report.md)

SEC-01 unauthenticated 401 (done); SEC-02 wrong role 403 (done); SEC-03 only bcrypt hashes
stored (done); SEC-11 rate limit 429 (done); SEC-04 beneficiary fields encrypted at rest and
officer sees own only; SEC-05 tampered ciphertext refused (500 DECRYPTION_FAILED, logged, audited);
SEC-07 modified signed acknowledgment fails RSA-PSS verification; SEC-06 receipt hash detects a
changed file; SEC-08 audit chain detects tampering; SEC-10 TLS with the CA-issued certificate;
SEC-12 timed restore. SEC-09 is not described in the repo; ask. The objectives of SEC-04 to 08
and 12 are inferred from tickets; confirm in the Implementation Plan.

## 12. Definition of done (every task)

1. Tests written first and passing: `./scripts/dev.sh test` (or `pytest` / `npm test`).
2. New routes use require_capability; `python scripts/permission_sweep.py` re-run, report
   committed to documentation/evidence/permission_sweep.md.
3. Audit call on every state change; no secrets in the diff.
4. Docs updated (README section, documentation/*.md); evidence entry if a SEC test applies.
5. Branch feature/<ticket>-short-name off develop; pull request with the template; never push
   to main. (Solo, time-boxed work may commit to develop if it is not protected.)

## 13. Known limitations (do not "fix" silently)

Denied requests are not audited; the login limiter is per-process memory; there is no admin
unlock for a locked account (locks expire after 15 minutes); nginx blanks the
X-SSL-Client-Verify and X-SSL-Client-S-DN headers until mTLS is implemented (I-03); the
backend holds the intermediate CA key (read-only) to sign the CRL (documentation/pki.md);
the audit chain can be rebuilt by someone with full database control, and rows cut off its
end are only caught with `verify_audit --expect-head` (documentation/audit_chain.md);
backups are manual, have one key version, cover the database only (not receipt files or
secrets/), and restore only into a scratch database so far (documentation/backup_restore.md);
`dev.sh test` runs on SQLite, so PostgreSQL-specific behaviour is not covered by it; on the
Windows dev laptop `localhost` resets and `127.0.0.1` must be used (section 2); the
append-only rule for stock_movements and audit_logs is enforced by the database role when APP_DATABASE_URL is set.
