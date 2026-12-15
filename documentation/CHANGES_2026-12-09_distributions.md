# S-02 distributions: what changed (2026-12-09)

Ticket S-02 (owner: Saleha): distribution create and complete with transactional OUT stock
movements. Done when: over-distribution returns 409 and leaves stock unchanged. Built on
`develop` at `aac4f77` (S-01, F-07, PKI, Git Bash fix, W-02 audit chain).

## What it does

A field officer makes a **draft** distribution for one of their own beneficiaries (one or more
items and quantities). When the goods are handed over they **complete** it: in one database
transaction the server writes one OUT stock movement per line (`reason="distribution"`,
`reference_id` = the distribution id), lowers `quantity_on_hand` and sets status `completed`.
If any line is short, the whole thing is rolled back: **409 STOCK_TOO_LOW**, no movement, stock
unchanged, the draft stays a draft. A draft can also be edited (PATCH) or cancelled with a reason.

| Method | Path | Who | Audit action |
|---|---|---|---|
| POST | /api/distributions | field (own beneficiary) | distribution_create |
| GET | /api/distributions | field (own only) | none |
| GET | /api/distributions/{id} | field (own only) | none |
| PATCH | /api/distributions/{id} | field (own draft) | distribution_update |
| POST | /api/distributions/{id}/cancel | field (own draft) | distribution_cancel |
| POST | /api/distributions/{id}/complete | field (own draft) | distribution_complete (also `outcome=failure` on a 409) |

All routes use the existing `sign_distribution` capability (field officer, own only). No
permission-table change. Another officer's distribution is 404, exactly like a missing one (D8).
Audit details hold ids and quantities only, never PII and never the free-text cancel reason.

Frontend: a **Distributions** page (menu entry for field officers): list with status filter,
"New distribution" form (beneficiary and items picked from lists showing stock on hand), and
Complete (asks for a second click) and Cancel (needs a reason) on drafts.

## Files

New:
- `backend/alembic/versions/0004_distribution_completed.py`: adds status `completed`, columns
  `completed_at` and `cancel_reason`. **Migration: needs Ayesha's review** (AGENTS.md rule 6).
- `backend/app/api/distributions.py`, `backend/app/schemas/distribution.py`,
  `backend/app/services/distributions.py`
- `backend/app/tests/test_distributions.py` (69 tests), `backend/app/tests/test_distribution_concurrency.py`
  (PostgreSQL only, skipped on SQLite)
- `frontend/src/pages/Distributions.jsx`, `frontend/src/pages/Distributions.test.jsx` (12 tests)
- `documentation/evidence/distribution_concurrency.md`, this file

Changed:
- `backend/app/models/distribution.py` (status `completed`, two columns), `backend/app/api/__init__.py`
  (router mounted), `backend/app/tests/test_permission_sweep.py` (6 routes mapped)
- `frontend/src/App.jsx` (route guarded by `sign_distribution`), `frontend/src/auth/navigation.js` (menu entry)
- `AGENTS.md` (status, map, design default), `documentation/api_contracts.md` (Distributions section, D6, Q4,
  Needs a decision, audit action names), `documentation/database_schema.md`, `documentation/testing_report.md`,
  `documentation/evidence/permission_sweep.md` (re-run: 60 routes, 0 mismatches)

## Test results (2026-12-09, in-process; Docker stack run still to do)

- Backend: 1191 passed, 4 skipped (the skips are PostgreSQL-only tests). Before: 1110 passed, 3 skipped
  on the same machine.
- Frontend: 217 passed.
- Permission sweep: PASS, 60 routes, 300 route x caller checks, 0 mismatches.
- On local PostgreSQL 16: migration 0004 upgrade, downgrade to 0003, upgrade again; parallel test
  (25 completions against 10 units: 10 succeed, 15 get 409, stock 0, ledger agrees) passed.

## Team decisions to confirm (not guessed further than needed)

1. **D6, when stock moves.** The earlier draft of `api_contracts.md` said signing completes a
   distribution and moves stock. The Implementation Plan (3.4 and tickets S-02/S-03) says
   draft -> completed -> signed, with stock moving at completion. This build follows the plan, so S-02
   works before signing exists. D6 and Q4 are rewritten and marked "Revised by S-02, confirm".
   Confirm with Rabia (inventory) and Saleha; Ayesha reviews migration 0004.
2. **Q6, who may read distributions.** No "view distributions" capability exists. GET routes are built
   with `sign_distribution` only, the narrowest fit: the creating field officer sees their own, admin
   and auditor get 403. If the team picks `view_beneficiary` or `verify_distribution_signature`
   instead, only the capability on two routes and the sweep mapping change.
3. **Cancelling a completed distribution** is refused (409). Stock has moved, so undoing it should be a
   correction with `distribution_correction` movements (D13), which belongs to S-03.
4. **Early stock check.** Create and PATCH also return 409 STOCK_TOO_LOW if a line is more than is on
   hand at that moment. A draft reserves nothing, so the binding check is at completion.

## Hook for S-03 (signing, not built)

Signing waits on officer certificates from Warisha. When it is built:
- sign only from status `completed` (`services/distributions.SIGNABLE_STATUS`); set `signed` and
  `signed_at`; move **no** stock;
- `services/distributions.lines(db, id)` returns lines sorted by `item_id`, the order the canonical
  payload uses (plan 5.2);
- the contract rows for `signing-payload`, `sign` and `corrections` are already in `api_contracts.md`
  (sign now says "409 INVALID_STATE (not completed)" and "no stock movement").
- `POST /api/distributions/{id}/sign` currently answers 404 (route does not exist); a test checks that.
