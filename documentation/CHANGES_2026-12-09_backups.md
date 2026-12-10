# Warisha's stream: encrypted backups and restore check (W-04)

Built 2026-12-09 on `develop` at 4caa7bf (S-01, F-07, PKI, Git Bash fixes, W-02 audit chain,
S-02 distributions). No migration (the `backups` table exists from 0003), no new route, no
permission change, no frontend change.

W-04 "done when" (Implementation Plan): **restore reproduces row counts**. Shown on a real
Docker stack with PostgreSQL 16: 18 tables, 59/59 rows, 0 differences, audit chain intact and
ending at the backup's head ([evidence/W-04/e2e_run.txt](evidence/W-04/e2e_run.txt)).

## What changed

New
- `scripts/backup.sh`: `./scripts/backup.sh --actor <admin>` runs pg_dump inside the db container
  and pipes it to the backend, which encrypts it (AES-256-GCM, `BACKUP_KEY`), stores two SHA-256
  hashes, counts every table's rows and writes the file to the `aidflow_backups` volume.
  `./scripts/backup.sh list` lists backups.
- `scripts/restore.sh`: `./scripts/restore.sh --actor <admin> [file|latest]` verifies the file
  (hash, decryption, dump hash), restores it into a scratch database (`aidflow_restore_check`),
  compares row counts, highest ids and the audit chain with the backup's manifest, times every
  step, and drops the scratch database (`--keep` to keep it, `--json` for R-05).
- `scripts/test_backup_scripts.sh`: 23 checks with a fake `docker` (no Docker needed).
- `backend/app/services/backups.py`: file format, streaming AES-GCM, `create_backup`,
  `verify_backup`, `decrypt_to`, `check_restore`, `table_stats`, `latest_completed`. These are the
  hook for the I-04 API.
- `backend/app/backup.py`: `python -m app.backup create|list|latest|verify|decrypt|check`.
- `backend/app/tests/test_backups.py`: 72 tests.
- `documentation/backup_restore.md`: how to use it, design, Git Bash notes, "For I-04 and R-05",
  decisions B1 to B8, limitations.
- `documentation/evidence/W-04/`: the end-to-end run and the script-test output.

Changed
- `docker-compose.yml`: named volume `aidflow_backups` mounted on the backend at `/data/backups`.
- `backend/app/core/config.py`: setting `backup_dir` (default `/data/backups`).
- `.env.example`: comment on the `BACKUP_KEY` format (value line unchanged).
- `documentation/api_contracts.md`: D16 revised (BACKUP_KEY hex, binary format, manifest); note
  under Backups that the routes are I-04 and which audit entries the scripts write.
- `documentation/database_schema.md`: as-built note under `backups`.
- `documentation/testing_report.md`: SEC-12 summary row and a "W-04 backup and restore" section.
- `AGENTS.md`, `README.md`: status, map, commands, signatures, limitations.

Audit: every backup, verify and restore check writes `backup_create`, `backup_verify` or
`backup_restore` (`details.mode = "scratch"`) through `audit.record()`, success or failure.
No key, PII or data values go into details.

## Test results (this build)
- Backend pytest in Docker against PostgreSQL 16 (what `./scripts/dev.sh test` runs):
  **1265 passed, 2 skipped** (was 1193 passed, 2 skipped; +72 new).
- `bash scripts/test_backup_scripts.sh`: 23 passed.
- Real run (Linux, Docker 29.9.3, postgres:16): backup, restore check and 5 negative cases
  (wrong key, flipped bit, changed restored data, pg_dump failure, non-admin actor) as expected;
  `verify_audit` afterwards: chain intact.
- Frontend: no file changed (214 passed on develop).
- Permission sweep: no route added, report unchanged.
- `check_no_private_keys.sh`: OK.
- **Not run: Windows Git Bash.** The scripts pass no host paths and use `-T` everywhere, but please
  run the commit plan's Step 5 on Windows before pushing.

## Open (team decisions, not guessed; details in backup_restore.md)
- B1: key name and format stay `BACKUP_KEY` = 64 hex (D16 said `BACKUP_ENCRYPTION_KEY`, base64).
- B2: binary backup format instead of the D3 text token.
- B3: pg_dump runs in the db container; an API (I-04) needs pg_dump in the backend image or a
  backup service. Rabia and Ayesha to choose.
- B4: no migration; duration, dump hash and row counts live in the manifest and the audit entry.
- B5: scratch restore audited as `backup_restore` with `mode: "scratch"`.
- B6: row counts are taken right after the dump; concurrent writes show as a mismatch.
- B7: copying backups and keys off the laptop belongs in the Backup and Recovery Policy (not written yet).
- B8: the restricted DB role (Step 0) must not get CREATEDB; restore keeps using POSTGRES_USER.
