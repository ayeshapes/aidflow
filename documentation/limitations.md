# AidFlow Limitations

Owner: not named in the repository for this document (the team should confirm).
Written 2026-12-15 against `main` at merge `2fed6a3`. All data in AidFlow is synthetic
(`AGENTS.md` section 1 and section 6 rule 8).
Related: `AGENTS.md` sections 7 and 13, `documentation/access_control_policy.md` section 13,
`documentation/backup_recovery_policy.md` section 10, `documentation/testing_report.md`
("Observations and limitations"), `documentation/cryptography.md` section 7,
`documentation/audit_chain.md`, `documentation/pki.md` section 7, `documentation/signing.md` ("Limits"),
`documentation/risk/`.

**Where this list came from.** Section 7 of the status report "What Is Done and What Is Left" and item
P9-06 of the plan "AidFlow: What Is Left" were not among the files available when this was written
(only the repository zip and the Access Control Policy were). The list therefore starts from the
limitation lists the repository already holds (the documents above), plus the four items the team
cut, and **each entry was checked against the code**. Nothing here is checked against the status report
or the plan: compare this file with section 7 and P9-06 and add any item that is only there
(section 8, item 1).

**How to read this document.** Paths are relative to the repository root. Test files are under
`backend/app/tests/`.

- **Status** `Confirmed` = the limitation was seen in code, configuration or a recorded evidence file
  named in the Evidence column. `NOT CONFIRMED` = it could not be confirmed in the code (repeated in
  [section 8](#8-entries-that-could-not-be-confirmed)).
- **Risk** = the nearest entry in `documentation/risk/risk_register.csv` (R01 to R10). `none` = no
  register entry fits. The register's scores are marked "starting values, team to confirm" there, and no
  entry names these limitations directly, so the match is the nearest one, not an official link.
- Results quoted from the repository are *recorded*; they were not re-run.

AidFlow is a lab-scale project, not a production deployment (`AGENTS.md` section 1). Several limits below
are accepted for that reason; the one-line reason says so where the repository does.

## 1. Items the team cut

| ID | Limitation | Reason (one line) | Risk | Evidence | Status |
|---|---|---|---|---|---|
| L-01 | **Certificate login and nginx mTLS (ticket I-03) are not built.** Login is by password only; certificates are used for signing, not for authentication. | Cut by the team; the repository calls it "the next PKI ticket" and blocks the issue and login routes on decisions Q6 and Q2. | R07 | `backend/app/api/auth.py` has only `login`, `logout`, `me`; `backend/app/api/certificates.py` (docstring); `documentation/pki.md` sections 7 and 8; `documentation/api_contracts.md` D14 | Confirmed |
| L-02 | **Admin TOTP (second factor) is not built.** `pyotp` is in the requirements but nothing uses it; the D15 login flow is design only. | Cut by the team; `AGENTS.md` section 7 lists it as "Not started (lowest priority)". | R09, R08 (`documentation/risk/treatment_plan.md` TP-11, TP-12 name it) | `backend/requirements*.txt` (`pyotp`); no TOTP route or column in `backend/app/`; `documentation/api_contracts.md` D15 | Confirmed |
| L-03 | **There is no security dashboard.** The page called Dashboard is a landing page (who you are, health, links for your role). It shows no security metrics. | Cut by the team; `documentation/HANDOFF.md` lists "the security dashboard" under "Not built". | none | `frontend/src/pages/Dashboard.jsx` (header comment); `documentation/HANDOFF.md` | Confirmed |
| L-04 | **No spy-based audit test (plan ticket I-05).** The audit check is static: it proves each state-changing route can reach `audit.record`, not that every branch writes exactly one row. "Exactly one entry" is proved route by route in the feature tests. | A spy needs a valid body and state for every changing route, which the permission sweep (dummy ids, empty bodies) cannot supply (decision 2026-12-15, in the test file's docstring). | R10 (audit completeness; nearest) | `backend/app/tests/test_audit_coverage.py` (docstring); `AGENTS.md` section 5 | Confirmed. The *reason* is quoted from that docstring; the reasons for L-01 to L-03 are not written in the repository beyond what the evidence column says. |

## 2. Authentication and access control

| ID | Limitation | Reason (one line) | Risk | Evidence | Status |
|---|---|---|---|---|---|
| L-05 | Denied requests (401, 403) are not audited. The outcome value `denied` exists but nothing writes it. | Not implemented; a probing authenticated user leaves no trace. | none | `backend/app/services/audit.py` (`OUTCOMES`); `backend/app/api/audit_logs.py`; `documentation/testing_report.md` limitation 1; `AGENTS.md` section 6 rule 3 | Confirmed |
| L-06 | The login rate limiter keeps its counters in process memory: it resets on restart, and N workers give N times the limit. | Fine for the single-process compose command; shared storage is not built. | R09 | `backend/app/core/rate_limit.py` (docstring); `docker-compose.yml` (one uvicorn process) | Confirmed |
| L-07 | The signing and correction screens re-check the password but are not covered by the per-IP rate limit; only the account lockout limits guessing there. | The limiter is called only from `login`. | R09 | `backend/app/services/acknowledgments.py`; `backend/app/api/auth.py` | Confirmed |
| L-08 | Anyone who knows a username can lock that account (admin included) for 15 minutes with 5 bad guesses, and an admin cannot unlock it early. | Lockout is automatic and there is no unlock route; the repository does not say the team accepts this. | R09 | `backend/app/services/auth.py` (`MAX_FAILED_LOGINS`, `LOCKOUT_DURATION`); `backend/app/api/users.py` (no unlock route) | Confirmed |
| L-09 | There is no way to change or reset a password, and no expiry, history, breached-password check or forced change at first login. | Not built; a forgotten or exposed password has no remedy through the application. | R08, R09 | `backend/app/api/auth.py` and `users.py` (no such routes); `documentation/access_control_policy.md` section 7 | Confirmed |
| L-10 | Password strength against cracking is not measured: the password-cracking lab has not been run. | Script written, runs not done. | R08 (TP-10) | `documentation/evidence/password_cracking.md`; `AGENTS.md` section 7 | Confirmed (status is as recorded; not re-run) |
| L-11 | Tokens are HS256 JWTs signed with one shared secret. The code requires `JWT_SECRET` to be set but not to be long or random. There is no refresh token. | Simple lab design. | R06 | `backend/app/core/config.py` (`jwt_secret: str`, no strength check); `backend/app/core/security.py` | Confirmed |
| L-12 | Each account has exactly one role; there are no custom roles. | Single `users.role` column. | none | `backend/app/models/user.py` | Confirmed |
| L-13 | Deactivating a user or changing their role does not revoke their certificates or reassign their beneficiaries. | Manual admin steps. | none | `backend/app/api/users.py`; `backend/app/services/users.py`; `documentation/access_control_policy.md` section 6 | Confirmed |
| L-14 | Donor email and phone and supplier contact data are shown in full to every role that can read them. Only beneficiary data is redacted by role. | The `BENEFICIARY_PII` rules cover beneficiaries only. | none | `backend/app/schemas/donor.py`; `backend/app/schemas/supplier.py`; `backend/app/core/permissions.py` | Confirmed |
| L-15 | An admin sees beneficiary PII masked but can still create and edit any beneficiary record. | `admin` holds `register_beneficiary`, which reaches every row. | R04 | `backend/app/core/permissions.py`; `backend/app/services/beneficiaries.py` (`update`) | Confirmed |

## 3. Data protection and keys

| ID | Limitation | Reason (one line) | Risk | Evidence | Status |
|---|---|---|---|---|---|
| L-16 | Two beneficiaries' values in the same column can be swapped by someone with database write access and both still decrypt. | The encryption context names the column, not the row; fixing it needs a migration. | R04 | `backend/app/services/beneficiaries.py` (context `beneficiaries.<column>`); `documentation/cryptography.md` section 7 | Confirmed |
| L-17 | The field-encryption key and the backup key sit in `.env` on the same machine as the data. | No key manager or HSM in a lab build; encryption protects a stolen file or backup, not a compromised host. | R06 | `docker-compose.yml`; `documentation/cryptography.md` section 7 | Confirmed |
| L-18 | There is no key rotation. Field keys have no version handling beyond `v1:` tokens, and backups have one key version (`v1`). | Rotation procedure is planned, not written. | R06 (TP-08) | `backend/app/services/backups.py` (`KEY_VERSION`); `documentation/cryptography.md` section 7; `documentation/risk/treatment_plan.md` TP-08 | Confirmed |
| L-19 | Encrypted fields cannot be searched by value. | A blind index was not built. | none | `documentation/cryptography.md` section 7 | Confirmed (doc; not re-checked in every query) |
| L-20 | `scripts/check_no_private_keys.sh` looks only for PEM private-key headers. It does not catch `BACKUP_KEY`, `JWT_SECRET` or other hex secrets; `.gitignore` is the only guard for `.env`. | The script's pattern covers PEM keys only. | R06 | `scripts/check_no_private_keys.sh` (`PATTERN`); `.gitignore` | Confirmed |
| L-21 | The nginx Content-Security-Policy allows `'unsafe-inline'` scripts and styles. | Needed by the Swagger page and the current frontend build (reason not written in the repository). | none | `nginx/aidflow.conf` | Confirmed (fact); reason NOT CONFIRMED |
| L-22 | nginx has no request-rate limit (`limit_req`); only the login limiter exists. | Not configured. | R09 ("request flooding") | `nginx/` (no `limit_req`); `documentation/access_control_policy.md` section 8 | Confirmed |
| L-23 | The compose file runs uvicorn with `--reload` and `--forwarded-allow-ips=*`, a development setting. The backend publishes no host port, so it is reachable only through nginx. | Lab-only configuration. | none | `docker-compose.yml` line 31 | Confirmed. Behaviour behind the real nginx was not re-checked (NOT CONFIRMED). |

## 4. Integrity, audit and signatures

| ID | Limitation | Reason (one line) | Risk | Evidence | Status |
|---|---|---|---|---|---|
| L-24 | Someone with full database control can rebuild the audit chain, and rows cut off its end are caught only by `verify_audit --expect-head` with a head hash kept outside the database. | The hash is public and unkeyed; keeping the head hash elsewhere is manual (decision A3). | R10 | `documentation/audit_chain.md` limitations 1, 2 and A3; `backend/app/verify_audit.py` | Confirmed |
| L-25 | Append-only protection of `audit_logs` and `stock_movements` in the database holds only when `APP_DATABASE_URL` is set; otherwise application code alone enforces it. The database owner can always change rows. | The restricted role is optional configuration. | R10, R03 | `docker-compose.yml`; `backend/alembic/versions/0006_append_only_app_role.py`; *recorded* `documentation/evidence/P1-07/update_denied.txt` | Confirmed. Whether the lab runs as that role: NOT CONFIRMED. |
| L-26 | Officer signing keys are held by the server, encrypted under the officer's login password; a server compromise plus a guessed password exposes them. They are not hardware-backed. | Browser-side signing was judged too large for the lab. | R10 | `documentation/signing.md` ("Limits"); `backend/app/services/officer_keys.py` | Confirmed |
| L-27 | A distribution needs one officer's signature; there is no second-officer (dual) signature. | Not built. | R10 | `AGENTS.md` section 7; `documentation/signing.md` | Confirmed |
| L-28 | `AGENTS.md` section 7 lists a "live revocation check" as missing. The code does check the certificate (database, dates and the CRL file) at signing and at verification. What "live" refers to is not defined anywhere. | Unclear in the source. | R07 | `backend/app/services/acknowledgments.py` (`pki.is_valid`); `backend/app/services/pki.py` | **NOT CONFIRMED** (what is missing) |
| L-29 | The backend holds the intermediate CA key (read-only mount, unencrypted on disk) so it can regenerate the CRL; a backend compromise could issue certificates under that intermediate. | Revocation regenerates the CRL in the same step (D14); the root stays offline. | R06, R07 | `documentation/pki.md` section 7; `docker-compose.yml` | Confirmed |
| L-30 | The intermediate CRL lasts 30 days. If nobody revokes anything or runs `refresh-crl` within that time, every officer certificate is refused and nobody can sign. Its `nextUpdate` was 2027-01-11 when last recorded. | Fail-closed design. | R07 | `backend/app/services/pki.py` (`_crl_allows`); `backend/app/core/config.py` (`pki_crl_days`); `AGENTS.md` section 7 | Confirmed |
| L-31 | No OCSP; the CRL is the only revocation channel. The server certificate is not in the certificates table and cannot be revoked through the API. There is no API to issue certificates. | Enough for a lab; issuing is by script (decision Q6 open). | R07 | `documentation/pki.md` sections 7 and 8; `backend/app/api/certificates.py` | Confirmed |
| L-32 | The signing screen on the Distributions page has not had a browser walk-through. | Tested with mocks only. | R10 | `AGENTS.md` section 7 ("browser walk-through pending"); `frontend/src/pages/Distributions.test.jsx` | Confirmed (as recorded) |

## 5. Backup and recovery

Detail and evidence are in `documentation/backup_recovery_policy.md`. All entries below were checked
against `backend/app/services/backups.py`, `backend/app/services/backup_api.py`, `scripts/backup.sh`,
`scripts/restore.sh` and `docker-compose.yml` when that policy was written.

| ID | Limitation | Reason (one line) | Risk | Evidence | Status |
|---|---|---|---|---|---|
| L-33 | Backups are manual; there is no scheduler. | Scheduling is on the cut list (Plan 11, as written in `backup_restore.md`; the plan was not available here). | R05 | `documentation/backup_restore.md` ("Limitations"); no scheduler in the files above | Confirmed |
| L-34 | No backup file is copied off the machine, and the backup volume is on the same laptop as the database. | Left to the policy (decision B7); no mechanism built. | R05 | `docker-compose.yml`; `documentation/backup_restore.md` B7 | Confirmed. Whether anyone copied files by hand: NOT CONFIRMED. |
| L-35 | The backup covers the database only: receipt files and `secrets/` (CA, officer keys, CRL) are not in it. | Separate volume and folder; not built. | R05 | `docker-compose.yml` (`aidflow_receipts`); `documentation/backup_restore.md` | Confirmed |
| L-36 | There is no live restore, only a restore check into a scratch database. A restore would roll `audit_logs` back to the backup's point. | Not built (decision Q8 records the audit consequence). | R05 | `documentation/backup_restore.md`; `documentation/HANDOFF.md`; `documentation/api_contracts.md` Q8 | Confirmed |
| L-37 | No retention period and no pruning: backup files and rows accumulate. | Not defined or built. | R05 | `backend/app/models/backup.py`; no delete code | Confirmed |
| L-38 | The restore time (median 1.363 s, 1398 of 1398 rows) is for a small synthetic dataset restored into a scratch database. The 24 h data-loss and 4 h downtime targets are not measured. | Only the timed restore was run. | R05 | `documentation/evidence/SEC-12/three_runs.txt` (*recorded*) | Confirmed (as recorded; not re-run) |
| L-39 | The scripts' `--actor` is a username, not a login: host access is enough to act as any admin. | The command line has no password prompt. | none | `backend/app/backup.py` (`_actor_id`) | Confirmed |
| L-40 | Only one backup or restore runs at a time, enforced by a lock in one process's memory. | Single-process deployment. | none | `backend/app/services/backup_api.py` (`_busy`) | Confirmed in code; no test found (NOT CONFIRMED by test) |

## 6. Testing and evidence

| ID | Limitation | Reason (one line) | Risk | Evidence | Status |
|---|---|---|---|---|---|
| L-41 | `./scripts/dev.sh test` runs on in-memory SQLite, so PostgreSQL-only behaviour (advisory lock, real concurrency, database roles, backups) is not covered by it. | Test design; PostgreSQL checks are separate runs. | none | `AGENTS.md` section 2 and section 13 | Confirmed |
| L-42 | Live-stack runs of SEC-04, SEC-05 and SEC-06 are recorded as pending; they pass at application level only. | Not yet run on the Docker stack. | R04, R02 | `AGENTS.md` section 7 | Confirmed (as recorded) |
| L-43 | SEC-10 (TLS) was 14 passed, 1 not verifiable (3DES, needs an OpenSSL that offers it). | Tooling limit on the test machine. | R07 (TP-09) | `AGENTS.md` section 7; `documentation/sec10_tls_evidence.md` | Confirmed (as recorded) |
| L-44 | SEC-09 is not defined anywhere in the repository. | Not described in the source documents. | none | `AGENTS.md` section 11 | Confirmed |
| L-45 | The scripts and several checks were run on Linux or on the Windows baseline of 2026-12-12; a real backup and restore on Windows Git Bash is not recorded. On that laptop `localhost` can reset and `127.0.0.1` must be used. | Environment difference. | none | `documentation/backup_restore.md`; `AGENTS.md` section 2 and section 7 | Confirmed |
| L-46 | The permission sweep calls every route with dummy ids and empty bodies, so it shows allow or deny per role, not that the allowed call would succeed. | Sweep design. | none | `backend/app/tests/test_permission_sweep.py`; `documentation/evidence/permission_sweep.md` (e.g. `POST /api/backups` allowed shows 409) | Confirmed |

## 7. Documents that disagree with the code

These are not weaknesses in the system, but a reader of the project documents will be misled.

| ID | Document says | Code or evidence says | Status |
|---|---|---|---|
| L-47 | `documentation/testing_report.md` summary rows for SEC-04, 05, 06, 08 and 12 read "NOT YET RUN". | `AGENTS.md` section 7 records SEC-08 live (2026-12-13) and SEC-12 (2026-12-13, three runs in `documentation/evidence/SEC-12/three_runs.txt`). | Confirmed. The table needs refreshing. |
| L-48 | `documentation/risk/risk_register.csv` R05 says "no backup built yet"; the asset register and risk register call the key `BACKUP_ENCRYPTION_KEY`. | Backups are built; the key is `BACKUP_KEY` (`.env.example`). | Confirmed |
| L-49 | `documentation/audit_chain.md` limitation 3 says the restricted database role "is not in the repository yet" and limitation 4 says the restore entry is "not built yet". | Migration `0006` and `backend/app/db_role.py` exist; backups and restore entries exist. | Confirmed |
| L-50 | `README.md` (lines 8 and 16) describes nginx as "HTTPS/mTLS". | mTLS is not built (L-01). | Fixed 2026-12-18 (README now says HTTPS) |
| L-51 | `.github/pull_request_template.md` asks for role checks "(`require_roles`)". | Endpoints must use `require_capability` and may not name roles (`backend/app/tests/test_permissions.py::test_endpoints_do_not_hard_code_roles`, as cited in the Access Control Policy). | Confirmed (template text); test name not re-read here |
| L-52 | `documentation/risk/` scores and "mitigation" columns are draft starting values. | `AGENTS.md` section 7: "In progress: draft". | Confirmed |

## 8. Entries that could not be confirmed

1. **Status report section 7 and plan item P9-06** were not available (header). Items that appear only
   there are missing from this list. The list of cuts (L-01 to L-04) is the one you gave; no other cut
   item was written in the files I had.
2. **Reasons for the cuts L-01 to L-03** are not written in the repository (L-04's is). Add the team's
   reason if the report needs it.
3. **L-21 reason** (why `'unsafe-inline'` is allowed) is not written anywhere.
4. **L-23 and L-06 behind the real nginx:** the client address used by the limiter was read from
   configuration only.
5. **L-25:** whether the lab database runs as the restricted role depends on `APP_DATABASE_URL` in `.env`.
6. **L-28:** what the "live revocation check" in `AGENTS.md` section 7 refers to.
7. **L-34:** whether any backup file was copied off the machine by hand.
8. **L-40:** the single-process lock has no test.
9. **Recorded results** (SEC runs, the 2026-12-13 permission sweep, `three_runs.txt`) were quoted, not
    re-run.
10. **Risk column:** the match to R01 to R10 is the nearest entry, not an official link, and the risk
    scores themselves are starting values.

## 9. Final state on 2026-12-18: evidence not run on the live stack

- SEC-04, SEC-05 and SEC-06 were run on 2026-12-18 inside the backend container against the real PostgreSQL database (`scripts/run_live_evidence.sh`, files `documentation/evidence/SEC-0N/live_*.txt`). They call the API in-process; they do not go through nginx and HTTPS.
- SEC-09 (revocation check with `openssl verify -crl_check`) was not run on a live stack.
- The two timed clean-database runs (`reset_demo.sh`) and the screen-recorded end-to-end run were not done; no reset script exists.
- The forged-header script (`scripts/test_forged_headers.sh`) was not run against nginx on 2026-12-18.
- Phase 6 (nginx client certificates, certificate login) and Phase 7 (second factor) were cut on 2026-12-18 (demo and submission 2026-12-21); see L-01.
- The final test run (1586 backend, 225 frontend tests passed) used a fresh database created on 2026-12-18; the earlier CA and certificates are not on this machine.
