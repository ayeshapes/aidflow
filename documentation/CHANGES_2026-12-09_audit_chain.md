# Warisha's stream: audit log hash chain (F-06 finish, W-02, SEC-08)

Built 2026-12-09 on `develop` at b2322e3 (S-01 + F-07, W-01 PKI, Git Bash fix). No schema change and
no new migration: `audit_logs` already exists from migration 0003. No frontend change.

## What changed

New
- `backend/app/api/audit_logs.py`: `GET /api/audit-logs` (newest first, paged, filters `action`,
  `actor_id`, `target`, `outcome`, `from`, `to`) and `POST /api/audit-logs/verify`
  (`{valid, checked, first_bad_id, head_hash}`, 200 either way, writes `audit_chain_verify`, D9).
  Both need `view_audit_log` (admin, auditor). No route edits or deletes audit rows.
- `backend/app/schemas/audit_log.py`: `AuditEntryOut`, `AuditVerifyRequest`, `AuditVerifyOut`.
- `backend/app/verify_audit.py`: `python -m app.verify_audit [--from-id N] [--to-id M] [--expect-head H]`.
  Read-only. Exit code 0 if intact, 1 if tampered or the saved head is gone.
- `backend/app/tests/test_audit.py`: 44 tests (43 run on SQLite; 1 concurrency test runs only on PostgreSQL).
- `documentation/audit_chain.md`: design, locking, limitations, open decisions A1 to A5.
- `documentation/evidence/SEC-08/`: replay script and output (real PostgreSQL 16), pytest outputs.

Changed
- `backend/app/services/audit.py`: the stub is replaced. `record()` keeps its frozen call shape
  and now appends a row with `prev_hash` and `entry_hash = SHA-256(prev_hash + canonical JSON)`
  under `pg_advisory_xact_lock`, then commits. It still writes the old log line. New: optional
  keyword `commit=True`, plus `verify_chain()`, `audit_logs_query()`, `canonical_entry()`.
- `backend/app/seed.py`: its 4 `audit.record` calls pass `commit=False`, so a seed run stays one transaction.
- `backend/app/api/__init__.py`: mounts the audit-logs router.
- `backend/app/tests/test_permission_sweep.py`: the 2 new routes in ROUTE_CAPABILITY.
- `documentation/evidence/permission_sweep.md`: regenerated (54 routes, 0 mismatches).
- `documentation/testing_report.md`: SEC-08 section and summary row.
- `documentation/api_contracts.md`: as-built notes for the audit endpoints, Q16.
- `AGENTS.md`, `README.md`: status, map, convention, limitations, commands.

The other 41 `audit.record` callers are unchanged. Their tests still use a spy.

## Test results (this build)
- Backend pytest (SQLite, as `dev.sh test` runs it): 1110 passed, 3 skipped (was 1061 passed,
  2 skipped). The 3 skipped tests need PostgreSQL.
- Backend pytest on PostgreSQL 16.15 (local, migrations 0001 to 0003): 1113 passed, 0 skipped.
- Concurrency: 30 parallel writers, no forked chain. With the lock removed, the same test fails.
- Permission sweep: 54 routes, 270 checks, 0 mismatches.
- Frontend vitest: 205 passed (no frontend file changed).
- `check_no_private_keys.sh`: OK.
- Not run: the Docker stack (SEC-08 stack run is still to do, with steps in testing_report.md).

## Open (team decisions, not guessed)
- A1 / Q16: the Implementation Plan's `record(db, user_id, action, entity, entity_id, details)` vs the
  code form, which is kept. Update the plan.
- A2: if the audit write fails after the change committed, the request returns 500 (fail loudly). Confirm.
- A3: where to keep the head hash outside the database (needed against a full chain rebuild).
- A4: no `sequence` column; `id` is the chain order.
- Restricted DB role (INSERT/SELECT only on audit_logs) is Step 0 and still missing.
- Audit page in the frontend (I-01, Warisha) not built.
