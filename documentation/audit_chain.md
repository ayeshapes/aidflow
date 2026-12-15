# Audit log hash chain (W-02, SEC-08)

Owner: Audit & backups stream (Warisha). Code: `backend/app/services/audit.py`,
`backend/app/api/audit_logs.py`, `backend/app/verify_audit.py`. Table: `audit_logs`
(created by migration 0003; this ticket adds no migration).

## What it gives you

Every state change in AidFlow calls `audit.record(...)`. Since W-02 that call writes one row
to `audit_logs`, and every row carries the hash of the row before it. If anyone changes,
deletes or re-orders a row directly in the database, the chain no longer adds up and the
verifier names the first broken row. That is SEC-08: "an altered audit row fails chain
verification".

## How a row is hashed

```
prev_hash  = entry_hash of the previous row   (the first row uses 64 zeros, the "genesis")
entry_hash = SHA-256( prev_hash + canonical_entry )
```

`canonical_entry` is UTF-8 JSON with sorted keys and no spaces (`,` and `:` separators) of:

| Key | Value |
|---|---|
| `action` | e.g. `donation_create` (cut to 50 characters) |
| `actor_id` | user id, or `null` (unknown user, seed, CLI) |
| `created_at` | UTC, always written as `YYYY-MM-DDTHH:MM:SS.ffffffZ` |
| `details` | the JSON object, or `null`. Values JSON cannot hold (Decimal, dates) are stored as text, so the stored value is exactly the hashed value |
| `outcome` | `success`, `failure` or `denied` |
| `target` | e.g. `donation:42` (cut to 100 characters; `""` when none) |

Example (a row from the SEC-08 replay, username shortened to `...`):
`{"action":"login_failure","actor_id":null,"created_at":"2026-12-09T07:04:43.610778Z","details":{"reason":"bad_password"},"outcome":"failure","target":"..."}`

The row `id` is not hashed. The hash is computed before the INSERT, and the application
must never UPDATE an audit row to add it afterwards. Chain order is still id order,
because the next id is drawn while the lock below is held. A swapped or deleted row is
caught through `prev_hash`.

## Locking (two requests at the same time)

Without a lock, two requests could both read the same "last row" and both chain from it,
which forks the chain. On PostgreSQL, `record()` first runs
`SELECT pg_advisory_xact_lock(4190331802)`. The lock lasts until the transaction ends, so
"read the last hash, insert, commit" runs for one writer at a time. SQLite (used by the unit
tests) allows only one writer anyway.

Proof: `test_concurrent_writers_never_chain_from_the_same_row` starts 30 threads that write
at the same moment on PostgreSQL 16. With the lock, no `prev_hash` appears twice and the
chain verifies. With the lock line removed, the same test failed (two rows shared one
predecessor). Output: [evidence/SEC-08/pytest_concurrency_postgres.txt](evidence/SEC-08/pytest_concurrency_postgres.txt).

## Transactions and failures

- `record()` commits by default. Routers call it after the service has committed the
  change. A failure record (failed login, failed verification) is therefore committed
  even though the request then returns an error.
- `record(..., commit=False)` leaves the commit to the caller. Only `app.seed` uses it, so
  that a seed run is still all-or-nothing. This keyword is new; the frozen call shape
  `record(db, action, *, actor_id, target, outcome="success", details=None)` is unchanged.
- If the audit INSERT fails, the session is rolled back and the error is raised (the client
  sees 500). The business change before it is already committed. We chose to fail loudly
  rather than lose an audit row silently (open decision A2 below).
- The old log line (`audit action=... actor_id=...`) is still written to the
  `aidflow.audit` logger after each row, so container logs keep showing events.

## Reading and verifying

| How | Who | What |
|---|---|---|
| `GET /api/audit-logs` | `view_audit_log` (admin, auditor) | newest first, paged; filters `action`, `actor_id`, `target`, `outcome`, `from`, `to` (ISO date-times, inclusive) |
| `POST /api/audit-logs/verify` | `view_audit_log` | body `{}` or `{"from_id": n, "to_id": m}`; returns `{valid, checked, first_bad_id, head_hash}` with 200 either way, and writes an `audit_chain_verify` entry with outcome `success` or `failure` (D9) |
| `python -m app.verify_audit` | whoever runs the container | the same check, read-only, exit code 0 (intact) or 1 (tampered) |

There is no route that edits or deletes an audit row (a test checks this).

`verify_audit` options:

```bash
docker compose run --rm backend python -m app.verify_audit
docker compose run --rm backend python -m app.verify_audit --from-id 100 --to-id 200
docker compose run --rm backend python -m app.verify_audit --expect-head <hash from an earlier run>
```

A range is checked starting from the stored hash of the row just before `from_id`, so
tampering before the range is only found by a full run (the default).

## Limitations (also for the report's Limitations section)

1. **Someone with full database access can rebuild the chain.** If an attacker changes a row
   and then recomputes every hash after it, the chain is consistent again. The hash function
   is public, and there is no secret key. To detect this, keep the `head hash` printed by
   `verify_audit` outside the database (evidence folder, backup manifest, a printed report),
   and later run `--expect-head <that hash>`. If that row has gone or changed, the run
   reports `HEAD MISSING`.
2. **Cutting rows off the end is not visible to the chain alone.** A shorter chain is still
   valid. The same `--expect-head` check catches it (test
   `test_cli_ok_tampered_and_head_checks`).
3. **Append-only depends on the database role.** No code path issues UPDATE or DELETE on
   `audit_logs`. The restricted application role (INSERT and SELECT only on `audit_logs`) is a
   Step 0 item and is not in the repository yet. Until it exists, the app's database user
   can technically alter rows; the chain is what detects it.
4. **A backup restore rolls the chain back** to the backup's point in time (Q8). The
   `backup_restore` entry stores the pre-restore head (W-04, not built yet).
5. **Denied requests (401 and 403) are still not audited.** This is an existing limitation;
   the `denied` outcome is allowed by the table but nothing writes it yet.

## Open decisions (team, not guessed here)

| # | Question | What the code does until decided |
|---|---|---|
| A1 | The Implementation Plan says `audit.record(db, user_id, action, entity, entity_id, details)`. The code and AGENTS.md section 10 use `record(db, action, *, actor_id, target, outcome, details)` (HANDOFF section 3, point 1). | Keeps the code form, which all 41 existing callers already use. The plan should be updated to match. |
| A2 | If the audit write fails after the business change committed, should the request fail (500) or succeed and only log the error? | Fails with 500 (fail loudly). |
| A3 | Where is the head hash kept outside the database, and how often (for limitation 1)? | Not automated. Suggestion: save `verify_audit` output into the evidence folder with every SEC run and into each backup manifest (W-04). |
| A4 | The plan mentions a `sequence` column. The table from migration 0003 has none; `id` is the chain order. | No migration. `id` order is used. |
| A5 | D5 and D9 are still "default, confirm" in api_contracts.md. | Built exactly as written there. |

## Database role (P1-07)

With `APP_DATABASE_URL` set in `.env`, the app connects as `aidflow_app`, which cannot UPDATE, DELETE or
TRUNCATE `audit_logs` or `stock_movements`. Set up or update with `./scripts/dev.sh migrate` (runs
migrations as the owner, then gives the role its password). Switch back by removing that line and running
`docker compose up -d backend`. The database owner can still change rows (SEC-07 and SEC-08 tamper tests
use it), which is what the hash chain and signatures are there to detect. The role has CREATEDB so the
Backups page can test-restore into a scratch database.
