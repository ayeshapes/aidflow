# Documentation versus code: inconsistencies found on 2026-12-15

Checked against `main` at merge `2fed6a3`. "Changed" rows were fixed in this documentation pass; "Not changed"
rows were left on purpose, with the reason. Each row names the file where the code or evidence was read.

## Changed

| # | document | said | code or evidence says | read in |
|---|---|---|---|---|
| 1 | signing.md | `generate_certificates.sh officer` "needs the root CA passphrase" | the officer certificate is signed by the intermediate, which has no passphrase; the script asks only for a .p12 password | `scripts/generate_certificates.sh` (`cmd_officer`, `ca_sign "$INT"`) |
| 2 | signing.md, AGENTS.md §7 | corrections are "API only" | the Distributions page has a correction form | `frontend/src/pages/Distributions.jsx` (`Correct`), `pages/PlanGaps.test.jsx` |
| 3 | AGENTS.md §7 | "MISSING: second officer, live revocation check" | a second synthetic officer's certificate was revoked live: 200, signing 422, verify "revoked" | `documentation/evidence/SEC-07/revoke_*.png` |
| 4 | AGENTS.md §7 | issue endpoint and cert-login "wait for Q6/Q2" | decided 2026-12-14: no issue endpoint; pre-login routes not built | `documentation/api_contracts.md` "Plan questions decided" |
| 5 | AGENTS.md §7 | Access Control Policy and Backup and Recovery Policy "Not started" | both files exist, dated 2026-12-15 | `documentation/access_control_policy.md`, `backup_recovery_policy.md` |
| 6 | AGENTS.md §7, §11 | SEC-08 "passed on the live stack" | the live screenshot shows only an intact chain; no live tamper output | `documentation/evidence/SEC-08/live_chain_verify.png` |
| 7 | AGENTS.md §3 | 35 test files; migrations up to 0005 "(next: 0006)" | 39 `test_*.py` files; migration 0006 exists | `backend/app/tests/`, `backend/alembic/versions/0006_append_only_app_role.py` |
| 8 | AGENTS.md §3 | services list without acknowledgments.py, officer_keys.py, backup_api.py; no db_role.py | all four files exist | `backend/app/services/`, `backend/app/db_role.py` |
| 9 | AGENTS.md §1 | "encrypted scheduled backups", "optional TOTP for admins" | no scheduler; TOTP not built (§13 of the same file says backups are manual) | `backend/app/api/backups.py`; `backend/app/models/user.py` |
| 10 | HANDOFF.md | "Built and on `develop`"; short "Not built" list | the upload is `main`; several API features have no page | `frontend/src/pages/` |
| 11 | README.md | nginx "HTTPS/mTLS" (twice) | no `ssl_verify_client`; client-certificate headers blanked | `nginx/aidflow.conf`, `nginx/snippets/proxy_common.conf` (also limitations.md L-50) |
| 12 | README.md | Windows needs WSL2 | Git Bash without WSL is the verified set-up | `AGENTS.md` §2 |
| 13 | README.md | set-up ends at `docker compose up`; seed "after `alembic upgrade head`"; `dev.sh test` = backend only | `dev.sh migrate` exists and sets the app role; `dev.sh test` runs pytest and vitest | `scripts/dev.sh` |
| 14 | README.md | frontend pages: Login, Users, Dashboard, 403, 404 | twelve pages | `frontend/src/App.jsx` |
| 15 | database_schema.md | "draft for the schema workshop", tables "planned" | all 17 tables exist (0001 to 0006) | `backend/app/models/`, `backend/alembic/versions/` |
| 16 | database_schema.md | owner module `services/procurement.py` | no such file; suppliers.py, purchases.py, receipts.py, items.py | `backend/app/services/` |
| 17 | database_schema.md | no `created_at` on purchase_items, receipts, distribution_items, acknowledgments, certificates | all five have it | the five model files; migration 0003 |
| 18 | database_schema.md | payload includes `certificate_serial`, `previous_payload_sha256` | payload is distribution_id, version, beneficiary_id, officer_id, items, signed_at | `services/acknowledgments.build_payload` |
| 19 | database_schema.md | no `ck_backups_completed_fields`; no `purchases.donation_id` in the ER diagram; TOTP columns drawn as existing | constraint exists; column exists (0005); TOTP columns do not exist | `models/backup.py`, `models/purchase.py`, `models/user.py` |
| 20 | api_contracts.md | 401 code `UNAUTHENTICATED` | `UNAUTHORIZED` | `backend/app/core/errors.py` (`DEFAULT_CODES`) |
| 21 | api_contracts.md | "Every route requires `sign_distribution`" (Distributions) | reads use `verify_distribution_signature` | `backend/app/api/distributions.py` |
| 22 | api_contracts.md | beneficiary edit and deactivate "see Needs a decision" | built (P1-05) | `backend/app/api/beneficiaries.py` |
| 23 | api_contracts.md | backup routes: no errors on POST /backups; verify 404 unnamed; "routes will call" the services | POST can answer 409 INVALID_STATE and 503 BACKUP_UNAVAILABLE; 404 is NOT_FOUND; routes are built | `backend/app/services/backup_api.py` |
| 24 | api_contracts.md | "each state-changing request writes exactly one entry"; action list without auth, user and seed actions | restore writes backup_verify and backup_restore; login_success, login_failure, account_locked, logout, user_create, role_change, user_activate, user_deactivate, seed_* exist | `api/auth.py`, `api/users.py`, `app/seed.py`, `services/backups.py` |
| 25 | api_contracts.md | TOTP and cert-login routes not marked; "Needs a decision" although decided | none is built; decided 2026-12-14 | `backend/app/api/` |
| 26 | api_contracts.md | corrections: no SIGNING_KEY_UNAVAILABLE, no audit details | both in the code | `services/acknowledgments.py`, `api/distributions.py` |
| 27 | testing_report.md | title "ticket A-04", date 27 Nov; SEC-07 "API run waits on S-03"; SEC-08, SEC-10, SEC-12 "not yet run"; "No screenshots" | later runs and screenshots exist | `documentation/evidence/` |
| 28 | pki.md | written before signing; did not say what an expired CRL does to verify, or that refresh-crl is not audited | `certificate_status` reports `revoked` on any `is_valid` failure; `_refresh` writes no audit entry | `services/acknowledgments.py`, `app/pki_admin.py` |
| 29 | risk/ (all files) | R04, R05, R07, R10 "not built"; A02 key on the officer device; A24 temporary self-signed cert; A28 `BACKUP_ENCRYPTION_KEY` | built and tested; key server-held; CA-issued cert; variable is `BACKUP_KEY` | evidence files; `docker-compose.yml`; `.env.example` |
| 30 | `scripts/test_risk_heatmap.py`, `scripts/risk_heatmap.py` | test pinned `status == "starting values, team to confirm"`; heatmap subtitle said the same | changed with the register (two code lines; see the final message) | |

## Not changed

| # | where | inconsistency | why left |
|---|---|---|---|
| 31 | `documentation/evidence/SEC-12/timed_restore.png` vs `three_runs.txt` | screenshot is backup #1, 1101 rows, 0.967 s; the text file is backup #2, 1398 rows, three runs | evidence files are not edited; noted in testing_report.md SEC-12. Take a screenshot of a backup #2 run |
| 32 | AGENTS.md §3, §7 | "last full Docker run 1586 passed, 2 skipped" and "1327 passed ... vitest 214 passed" | no output file in the repository; kept as the author's record, marked not verified |
| 33 | AGENTS.md §7 | CRL nextUpdate 2027-01-11 | the CRL file is in `secrets/` (not in the upload); not verifiable |
| 34 | `services/acknowledgments.certificate_status` | an expired or unreadable CRL is reported as `revoked` | code change; listed in pki.md open questions |
| 35 | `app/pki_admin.py` `_refresh` | refresh-crl changes the CRL but writes no audit entry, while `register` does | code change; listed in pki.md open questions |
| 36 | api_contracts.md | auth, users and health routes are not documented there | decision Q10 keeps them in the code and README only |
| 37 | `frontend/src/pages/Home.jsx` | not imported anywhere | code; dead file |
| 38 | `frontend/src/pages/` | no controls for item create/edit, PATCH edits, deactivate (donors, suppliers, items, beneficiaries), donation receipts, damage | code; listed in HANDOFF.md and frontend_walkthrough.md |
| 39 | sec10_tls_evidence.md | banner says the sample output is from a TEMPORARY self-signed certificate and is "not SEC-10 evidence" | not in this task's list; the CA-issued run is in `evidence/sec10/` (testing_report.md SEC-10). Update the banner |
| 40 | audit_chain.md | says the restricted database role is "not in the repository yet" | not in this task's list; migration 0006 exists (also limitations.md L-49) |
| 41 | limitations.md L-50 | README "HTTPS/mTLS" | fixed in README by this pass; close L-50 |
| 42 | `CHANGES_warisha_pki.md`, `documentation/CHANGES_*.md` | Q2 and Q6 open, older test counts, W-02/W-04 "not started" | historical change notes, dated; not rewritten |
| 43 | backup_restore.md | names people as owners (Warisha, Rabia) while the risk files use roles | not in this task's list |
| 44 | `.env.example` | no `PKI_CRL_DAYS` | the default (30) applies; documented in pki.md §5 |
