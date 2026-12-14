# AidFlow handoff

Updated 2026-12-14. AGENTS.md holds the detailed status table; this is the short version.

## Built and on `develop`
Auth, RBAC, login protection, HTTPS; donations, suppliers, purchases, receipts, inventory,
beneficiaries (encrypted), distributions with RSA signing, verification and corrections;
certificates and revocation; hash-chained audit log; backups with test restore; restricted
database role. Frontend pages for these, including Audit log, Certificates and Backups.

## Setting up
Follow README "First-time setup", but run migrations with `./scripts/dev.sh migrate` (it uses the
database owner; needed again after a database reset). `APP_DATABASE_URL` in `.env` turns on the
restricted role. Officer keys: `documentation/signing.md`. Backups: `documentation/backup_restore.md`.

## Not built
Admin TOTP, certificate login (nginx mTLS), the security dashboard, and a restore over the live
database. See AGENTS.md for open policy documents and live security-test runs.
