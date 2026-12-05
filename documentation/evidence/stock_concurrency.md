# Evidence: stock can never go negative, even with parallel requests

| Field | Value |
|---|---|
| Test id | None yet. No SEC id in AGENTS.md section 11 describes this; it is recorded here under the name `stock_concurrency` (see Open questions). |
| Test file | `backend/app/tests/test_inventory_concurrency.py` |
| Control | Integrity: `inventory_items.quantity_on_hand` never goes below 0 (AGENTS.md section 9) |
| Date of the runs below | 2026-12-05 |

## Objective

Show that two independent controls keep stock at or above zero:

1. **Test A (database CHECK).** `ck_inventory_items_quantity_on_hand` (`quantity_on_hand >= 0`) refuses
   a direct `UPDATE inventory_items SET quantity_on_hand = -1`, even one that bypasses
   `services/stock.py`.
2. **Test B (conditional UPDATE under concurrency).** An item has 10 units. 25 threads each open their
   own session through `app.db.session.SessionLocal` and apply one `OUT` of 1 unit at the same moment
   (a `threading.Barrier` releases them together). Exactly 10 succeed and commit, the other 15 raise
   `AppError` 409 `STOCK_TOO_LOW`, final `quantity_on_hand` is 0, and exactly 10 `OUT` rows exist in
   `stock_movements` for that item (the ledger agrees with the counter).

## Preconditions

- Test A (SQLite variant): none. It builds its own in-memory SQLite database.
- Test A (PostgreSQL variant) and Test B: `DATABASE_URL` starts with `postgresql`, and that database has
  been migrated (`alembic upgrade head`, revision 0003). Both are skipped on SQLite.
- **Development database only.** Test B (and the PostgreSQL variant of Test A) COMMITS and LEAVES ROWS
  BEHIND on every run: 1 `users` row (`conc-<hex>`, role warehouse, a non-bcrypt placeholder hash so
  nobody can log in as it), 1 or 2 `inventory_items` rows (`CONC-<hex>`, "Concurrency test item <hex>")
  and 10 `stock_movements` rows (reason `adjustment_damage`, note "concurrency test thread N").
  `stock_movements` is append-only and this project has no hard deletes, so the test does not clean up.
  Never run it against a database whose data you want to keep.
- The pool in `session.py` allows 5 + 10 overflow connections, so at most 15 of the 25 threads hold a
  connection at once; the rest queue for one. That still gives 15 truly simultaneous UPDATEs on one row.

## Commands

On the Docker stack (the official run, uses the `backend` container and its `.env`):

```
docker compose up -d db
docker compose run --rm backend alembic upgrade head
docker compose run --rm backend pytest app/tests/test_inventory_concurrency.py -v -s
```

(`-s` shows the one-line summary that Test B prints.) Without Docker, in `backend/`, with the four
settings variables exported and `DATABASE_URL=postgresql+psycopg2://...`:

```
alembic upgrade head
python -m pytest app/tests/test_inventory_concurrency.py -v -s
```

On plain SQLite (`python -m pytest app/tests/test_inventory_concurrency.py -v`) only Test A (SQLite)
runs; the two PostgreSQL tests show as SKIPPED.

## Expected result

```
test_a_check_constraint_refuses_direct_update_to_minus_one_sqlite PASSED
test_a_check_constraint_refuses_direct_update_to_minus_one_postgres PASSED
test_b_parallel_outs_never_take_stock_below_zero
[stock_concurrency] dialect=postgresql item_id=<n> start=10 threads=25 succeeded=10 rejected_409=15 final_quantity_on_hand=0 out_movements=10
PASSED
```

## Results

### 1. Docker stack (`docker compose run --rm backend pytest ...`)

**Result: NOT YET RUN.** Docker was not available where these changes were made.

### 2. Local PostgreSQL 16.15, outside Docker (real run, 2026-12-05 07:44 UTC)

Environment: a throwaway PostgreSQL 16.15 cluster (Ubuntu build) in a Linux container, fresh database
`aidflow_dev`, migrated with `alembic upgrade head` (`alembic current` -> `0003 (head)`), Python 3.13.18,
fake values for the non-database settings. Not the Docker stack, so it does not replace run 1.

Observed output (copied from the run):

```
============================= test session starts ==============================
platform linux -- Python 3.13.18, pytest-9.2.0, pluggy-1.7.0 -- /tmp/venv/bin/python
rootdir: /mnt/attach/project-files/aidflow/backend
configfile: pytest.ini
plugins: anyio-4.16.0
collecting ... collected 3 items

app/tests/test_inventory_concurrency.py::test_a_check_constraint_refuses_direct_update_to_minus_one_sqlite PASSED
app/tests/test_inventory_concurrency.py::test_a_check_constraint_refuses_direct_update_to_minus_one_postgres PASSED
app/tests/test_inventory_concurrency.py::test_b_parallel_outs_never_take_stock_below_zero
[stock_concurrency] dialect=postgresql item_id=2 start=10 threads=25 succeeded=10 rejected_409=15 final_quantity_on_hand=0 out_movements=10
PASSED

============================== 3 passed in 0.61s ===============================
```

Database afterwards (`psql`), showing the rows the run left behind:

```
 id |       sku       | quantity_on_hand
----+-----------------+------------------
  1 | CONC-cf3c75d105 |                0      <- Test A (PostgreSQL)
  2 | CONC-22a7166401 |                0      <- Test B

 item_id | movement_type | count
---------+---------------+-------
       2 | OUT           |    10
```

**Result: PASS** (for this local PostgreSQL run only).

### 3. Does Test B catch a broken implementation? (same database, 2026-12-05)

To check the test is not vacuous, `apply_movement` was replaced IN MEMORY ONLY (a pytest plugin kept
outside the repository; `services/stock.py` was not edited) by a naive read, check, then write version
without the conditional UPDATE. Observed:

```
E       assert 25 == 10
E        +  where 25 = len([2, 24, 9, 1, 3, 11, ...])
============================== 1 failed in 0.20s ===============================
```

All 25 threads "succeeded" against 10 units (lost updates), so Test B fails as it should. With the real
conditional UPDATE it passes (run 2).

### 4. SQLite (default test database)

```
python -m pytest app/tests/test_inventory_concurrency.py -v
... test_a_check_constraint_refuses_direct_update_to_minus_one_sqlite PASSED
... test_a_check_constraint_refuses_direct_update_to_minus_one_postgres SKIPPED
... test_b_parallel_outs_never_take_stock_below_zero SKIPPED
1 passed, 2 skipped
```

## Sign-off

Checked by (initials): ______   Date: ______
