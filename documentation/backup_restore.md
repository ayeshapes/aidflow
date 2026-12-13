# Backups and restore (ticket W-04)

Owner: Warisha (backup/restore scripts). Built 2026-12-09 on `develop` at 4caa7bf.
Related: Implementation Plan 5.4, decision D16 (as revised below), SEC-12 (Rabia, with Warisha),
R-05 and I-04 (Rabia). The Backup and Recovery Policy (D-docs) is a separate document, not written here.

W-04 "done when": **restore reproduces row counts**. Shown in
[evidence/W-04/e2e_run.txt](evidence/W-04/e2e_run.txt): 18 tables, 59 rows backed up, restored into
a scratch database, 0 tables differ, audit chain intact and ending at the same head.

## How to use it

The stack must be running (`./scripts/dev.sh up`) and migrated. `--actor` is the username of an
active admin (the only role with `manage_backups`): the `backups` row and the audit entries name them.

```bash
./scripts/backup.sh --actor admin1              # one encrypted backup
./scripts/backup.sh list                        # all backups, newest first
./scripts/restore.sh --actor admin1             # restore the newest into a scratch DB and check it
./scripts/restore.sh --actor admin1 aidflow_20261209T101500Z.pgdump.enc   # a named one
./scripts/restore.sh --actor admin1 --keep      # keep the scratch DB to look at it
./scripts/restore.sh --actor admin1 --json      # last line is the check result as JSON (R-05)
```

Exit codes: 0 OK, 1 the backup or the check failed, 2 wrong arguments or actor.
The live database is never changed by `restore.sh` (only audit entries are added).

`.env` must have `BACKUP_KEY` = 64 hex characters (`openssl rand -hex 32`). It is checked when a
backup command runs, not when the app starts. **Keep a copy of BACKUP_KEY and of
FIELD_ENCRYPTION_KEY outside the laptop** (for example in the team's password manager): without
BACKUP_KEY no backup can be opened, and without FIELD_ENCRYPTION_KEY the restored beneficiary
fields cannot be read. They must never be stored next to the backups or in Git.

## What happens

### Backup (`scripts/backup.sh`)

```
db container                         backend container (one-off, docker compose run --rm -T)
pg_dump --format=custom  ──pipe──►   python -m app.backup create --actor admin1
  && printf "<OK marker>"              1. check the stream starts with PGDMP and ends with the marker
                                       2. AES-256-GCM encrypt in 1 MiB chunks -> <name>.partial (0600)
                                          SHA-256 of the plaintext dump on the way
                                       3. SHA-256 of the encrypted file
                                       4. count rows and highest id of every table (one REPEATABLE
                                          READ snapshot), note the audit chain head
                                       5. rename to <name>, write <name>.json (the manifest)
                                       6. INSERT backups row (completed) + audit backup_create
```

- pg_dump runs **in the db container** (postgres:16), so client and server versions always match and
  the backend image needs no change. Nothing is decrypted or written on the host.
- The OK marker is printed only if pg_dump exits 0 (`pg_dump ... && printf ...`). A dump that stops
  half way never ends with it, so it is refused instead of being stored as completed. A refused or
  failed backup leaves no file, and writes a `failed` row and a `backup_create` failure entry.
- Files go to the `aidflow_backups` Docker volume at `/data/backups` (setting `BACKUP_DIR`), a volume
  of its own, not the database volume (Plan 5.4).

### Restore check (`scripts/restore.sh`)

| Step | Where | What |
|---|---|---|
| 1 verify | backend | SHA-256 of the file against the `backups` row (or the manifest if there is no row), full decryption with GCM tag check, SHA-256 of the dump against the manifest. Writes `backup_verify`. Stops here on any mismatch. |
| 2 create_db | db | `dropdb --if-exists --force` and `createdb` the scratch database (default `aidflow_restore_check`, never the live one) |
| 3 pg_restore | backend → db | `python -m app.backup decrypt <file>` piped into `pg_restore --no-owner --no-privileges --exit-on-error` |
| 4 check | backend | Row count and highest id of every table against the manifest; restored audit chain valid and ending at the head recorded at backup time; one beneficiary name decrypts with `FIELD_ENCRYPTION_KEY` (the value is never shown); how many rows the live database has gained since the backup. Writes `backup_restore` with `details.mode = "scratch"` and the step times. |
| 5 drop | db | drop the scratch database (skipped with `--keep`) |

Every step is timed (`date +%s.%N` in Git Bash). The times are printed and stored in the
`backup_restore` audit entry, so the restore duration is measured, not claimed (Plan 5.4).
"live rows since" in the output is the data that restoring this backup now would lose (RPO evidence).
Right after a backup it shows `backups: 1` and `audit_logs: 2`: the backup's own row and the
`backup_create` and `backup_verify` entries, which by design are not inside the backup.

### Encrypted file format (version 1)

```
AIDFLOW-BACKUP 1\n
{"alg":"AES-256-GCM","context":"backups","created_at":"...","filename":"...","format":1,"key_version":"v1"}\n
12-byte random nonce | ciphertext | 16-byte GCM tag
```

The first two lines are the GCM additional authenticated data: changing the header (for example
the file name inside it) fails decryption like any changed byte. Names are server-generated
(`aidflow_YYYYMMDDTHHMMSSZ.pgdump.enc`, `-1`, `-2` in the same second) and every command accepts
only that pattern, so no path can be passed in.

### Manifest (`<file>.json`, next to the backup)

Both SHA-256 values and sizes, the backup duration, the audit head (id, hash), and
`{"rows", "max_id"}` per table. No key, no PII, no data values. The same numbers (without
`max_id`) are in the hash-chained `backup_create` audit entry, so changing the manifest later is
detectable by comparing it with that entry.

## Git Bash on Windows

- No host path is ever passed to a container (pg_dump writes to a pipe, files live in a Docker
  volume), and the scripts set `MSYS2_ARG_CONV_EXCL="*"` on MINGW/MSYS, so path conversion cannot
  change any argument. No `openssl` on the host is needed (it could not do AES-GCM files anyway:
  `openssl enc` has no AEAD mode).
- Every `docker compose run` / `exec` uses `-T` (no TTY), which keeps the binary dump intact in the
  pipe and avoids "the input device is not a TTY" in mintty.
- `restore.sh` strips `\r` from the one value it reads back (`latest`).
- Not yet run on Windows. The bash test (`scripts/test_backup_scripts.sh`) and the real run were on
  Linux. Please run the commit plan's test step on Git Bash and report any error.

## Code

| File | What |
|---|---|
| `backend/app/services/backups.py` | Format, streaming AES-GCM, `create_backup`, `verify_backup`, `decrypt_to`, `check_restore`, `table_stats`, `latest_completed` |
| `backend/app/backup.py` | CLI: `python -m app.backup create|list|latest|verify|decrypt|check` |
| `backend/app/core/config.py` | new setting `backup_dir` (`/data/backups`) |
| `scripts/backup.sh`, `scripts/restore.sh` | host wrappers (above) |
| `scripts/test_backup_scripts.sh` | 23 checks with a fake `docker` (arguments, step order, failures) |
| `backend/app/tests/test_backups.py` | 72 pytest tests (SQLite, fake dumps) |
| `docker-compose.yml` | `aidflow_backups` volume on the backend at `/data/backups` |

No migration, no new route, no frontend change, no permission change.

## For I-04 and R-05 (Rabia)

The service functions take an open session and streams and return plain dicts, so an endpoint can
call them unchanged:

```python
backups.create_backup(db, source_stream, actor_id=user.id)          # POST /backups
backups.verify_backup(db, filename, actor_id=user.id)              # POST /backups/{id}/verify
backups.check_restore(db, scratch_session, filename, actor_id=..., scratch_db=..., steps={...})
backups.latest_completed(db)
```

What an API still needs (team decision B3): pg_dump / pg_restore reachable from the backend
container. Today they run in the db container through the host scripts. Options: install
`postgresql-client-16` (PGDG apt repository) in `backend/Dockerfile`, or a small backup service
container. `POST /backups/{id}/restore` in api_contracts.md is a restore of the LIVE database
("swap or repoint"), which W-04 does not do.

R-05 timing harness: `./scripts/restore.sh --actor admin1 --json` prints one JSON object as its last
stdout line with `steps_seconds`, `total_seconds`, `rows_expected`, `rows_restored`,
`mismatched_tables`, `backup_age_seconds` and `rows_added_since_backup`.

## API and page (I-04, built 2026-12-13)

The backend image now has `postgresql-client-16`, so the admin's Backups page (`services/backup_api.py`)
can back up, verify and test-restore. The test restore uses the scratch database `aidflow_restore_check`
and drops it afterwards. A live restore is still not built. The host scripts work as before.

## Decisions to confirm (not guessed)

| # | Decision taken in W-04 | Why | Confirm with |
|---|---|---|---|
| B1 | The key is `BACKUP_KEY`, 64 hex characters, as already in `.env.example` and every `.env`. D16 said `BACKUP_ENCRYPTION_KEY` in the D3 base64 format; D16 is updated. | Nobody has to change their `.env`. | Warisha, Saleha (D3 owner) |
| B2 | A binary file format (header + nonce + ciphertext + tag), not the D3 `v1:` base64 token. Context `backups` is in the authenticated header. | Dumps are binary and can be large; base64 text in memory does not stream. | Warisha |
| B3 | pg_dump / pg_restore run in the db container through the host scripts; the backend image is unchanged. | Exact version match with no new download during the build. An API (I-04) needs one of the options above. | Rabia, Ayesha |
| B4 | No migration. `backups.sha256` = hash of the encrypted file (schema). The plan's `backup_records.duration_seconds` and dump hash are in the manifest and the audit entry; `encrypted` is always true. | Schema changes need Ayesha's review; nothing is lost. Add columns in I-04 if the page needs them. | Ayesha, Rabia |
| B5 | A W-04 restore goes into a scratch database and is audited as `backup_restore` with `details.mode = "scratch"`. A live restore (I-04) would use the same action without `mode` or with `"live"`. | The audit action list has no separate name for a check restore. | Warisha, Rabia |
| B6 | Row counts are taken right after the dump, before the backup writes its own row. Writes by other users during those seconds show as a mismatch (reported, never hidden). | One snapshot for pg_dump and the counts would need the two containers to share a transaction. | Warisha |
| B7 | Backup files stay in the Docker volume. Copying them off the machine (and keeping keys elsewhere) is for the Backup and Recovery Policy. | Lab scope. | Warisha (policy) |
| B8 | The scratch restore needs a database role that can CREATE DATABASE. Today `DATABASE_URL` uses `POSTGRES_USER`, which can. When the restricted application role (Step 0) arrives, restore must keep using `POSTGRES_USER` in the db container. | Do not give the app role CREATEDB. | Ayesha |

## Limitations

- Manual backups only; scheduling is on the cut list (Plan 11).
- One key version (`v1`); there is no key rotation yet. A file made with another key fails with
  "decryption failed".
- `pg_restore` receives decrypted bytes before the GCM tag of that pass is checked; step 1 has already
  checked the whole file, and the target is a throwaway scratch database.
- Restores the database only. Receipt files (`aidflow_receipts` volume) and the PKI files in
  `secrets/` are not in the backup.
- The backup includes `audit_logs`: restoring a backup rolls the chain back to that point (Q8).
