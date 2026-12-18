# AidFlow Backup and Recovery Policy

Owner: not named in the repository for this document. `documentation/backup_restore.md` names Warisha
as owner of the backup and restore scripts and as the person to confirm decision B7 ("Warisha
(policy)"); the team should confirm who owns the policy.
Written 2026-12-15 against `main` at merge `2fed6a3`. All data in AidFlow is synthetic
(`AGENTS.md` section 1 and section 6 rule 8).
Related: `documentation/backup_restore.md`, `documentation/evidence/SEC-12/three_runs.txt`,
`documentation/evidence/W-04/`, `documentation/access_control_policy.md`, `documentation/audit_chain.md`,
`documentation/cryptography.md`, `documentation/risk/`.

**How to read this document.** Paths are relative to the repository root. Every rule has an ID
(`BR-nn`) and names what holds it in place:

- **Enforced by**: the code that does it.
- **Tested by**: the test that fails if the behaviour changes (`file::test_name`).
- **Convention**: written down, but no code or test stops a breach.
- **Target**: a goal. Nothing in the code or the process makes it happen.
- **not verified**: it could not be confirmed in the code or the evidence. Every such item is
  repeated in [section 12](#12-rules-that-could-not-be-confirmed).

Test and run results quoted from the repository are marked *recorded*; they were not re-run when this
policy was written. Section 11 says exactly what to run to re-check them. Test files are under
`backend/app/tests/`.

## 1. Purpose and scope

**Purpose.** State what AidFlow backs up, how often (what is true today, and what is only a target),
how backups are protected, who may make and test them, where a restore may go, and what has been
measured against the recovery targets. AidFlow is a lab-scale CS-353 Information Security project
(`AGENTS.md` section 1); this policy describes the system as built, not a production deployment.

**In scope: the PostgreSQL database only.** `pg_dump --format=custom` of the application database
(`scripts/backup.sh`, `backend/app/services/backup_api.py`, `backend/app/services/backups.py`). That
covers every table, including `users` (password hashes), `beneficiaries` (field-encrypted ciphertext),
`audit_logs` and `backups` (`documentation/backup_restore.md`, "Limitations").

**Out of scope (not in any backup)**

- Receipt files: the `aidflow_receipts` volume at `/data/receipts` (`docker-compose.yml`). The
  `receipts` table rows are in the database dump; the files are not.
- `secrets/`: the CA keys, officer keys and CRL (`documentation/backup_restore.md`, "Limitations";
  `documentation/pki.md`).
- `.env` and the keys in it (`BACKUP_KEY`, `FIELD_ENCRYPTION_KEY`, `JWT_SECRET`). Section 3 covers
  how the two data keys are kept.
- The host laptop, the Docker daemon and the Docker volumes themselves.

**Authority.** The server and its scripts are the only authority. The Backups page
(`frontend/src/pages/Backups.jsx`) only calls the API; its route is guarded by `manage_backups` for display only (`frontend/src/App.jsx`).

## 2. Frequency

| | |
|---|---|
| **True today** | **Manual only.** A backup is made when an admin runs `./scripts/backup.sh --actor <admin>` or presses "Create backup" on the Backups page (`POST /api/backups`). No scheduler was found in `scripts/backup.sh`, `scripts/restore.sh`, `backend/app/backup.py`, `backend/app/services/backup_api.py`, `backend/app/api/backups.py` or `docker-compose.yml`. `documentation/backup_restore.md` ("Limitations") says scheduling is on the cut list (Plan 11); the plan itself was not among the files available when this policy was written (not verified). |
| **Target (not enforced)** | At least one successful backup in every 24 hours, because the data-loss target is 24 h (`AGENTS.md` section 1; `documentation/risk/treatment_plan.md` TP-06). TP-06 says "scheduled"; that is planned, not built. |

| ID | Rule | Enforced by | Tested by |
|---|---|---|---|
| BR-01 | A backup is made only on request. Nothing runs by itself, so the 24 h target is met only if an admin makes a backup at least that often. **Convention.** | none | none |
| BR-02 | Only one backup or restore runs at a time; a second request answers 409 `INVALID_STATE`. This lock is in the memory of one backend process (the compose command starts one). | `backend/app/services/backup_api.py` (`_exclusive`, `_busy`) | not verified (no test found for the 409) |
| BR-03 | A backup that did not finish is refused, not stored as good. `pg_dump` prints the finished marker only if it exits 0; a dump without it is refused, leaves no file and writes a `failed` row and a failure audit entry. | `backend/app/services/backups.py` (`DUMP_OK_SENTINEL`, `encrypt_stream`, `create_backup`); `scripts/backup.sh`; `backend/app/services/backup_api.py` (`_Dump`) | `test_backups.py::test_incomplete_or_wrong_input_is_refused`, `::test_failed_dump_leaves_no_file_and_records_failure`; `test_backups_api.py::test_failed_pg_dump_is_recorded_as_failed` |

The audit log shows when backups were made: `backup_create` entries (section 9). A backup older than
24 hours is visible there and in `GET /api/backups`; nothing raises an alert (not verified: no alert
code found).

## 3. Encryption and key custody

**What is protected.** Every backup file is AES-256-GCM encrypted in 1 MiB chunks with a random
12-byte nonce and a 16-byte tag. The magic line and the JSON header (including the file name) are
authenticated data, so changing either fails decryption like any other changed byte. The plaintext dump
goes through a pipe and is never written to a disk (`backend/app/services/backups.py`, module
docstring; `documentation/backup_restore.md`, "What happens").

| ID | Rule | Enforced by | Tested by |
|---|---|---|---|
| BR-04 | Backups are AES-256-GCM encrypted under `BACKUP_KEY`, a key of its own (64 hex characters = 32 bytes), separate from `FIELD_ENCRYPTION_KEY`. No plaintext dump is written to disk. | `backend/app/services/backups.py` (`encrypt_stream`, `decode_backup_key`, `make_header`) | `test_backups.py::test_key_is_64_hex_characters`, `::test_file_layout_and_no_plaintext_inside`, `::test_same_dump_twice_gives_different_files` |
| BR-05 | A changed byte, a changed header or file name, a wrong key or a truncated file fails decryption. Two SHA-256 values are kept: of the encrypted file (`backups.sha256`, checked before decrypting) and of the plaintext dump (manifest, checked after). | `backend/app/services/backups.py` (`decrypt_stream`, `verify_backup`); `backend/app/models/backup.py` | `test_backups.py::test_any_changed_byte_fails_decryption`, `::test_renaming_inside_the_header_fails_decryption`, `::test_wrong_key_and_truncation_fail`, `::test_verify_detects_a_changed_file` |
| BR-06 | A key that is missing or not 64 hex characters is refused before anything is read or recorded (API: 503 `BACKUP_UNAVAILABLE`). The check runs when a backup command runs, not at app start. The refusal does not echo the key. | `backend/app/services/backups.py` (`decode_backup_key`); `backend/app/services/backup_api.py` (`create`) | `test_backups.py::test_bad_key_is_refused_without_echoing_it`, `::test_bad_key_refuses_before_reading_the_dump`; `test_backups_api.py::test_bad_key_answers_503_and_records_nothing` |
| BR-07 | The backup file and its manifest are created with mode `0600`. A file name is server-generated (`aidflow_YYYYMMDDTHHMMSSZ.pgdump.enc`) and every command accepts only that pattern, so no path can be passed in. | `backend/app/services/backups.py` (`create_backup`, `_write_private`, `check_filename`) | `test_backups.py::test_create_writes_file_manifest_row_and_audit` (file modes), `::test_only_server_generated_names_are_accepted` |
| BR-08 | The manifest holds hashes, sizes, row counts and highest ids. It holds no key, no PII and no data values. Passwords, keys and PII are not written to audit entries. | `backend/app/services/backups.py` (`create_backup`); `AGENTS.md` section 5 (audit rule) | `test_backups.py::test_create_writes_file_manifest_row_and_audit` (what is written); no test scans the manifest for secrets (not verified) |

**Key custody.** No key value is written in this document or in the repository.

| Item | Where it lives | Rule |
|---|---|---|
| `BACKUP_KEY` | The `.env` file on the host. `docker-compose.yml` refuses to start the backend without it (`${BACKUP_KEY:?...}`). `.env` is git-ignored (`.gitignore`). Generate with `openssl rand -hex 32` (`.env.example`). | Without it no backup can be opened. **Keep a copy outside the laptop** (`.env.example`; `documentation/backup_restore.md`; `AGENTS.md` section 9). **Convention.** |
| `FIELD_ENCRYPTION_KEY` | The same `.env`. | Without it a restored database holds beneficiary fields nobody can read. The restore check tries to decrypt one beneficiary field and reports a mismatch (`backups.py::_spot_check_beneficiary`; `test_backups.py::test_check_restore_spots_a_field_key_mismatch`). Keep a copy outside the laptop. **Convention.** |
| Copy outside the laptop | `AGENTS.md` section 7 records that a copy of `BACKUP_KEY` is kept off the laptop. Who holds it and where is not written anywhere (`documentation/backup_restore.md` only suggests "the team's password manager" as an example). | **not verified**: holder, place and who can retrieve it. |

Rules that depend on people, not code (**Convention**, `documentation/backup_restore.md`; `AGENTS.md`
sections 6 and 9):

1. Never store a key next to a backup, in Git, in a chat or in a screenshot.
2. Never regenerate `BACKUP_KEY` or `FIELD_ENCRYPTION_KEY` on a system that already holds data or
   backups: older backups would no longer open.
3. Test a copy of the key by running a verify (section 7) after any change to `.env`.

**Limits of key protection**

- `scripts/check_no_private_keys.sh` looks only for PEM private-key headers (`PATTERN` on line 6). It
  does not look for `BACKUP_KEY` or any other hex secret, so `.gitignore` is the only thing keeping
  `.env` out of Git.
- The backend container holds `BACKUP_KEY` in its environment and mounts the backup volume read-write
  (`docker-compose.yml`). A compromise of the backend therefore reaches both the key and the files.
- One key version only (`v1`). There is no key rotation; a file made under another key version is
  refused (`backups.py::decrypt_stream`; `test_backups.py::test_unknown_format_or_key_version_is_refused`).
  `documentation/risk/treatment_plan.md` TP-08 lists a key-rotation procedure as planned.
- The risk documents use the name `BACKUP_ENCRYPTION_KEY` (`documentation/risk/asset_register.md` A28,
  `risk_register.csv` R05). The key in use is `BACKUP_KEY` (`.env.example`, `docker-compose.yml`,
  `backend/app/services/backups.py`; decision B1). The risk documents should be updated to the real name.

## 4. Storage and retention

**Where.** The `aidflow_backups` Docker volume mounted at `/data/backups` (`BACKUP_DIR`), a volume of
its own, not the database volume (`docker-compose.yml`; `backend/app/core/config.py`). A backup is two
files, `<name>.pgdump.enc` and `<name>.pgdump.enc.json` (the manifest), plus one row in the `backups`
table. The volume is on the same machine as the database. **There is no mechanism in the repository
that copies a backup file off that machine** (decision B7: "Copying them off the machine ... is for the
Backup and Recovery Policy"). Whether anyone has done so by hand is **not verified**.

**Retention.**

| | |
|---|---|
| **Retention period** | **Not defined.** No period is set in the repository. To be set by the team. |
| **What the code does** | Nothing deletes a backup file, and nothing prunes old ones: no retention, prune or rotate code was found in `scripts/`, `backend/app/backup.py`, `services/backups.py`, `services/backup_api.py` or `api/backups.py`. There is no `DELETE` route. Files stay in the volume until someone removes them by hand outside the application. |
| **`backups` table rows** | Never deleted. Status moves `running` to `completed` or `failed` only (`backend/app/models/backup.py`, docstring). |
| **Failed backups** | A refused or failed backup leaves no file (the `.partial` file is removed) and a `failed` row with a short error (`create_backup`). Tested by `test_backups.py::test_failed_dump_leaves_no_file_and_records_failure`. |
| **Keys for old backups** | A backup can be opened only with the key that made it (section 3). Keeping an old backup means keeping its key. |

| ID | Rule | Enforced by | Tested by |
|---|---|---|---|
| BR-09 | Backup rows are never deleted and nothing in the application removes a completed backup file. Disk use therefore only grows until someone intervenes. | `backend/app/models/backup.py`; no delete code in the files listed above | no test asserts the absence of a delete route for backups; the same-pattern test for users is `test_auth.py::test_no_hard_delete` (not read for backups: not verified) |

## 5. Who may back up and restore

Only the `admin` role holds `manage_backups` (`backend/app/core/permissions.py` line 55). No other
role holds it. The four routes (`backend/app/api/backups.py`):

| Route | What it does |
|---|---|
| `GET /api/backups` | List backup records |
| `POST /api/backups` | Make one encrypted backup |
| `POST /api/backups/{id}/verify` | Check one backup without restoring it |
| `POST /api/backups/{id}/restore` | Restore into a scratch database and check it (section 6) |

| Caller | Result (recorded sweep, `documentation/evidence/permission_sweep.md`, generated 2026-12-13) |
|---|---|
| anonymous | 401 |
| `admin` | allowed (the sweep used synthetic ids; it shows 409, 422 or 404 where the call was refused for other reasons) |
| `warehouse`, `field`, `auditor` | 403 |

| ID | Rule | Enforced by | Tested by |
|---|---|---|---|
| BR-10 | Only `admin` may list, create, verify or restore-check a backup. The server answers 401 without a token and 403 for any other role. | `backend/app/core/permissions.py` (`manage_backups`); `backend/app/api/backups.py` (`can_manage`) | `test_permissions.py::test_matrix_row`; *recorded* sweep lines for the four routes in `documentation/evidence/permission_sweep.md` |
| BR-11 | The host scripts and the command line need `--actor`, which must name an **active** user who holds `manage_backups`. Otherwise the command stops with exit 2 and records nothing. | `backend/app/backup.py` (`_actor_id`) | `test_backups.py::test_cli_actor_must_hold_manage_backups` |
| BR-12 | Every backup, verify and restore check is audited as `backup_create`, `backup_verify` or `backup_restore`, on success and on failure, with the acting admin. | `backend/app/services/backups.py` (`create_backup`, `verify_backup`, `check_restore`) | `test_backups.py::test_create_writes_file_manifest_row_and_audit`, `::test_verify_ok_and_audited`, `::test_check_restore_records_a_failed_step` |

**Limits of these rules**

- `--actor` is a username, not a login. `_actor_id` looks the name up in the database; it asks for no
  password. Anyone who can run `docker compose` on the host can name any active admin. Who has
  Docker access on the host is outside the application (**Convention**; same host-level gap as in
  `documentation/access_control_policy.md` section 1).
- The admin who makes a backup can also restore it. There is no second-person approval.
- The restore API needs the backup's file name as `confirm`; this guards against a wrong click, not
  against a malicious admin (section 6).
- A 401 or 403 on these routes is not audited (`documentation/access_control_policy.md` section 10).

## 6. The scratch-database restore rule

**A restore never changes the live database.** The only restore the system performs goes into a
separate scratch database, is compared with the backup's manifest, and is then dropped. A restore over
the live database is **not built** (`documentation/backup_restore.md`; `documentation/HANDOFF.md`). The
route name `POST /api/backups/{id}/restore` therefore means "restore check".

| ID | Rule | Enforced by | Tested by |
|---|---|---|---|
| BR-13 | The target of a restore is a scratch database (default `aidflow_restore_check`). Its name must be 3 to 63 characters of `a-z`, `0-9`, `_` and must not equal the live database name. The API uses the fixed scratch name. | `backend/app/services/backups.py` (`check_scratch_db`); `backend/app/services/backup_api.py` (`SCRATCH_DB`); `scripts/restore.sh` (name allow-list) | `test_backups.py::test_scratch_db_name_rules`, `::test_cli_check_refuses_the_live_database`, `::test_cli_rejects_bad_file_and_scratch_names` |
| BR-14 | A restore starts with a full verify (file hash, decryption with tag check, dump hash). A mismatch stops everything before the scratch database is created (API: 422 `INTEGRITY_FAILED`). | `backend/app/services/backup_api.py` (`restore_check`); `scripts/restore.sh` step 1 | `test_backups_api.py::test_restore_refusals`; `scripts/test_backup_scripts.sh` ("a failed verify stops before anything is restored", *recorded* in `documentation/evidence/W-04/test_backup_scripts.txt`) |
| BR-15 | Only a `completed` backup can be restored (409 `INVALID_STATE`). The API caller must send `{"confirm": "<the backup's file name>"}`; a different value is 422 `CONFIRM_MISMATCH`. The host script does not ask for a confirmation, because it cannot touch the live database. | `backend/app/services/backup_api.py` (`restore_check`) | `test_backups_api.py::test_restore_refusals` (covers 404, `CONFIRM_MISMATCH`, `INTEGRITY_FAILED`); the 409 for a non-completed backup: not verified (no test found) |
| BR-16 | The scratch database is dropped after the check, also when the check fails (`--keep` on the host script keeps it for inspection). | `backend/app/services/backup_api.py` (`restore_check`, `finally`); `scripts/restore.sh` steps 2 and 5 | `scripts/test_backup_scripts.sh` ("a failed pg_restore is recorded ... and the scratch database dropped", "a failed check exits 1 (and still drops...)"), *recorded* |
| BR-17 | The check compares, against the manifest: row count and highest id of every table; the restored audit chain is valid and ends at the head recorded when the backup was made; one beneficiary name decrypts with `FIELD_ENCRYPTION_KEY` (the value is never shown). It also reports how many rows the live database has gained since the backup. Any difference fails the check. | `backend/app/services/backups.py` (`check_restore`, `compare_stats`) | `test_backups.py::test_check_restore_matches_an_identical_copy`, `::test_check_restore_reports_missing_rows_and_broken_chain`, `::test_check_restore_flags_a_cut_audit_chain`, `::test_check_restore_spots_a_field_key_mismatch` |

**What this means for a real recovery.** No procedure for restoring the live database exists in the
repository and none has been tested. `python -m app.backup decrypt <file>` can stream a verified dump
to `pg_restore`, but pointing that at the live database is a manual act that no script, test or
evidence covers (**not verified**). If the team needs a live restore, it must be built, tested and
added to this policy first. Two consequences are already known:

- Restoring a backup rolls `audit_logs` back to that point in time; entries written afterwards would be
  lost unless copied elsewhere first (decision Q8, `documentation/api_contracts.md`; the pre-restore
  chain head is stored in the `backup_restore` entry).
- Receipt files are not in the backup (section 8). Restored `receipts` rows would point to files that
  the backup did not bring back. What receipt verification reports then is **not verified**.

**Role for the scratch restore.** The scratch restore needs a database role that can `CREATE DATABASE`
(decision B8). The restricted application role `aidflow_app` is given `CREATEDB` for this reason
(`backend/app/db_role.py`), so the application role can create databases. Whether the lab database runs
as that role depends on `APP_DATABASE_URL` in `.env` (not verified; see `documentation/access_control_policy.md`
section 15, item 12).

## 7. Restore-test schedule

| | |
|---|---|
| **Defined interval** | **None in the repository.** To be set by the team (not verified). |
| **What has been done** | A scripted end-to-end check on 2026-12-09 (Linux; 18 tables, 59 of 59 rows; `documentation/evidence/W-04/e2e_run.txt`); three timed restores for SEC-12 on 2026-12-13, 2026-12-14 and 2026-12-14 (`documentation/evidence/SEC-12/three_runs.txt`). All *recorded*. |
| **Proposed triggers** (not in the repository; **Convention** once the team accepts them) | Run a restore check (a) after the first backup on any new stack, (b) after any change to `BACKUP_KEY` or `FIELD_ENCRYPTION_KEY` in `.env`, (c) after any migration that adds or removes a table, and (d) before the demo or hand-in. A timed restore is a quick job on this dataset (section 8); the interval is for the team to set. |

A test restore is one command: `./scripts/restore.sh --actor <admin>` (newest backup) or the Backups
page "Test restore" button. It writes `backup_restore` with `details.mode = "scratch"` and the step
times, so the result of every drill is in the audit log (`documentation/backup_restore.md`).

## 8. Targets and measured values

The three targets are from `AGENTS.md` section 1 ("Targets: max downtime 4 h, max data loss (RPO) 24 h,
full restore within 2 h"). TP-06 in `documentation/risk/treatment_plan.md` repeats the 2 h and the
24 h. The measured values are from `documentation/evidence/SEC-12/three_runs.txt`.

| Target | Value | Measured | Evidence | Status |
|---|---|---|---|---|
| Max data loss (RPO) | 24 h | **Not measured.** Backups are manual (section 2). The restore check does report `backup_age_seconds` and `rows_added_since_backup`, but the SEC-12 file does not record them. | none | Not demonstrated. Met only if an admin backs up at least once a day. |
| Full restore time | 2 h | **Median 1.363 s** over three runs: 1.048 s (2026-12-13), 1.363 s (2026-12-14), 1.487 s (2026-12-14). Into a scratch database. | `evidence/SEC-12/three_runs.txt` | Measured value is far inside the target, for a scratch restore of this small dataset. A live restore is not built, so the target is not shown for one. |
| Rows restored | all | **1398 of 1398** (backup #2, live stack) | header of `three_runs.txt` | Matches. The file states it once for the set, not per run. |
| Audit chain after restore | intact | **Intact** | header of `three_runs.txt` | Matches. |
| Max downtime | 4 h | **Not measured.** No outage was simulated. | none | Not verified. |

**The dataset is small and synthetic.** The 1398 rows are lab data (`AGENTS.md` section 6 rule 8). The
size of backup #2 is not recorded in the evidence. For scale only: an earlier backup in the screenshot
`documentation/evidence/SEC-12/timed_restore.png` is 95 KB and the 2026-12-09 backup is 68,680 bytes
(`documentation/evidence/W-04/e2e_run.txt`). A larger database would take longer; **no figure for real
volumes was measured and none is claimed here.**

**What the 1.363 s covers and does not cover**

- It covers the restore check into a scratch database: verify, create the scratch database,
  `pg_restore`, compare (`documentation/backup_restore.md`, "Restore check").
- It does not cover: starting the Docker stack, finding and loading the key copy, a person deciding to
  restore, restoring over the live database (not built), or restoring receipt files and `secrets/`.
  The real recovery time therefore includes work that has not been timed.
- `three_runs.txt` does not say whether the runs used `scripts/restore.sh` or the Backups page, and
  has no per-step times (not verified). The screenshot `timed_restore.png` shows a different run
  (backup #1, 1101 of 1101 rows, 0.967 s total, steps verify 0.008 s, create_db 0.169 s,
  `pg_restore` 0.645 s, check 0.145 s). It is not one of the three recorded runs and is not used
  in the table above.

## 9. Audit of backup events

| Event | Action name | Where |
|---|---|---|
| Backup made (success and failure) | `backup_create` | `backend/app/services/backups.py` |
| Backup verified (success and failure) | `backup_verify` | `backend/app/services/backups.py` |
| Restore check (success and failure; `details.mode = "scratch"`) | `backup_restore` | `backend/app/services/backups.py` |

Details hold file name, hashes, sizes, row counts per table, step times and error text. They hold no
key, PII or data values (`documentation/api_contracts.md`, Backups). The backup's own row and its
`backup_create` and `backup_verify` entries are written after the data is counted, so by design they
are not inside that backup (`documentation/backup_restore.md`, "Restore check"). Entries are in the
hash-chained audit log (`documentation/audit_chain.md`).

## 10. Limits and what is not implemented

| Gap | Evidence | Effect |
|---|---|---|
| Backups are manual; no schedule | section 2; `documentation/backup_restore.md` "Limitations" | Data loss is unbounded unless someone backs up |
| No copy of backup files off the machine | decision B7; no code | One disk failure or ransomware on the laptop can take the database and every backup (`documentation/risk/threat_matrix.md` T09, T11) |
| Receipt files not backed up | `docker-compose.yml` (`aidflow_receipts` volume is separate); `documentation/backup_restore.md` | After a loss, uploaded receipts are gone even if the `receipts` rows return |
| `secrets/` not backed up (CA, officer keys, CRL) | `documentation/backup_restore.md`; `documentation/pki.md` | Certificates and officer signing keys need their own copy; not covered here |
| `.env` not backed up | section 3 | Only the two data keys have a stated off-laptop copy rule; other `.env` values do not |
| No live restore | `documentation/backup_restore.md`; `documentation/HANDOFF.md` | Recovery over the live database has no tested procedure |
| No retention period and no pruning | section 4 | Backups accumulate; no rule says when to delete |
| One key version, no rotation | `backups.py` (`KEY_VERSION = "v1"`) | A key change makes older backups unreadable |
| Backup files and their key are reachable from the same backend container | `docker-compose.yml` | A backend compromise exposes both |
| Restore brings `audit_logs` back to the backup's point | decision Q8 | Newer audit entries are lost on a live restore |
| Row counts are taken just after the dump, not in the dump's own snapshot | decision B6 | A write in those seconds shows as a mismatch (reported, never hidden) |
| `pg_restore` receives decrypted bytes before the tag of that pass is checked | `backups.py::decrypt_stream`; `documentation/backup_restore.md` | Mitigated: step 1 already checked the whole file, and the target is a throwaway scratch database |
| `--actor` is not authenticated | section 5 | Host access is enough to act as any admin |
| Backup scripts on Windows Git Bash | `documentation/backup_restore.md` ("Not yet run on Windows"); `AGENTS.md` section 7 lists `test_backup_scripts` as passing on the 2026-12-12 Windows baseline | A real backup and restore on Git Bash was not recorded: not verified |

Nothing in this policy is a production backup design. It is the lab-scale control set as built.

## 11. How to re-verify this policy

Everything above is read from code and the evidence files. These commands re-run the checks behind it.
Run from the repository root with the stack configured (`.env` present).

```bash
# 1. Backup tests (in-memory SQLite, no PostgreSQL needed)
docker compose run --rm backend pytest app/tests/test_backups.py app/tests/test_backups_api.py -q

# 2. Script tests with a fake docker (no stack needed)
bash scripts/test_backup_scripts.sh

# 3. Live stack: one backup, then a timed restore check; keep the JSON line
./scripts/backup.sh --actor admin1
./scripts/restore.sh --actor admin1 --json

# 4. What is in the backup volume (names, sizes, modes only; no contents)
docker compose run --rm -T backend ls -l /data/backups
```

Expected: step 1 ends with all tests passed (the repository records 72 backup service tests in
`documentation/backup_restore.md`; step 1 also runs `test_backups_api.py`, whose count is not recorded);
step 2 prints `ALL BACKUP SCRIPT TESTS PASSED` (23 checks recorded); step 3 prints
`RESULT         : OK - restore reproduces the backup` with `tables checked : N (0 differ)` and
`audit chain    : valid=True ... head matches backup=True`; step 4 lists `.pgdump.enc` and `.json`
files with mode `-rw-------`. Any other result means this policy needs a second look.

## 12. Rules that could not be confirmed

Each item below is stated in the body as "not verified" or is a statement this policy depends on.

1. **Policy owner** is not named in the repository (header).
2. **The plan "AidFlow: What Is Left" and the status report "What Is Done and What Is Left"** were not
   among the files available when this policy was written (only the repository zip and the Access
   Control Policy were). Nothing here is checked against them, including the Plan 11 cut list and any
   schedule or retention they may define.
3. **Retention period** and **restore-test interval** are not defined in the repository (sections 4
   and 7).
4. **Off-laptop key copy:** `AGENTS.md` section 7 says a `BACKUP_KEY` copy is kept off the laptop; who
   holds it, where, and whether `FIELD_ENCRYPTION_KEY` has one too is not written anywhere.
5. **Off-machine copies of the backup files:** no mechanism exists; whether any copy was made by hand
   is not recorded.
6. **SEC-12 evidence:** the three runs (1.048, 1.363, 1.487 s), the median and the "1398 of 1398 rows,
   audit chain intact" header are quoted from `three_runs.txt` and were not re-run. The file does not
   say which path (script or page) was timed, has no per-step times, no backup size and no backup
   creation time. The screenshot `timed_restore.png` (backup #1, 1101 rows, 0.967 s) is a different
   run that is not one of the three.
7. **`documentation/testing_report.md` is out of date** on SEC-12: its summary row (line 19) still says
   "NOT YET RUN", while `AGENTS.md` section 7 and `three_runs.txt` record the run. The same file's
   "W-04 backup and restore" section is groundwork only. The risk register (R05) and the asset
   register also still say "no backup built yet" or use the name `BACKUP_ENCRYPTION_KEY`.
8. **Downtime (4 h) and data loss (24 h)** have no measurement (section 8).
9. **BR-02** (one at a time), the 409 for a non-completed backup (BR-15) and the absence of a delete
   route for backups (BR-09) have no test that was found.
10. **Whether a manifest could contain a secret** is not tested (BR-08); it is read from the code only.
11. **Whether the lab database runs as the restricted role `aidflow_app`** depends on `APP_DATABASE_URL`
    in `.env` (section 6).
12. **Host-level controls:** who has Docker access, who can read `.env` and the backup volume. All are
    convention only.
13. **Recorded test and script results** (72 backup tests, 23 script checks, the 2026-12-13 sweep) were
    not re-run here.
14. **Windows Git Bash:** a real backup and restore run is not recorded (section 10).
