# Evidence: over-distribution is refused and leaves stock unchanged (S-02)

| Field | Value |
|---|---|
| Ticket | S-02, "Done when: over-distribution returns 409 and leaves stock unchanged" (Implementation Plan). Also the plan's extra test "parallel over-distribution (R-07)". |
| Test files | `backend/app/tests/test_distributions.py` (API, SQLite), `backend/app/tests/test_distribution_concurrency.py` (PostgreSQL only) |
| Control | Integrity and availability of stock: a distribution can never take more than is on hand |
| Date of the runs below | 2026-12-09 |
| Where | Local PostgreSQL 16.15 at migration 0004 (not yet the team's Docker stack; re-run there with the command below) |

## Objective

1. **Single request.** A draft asks for more than is on hand when it is completed. The API answers
   409 `STOCK_TOO_LOW`; no `stock_movements` row is written; `quantity_on_hand` of every item is
   unchanged, including items on lines that would have succeeded on their own; the distribution stays
   `draft`; an `distribution_complete` audit entry with `outcome=failure` is written.
2. **Parallel requests.** 25 drafts, each for 1 unit of a plentiful item (100 on hand, processed first)
   and 1 unit of a scarce item (10 on hand), are completed by 25 threads at the same moment.

## Expected result

1. As described above (`test_over_distribution_is_409_and_leaves_stock_unchanged`,
   `test_failure_on_any_line_rolls_back_every_line`, `test_two_drafts_cannot_both_take_the_last_units`).
2. Exactly 10 completions succeed and 15 get 409 `STOCK_TOO_LOW`; the scarce item ends at 0 and the
   plentiful one at 90 (the 15 failures also gave back the plentiful unit they had already taken);
   exactly 10 `distribution` OUT movements per item; 10 drafts completed, 15 still draft.

## How to run

```
docker compose run --rm backend pytest app/tests/test_distributions.py -q
docker compose run --rm backend pytest app/tests/test_distribution_concurrency.py -v -s
```

The concurrency test COMMITS and LEAVES ROWS BEHIND (append-only ledger): one field user
(`dconc-<hex>`, placeholder hash, cannot log in), one beneficiary (region "Concurrency Test"), two
items (`DCONC-<hex>`), 25 distributions and their movements and lines. Run it only on a development
database.

## Actual result (PostgreSQL)

```
platform linux -- Python 3.13.18, pytest-9.2.0, pluggy-1.7.0 -- <venv>/bin/python
collecting ... collected 1 item
app/tests/test_distribution_concurrency.py::test_parallel_completions_never_over_distribute 
[distribution_concurrency] dialect=postgresql threads=25 completed=10 rejected_409=15 scarce_final=0 plenty_final=90 out_movements_per_item=10
PASSED
============================== 1 passed in 1.38s ===============================
```

API tests on SQLite: `69 passed` (`app/tests/test_distributions.py`).

## Pass / fail

PASS on local PostgreSQL 16 and in-process SQLite. Docker stack run pending.
