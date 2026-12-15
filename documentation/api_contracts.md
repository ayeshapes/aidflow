# AidFlow API contracts

Status: **draft for team review**. Every planned endpoint, the one capability it requires,
and the audit action it writes. Tables are in [database_schema.md](database_schema.md).
Capabilities come only from `PERMISSIONS` in `backend/app/core/permissions.py` (17 rows);
this document does not add or change any. Endpoints for which no capability fits are listed
under [Needs a decision](#needs-a-decision), not in the module tables.

## Decisions

Items D1 to D5 are the AGENTS.md section 9 defaults. D6 onwards are the smallest options
chosen while writing this document. Each item was confirmed on 2026-12-14 (ticket P0-02); the named
person agrees; record agreement by changing the status to **agreed (name, date)**.
"Stream owner" names are not in the repository (see Q5).

| # | Decision | Source | Status | Confirm with |
|---|---|---|---|---|
| D1 | `inventory_items.quantity_on_hand` changes ONLY through `services/stock.apply_movement`, which also inserts the `stock_movements` row; the caller commits once. OUT is a conditional `UPDATE ... WHERE quantity_on_hand >= :q`; if no row is updated the whole request rolls back with **409 STOCK_TOO_LOW**. | AGENTS §9 | confirmed 2026-12-14 | Inventory stream owner |
| D2 | Receipts are stored in the Docker volume `/data/receipts` (setting `receipt_dir`). PDF, PNG, JPEG only; max 5 MB; type checked by magic bytes, not by extension or client Content-Type; stored under a server-generated name; SHA-256 computed with `sha256_file` and stored at upload. | AGENTS §9 | confirmed 2026-12-14 | Procurement stream owner |
| D3 | Beneficiary PII is encrypted with AES-256-GCM, random 12-byte nonce, key `FIELD_ENCRYPTION_KEY` (base64 of 32 random bytes), token `v1:` + base64(nonce + ciphertext + tag), AAD = `context` = `table.column` (e.g. `beneficiaries.full_name`). | AGENTS §9 | confirmed 2026-12-14 | Beneficiaries stream owner |
| D4 | Acknowledgments are signed with RSA-PSS (SHA-256) using the officer's certificate key, over a canonical JSON payload (sorted keys, `,` and `:` separators, UTF-8). A correction is a new version that points at the previous one; nothing is overwritten. | AGENTS §9 | confirmed 2026-12-14 | Distributions stream owner and PKI stream owner |
| D5 | Audit chain: `entry_hash = SHA-256(prev_hash + canonical entry)`, appended under a lock; the first `prev_hash` is 64 zeros. | AGENTS §9 | confirmed 2026-12-14 | Audit stream owner |
| D6 | **Revised by S-02 (2026-12-09).** Completing a distribution reduces stock, as a step of its own before signing, following the Implementation Plan (3.4: draft → completed → signed; tickets S-02 complete, S-03 sign). `POST /distributions/{id}/complete` calls `apply_movement(OUT, reason="distribution", reference_id=distribution.id)` for each line (item_id order) and sets status `completed` in one transaction; STOCK_TOO_LOW on any line rolls back all of it. Signing (S-03) then needs status `completed` and moves no stock. The earlier draft of D6 (signing completes it and moves stock) is replaced; migration 0004 adds the `completed` status. (Q4) | Implementation Plan 3.4, S-02 | confirmed 2026-12-14 | Distributions and Inventory stream owners; Ayesha (migration 0004) |
| D7 | **Revised 2026-12-12 (Q2, plan D3).** The officer's signing key is held by the server, encrypted (PKCS#8) under the officer's own login password (`python -m app.officer_keys protect`, mounted read-only at `/run/pki/officers`). `POST /distributions/{id}/sign` takes only `{password}`: the server checks it like a login (same lockout counter), unlocks the key in memory, rebuilds the canonical payload from the database, calls `signing.sign` and discards the key. The earlier device-side design (client signs, sends payload + signature) is replaced because the browser has no way to hold or use a PKCS#12 key today. Cost: a server compromise exposes encrypted keys, and a changed password needs `officer_keys protect` again (see documentation/signing.md). | plan D3 | confirmed 2026-12-14 | PKI stream owner |
| D8 | A field officer asking for a row that is not theirs (beneficiary, distribution, certificate) gets **404 NOT_FOUND**, not 403, so they cannot learn which ids exist. | this doc | confirmed 2026-12-14 | Ayesha (Auth & RBAC) |
| D9 | Verification endpoints (receipt hash, signature, audit chain, backup) are `POST`, write an audit entry with `outcome` `success` (verified) or `failure` (mismatch), and return 200 with the result in both cases. **Exception (Q15): receipt verify stays GET.** | this doc | confirmed 2026-12-14 | Audit stream owner |
| D10 | Reading one beneficiary (`GET /beneficiaries/{id}`) writes `beneficiary_view`, because it can return PII. List endpoints are not audited. | this doc | confirmed 2026-12-14 | Beneficiaries and Audit stream owners |
| D11 | Receiving a purchase posts one IN movement per line (`reason="purchase_receipt"`, `reference_id=purchase.id`). In-kind donations do not move stock automatically; the warehouse posts an IN movement with `reason="donation_receipt"`. | this doc | confirmed 2026-12-14 | Procurement and Inventory stream owners |
| D12 | Money crosses the API as a decimal string with two places (`"1250.00"`), parsed to `Decimal`; JSON floats are rejected with 422. Currency is fixed to `PKR` for the lab. | this doc | confirmed 2026-12-14 | Donations stream owner |
| D13 | A correction that changes quantities posts `distribution_correction` movements for the difference (OUT for an increase, IN for a decrease), in the same transaction as the new acknowledgment version. | this doc | confirmed 2026-12-14 | Distributions and Inventory stream owners |
| D14 | The CRL is a file regenerated by `POST /certificates/{serial}/revoke` and read by nginx for mTLS; there is no CRL API endpoint. **As built: the CRL file is regenerated; nginx mTLS is not built.** | this doc | confirmed 2026-12-14 | PKI stream owner |
| D15 | Admin TOTP (RFC 6238, 30 s, 6 digits, ±1 step): when an admin with TOTP enabled logs in, `/auth/login` returns `{"mfa_required": true, "mfa_token": ...}` (5-minute, single-purpose JWT) instead of an access token; the secret is stored with `encrypt_field(context="users.totp_secret")`; `totp_last_step` refuses code replay. **Design only: TOTP is not built.** | this doc | confirmed 2026-12-14 | Ayesha (Auth & RBAC) |
| D16 | **Revised by W-04 (2026-12-09).** Backups are `pg_dump --format=custom` files encrypted with AES-256-GCM under a separate key `BACKUP_KEY` (64 hex characters, `openssl rand -hex 32`, as in `.env.example`), in a binary file format whose authenticated header carries context `backups` (not the D3 base64 token: dumps are binary and streamed). SHA-256 of the encrypted file is stored in `backups.sha256`; SHA-256 of the plaintext dump, row counts and duration are in a manifest next to the file and in the `backup_create` audit entry. Restore requires the body `{"confirm": "<filename>"}`. Details and B1 to B8: [backup_restore.md](backup_restore.md). | this doc, W-04 | confirmed 2026-12-14 | Audit & backups stream owner |

### Plan questions decided (P0-02, 2026-12-14)

| Question | Decision |
|---|---|
| Q2 officer signing key | Server-held, encrypted under the officer's login password (D7) |
| Q6 reading distributions | Admin, auditor, and a field officer for their own only |
| Q6 beneficiary edit / deactivate | PATCH: `register_beneficiary`, own record. Deactivate: admin |
| Q6 certificate issue | No `POST /certificates`; script plus `pki_admin register` |
| Q6 pre-login routes (certificate login, TOTP) | Would be public auth routes; neither is built |
| Q13 purchases.donation_id | Added (migration 0005) |
| Q15 receipt verify | Stays GET |
| Restore scope | Scratch database only, never the live one |
| Reference codes (DON-001) | Not used; integer ids |

## Conventions for every endpoint

- Paths are relative to the API prefix the existing routers use. JSON in and out, except
  receipt upload (multipart) and receipt download (file).
- Every route has `Depends(require_capability("<capability>"))`, which gives 401 then 403.
- Lists are paginated with the existing pagination schema (`page`, `page_size`) and return
  `Page[T]`. Filters listed below are optional query parameters.
- Errors use `AppError` and the standard error body. Codes used below:

| HTTP | Code | When |
|---|---|---|
| 401 | UNAUTHENTICATED | Missing, invalid, expired or logged-out token (every endpoint) |
| 403 | FORBIDDEN | Role lacks the capability (every endpoint) |
| 404 | NOT_FOUND | Row does not exist, or is not the caller's own (D8). Built modules may use a specific code such as DONOR_NOT_FOUND or DONATION_NOT_FOUND |
| 409 | INVALID_STATE | Action not allowed in the row's current status |
| 409 | INVALID_TRANSITION | Status change not allowed from the row's current status (donations) |
| 409 | DUPLICATE | Unique value already used |
| 409 | STOCK_TOO_LOW | An OUT movement would make stock negative (D1) |
| 409 | PURCHASE_NOT_RECEIVABLE | `/purchases/{id}/receive` on a purchase that is not `ordered` |
| 413 | FILE_TOO_LARGE | Upload over 5 MB |
| 415 | UNSUPPORTED_FILE_TYPE | Upload is not PDF, PNG or JPEG by magic bytes |
| 422 | VALIDATION_ERROR | Body or query fails validation (every endpoint with input) |
| 422 | INVALID_SIGNATURE | Signature does not verify, or payload does not match the server's |
| 422 | CERTIFICATE_INVALID | Certificate revoked, expired, unknown or not the caller's |
| 422 | INTEGRITY_FAILED | Backup hash or decryption check failed |

401, 403 and (for endpoints with input) 422 VALIDATION_ERROR apply everywhere and are not
repeated in the "Errors" column. "—" in the audit column means the endpoint does not change
state and writes no audit entry. Audit `target` is `<entity>:<id>`.

## Donors

Built (backend/app/api/donors.py). Missing donor ids give **404 DONOR_NOT_FOUND**.

| Method | Path | Capability | Request | Response | Errors | Audit action |
|---|---|---|---|---|---|---|
| GET | /donors | view_donations | query: `status` (`active`/`inactive`), `q` (name contains, case-insensitive, `%`/`_` literal); ordered by id | 200 `Page[Donor]` | — | — |
| GET | /donors/{id} | view_donations | — | 200 `Donor` | 404 DONOR_NOT_FOUND | — |
| POST | /donors | edit_donations | `{donor_type (individual/organization), display_name (1-120), email?, phone?}` | 201 `Donor` | — | donor_create (details: `donor_type`) |
| PATCH | /donors/{id} | edit_donations | any of `{display_name, email, phone}` (at least one; email/phone may be null to clear) | 200 `Donor` | 404 DONOR_NOT_FOUND, 409 INVALID_STATE (inactive) | donor_update (details: changed field names, not values) |
| POST | /donors/{id}/deactivate | edit_donations | `{reason}` | 200 `Donor` | 404, 409 INVALID_STATE | donor_deactivate |

`Donor` = `{id, donor_type, display_name, email, phone, status, created_at, updated_at}`.
`POST /donors/{id}/deactivate` (built, P1-04): body `{reason}` (1 to 255 characters, trimmed, no other fields). Sets `status` to `inactive`; the reason is written to the `donor_deactivate` audit entry only. 404 DONOR_NOT_FOUND, 409 INVALID_STATE if already inactive. An inactive donor cannot be edited or receive donations. No reactivate route.

## Donations

Built (backend/app/api/donations.py). Lifecycle: a donation is stored as `recorded` when it
is received; the only transition is `recorded` → `void` through `/cancel`. Any other
transition is **409 INVALID_TRANSITION**. There is no `pledged` state and no `/receive`
endpoint: the model's `ck_donations_status` allows only `recorded`/`void` and `received_on`
is required (decision by Muhammad Saad Ansari, 2026-12-05: keep the model). Missing donation
ids give **404 DONATION_NOT_FOUND**.

| Method | Path | Capability | Request | Response | Errors | Audit action |
|---|---|---|---|---|---|---|
| GET | /donations | view_donations | query: `donor_id`, `donation_type`, `status`, `from`, `to` (`received_on` range, inclusive); ordered by id | 200 `Page[Donation]` | — | — |
| GET | /donations/{id} | view_donations | — | 200 `Donation` | 404 DONATION_NOT_FOUND | — |
| POST | /donations | edit_donations | `{donor_id, donation_type, amount?, description?, received_on}`; cash needs `amount`, in_kind needs `description` and no `amount`; `amount` is a decimal string > 0 with at most 2 places (D12) | 201 `Donation` | 404 DONOR_NOT_FOUND (missing **or inactive** donor) | donation_create (details: `donor_id`, `donation_type`, `amount`) |
| PATCH | /donations/{id} | edit_donations | `{description}` only (the notes); every other field is 422 | 200 `Donation` | 404 DONATION_NOT_FOUND, 409 INVALID_STATE (void) | donation_update (details: `fields`) |
| POST | /donations/{id}/cancel | edit_donations | `{reason}` (1-255), stored as `void_reason` | 200 `Donation` | 404 DONATION_NOT_FOUND, 409 INVALID_TRANSITION (already void) | donation_cancel (details: `amount`, `from`, `to`) |

`Donation` = `{id, donor_id, donation_type, amount ("0.00" string or null), currency, description, received_on, status, void_reason, created_by, created_at, updated_at}`.

## Suppliers

Built (backend/app/api/suppliers.py). Missing supplier ids give
**404 SUPPLIER_NOT_FOUND**.

| Method | Path | Capability | Request | Response | Errors | Audit action |
|---|---|---|---|---|---|---|
| GET | /suppliers | view_purchases | query: `status` (`active`/`inactive`), `q` (name contains, case-insensitive, `%`/`_` literal); ordered by id | 200 `Page[Supplier]` | — | — |
| GET | /suppliers/{id} | view_purchases | — | 200 `Supplier` | 404 SUPPLIER_NOT_FOUND | — |
| POST | /suppliers | manage_procurement | `{name (1-120), contact_name?, contact_phone?, address?}` | 201 `Supplier` | 409 DUPLICATE (name) | supplier_create (no details) |
| PATCH | /suppliers/{id} | manage_procurement | any of the create fields (at least one; contact fields may be null to clear, name may not) | 200 `Supplier` | 404 SUPPLIER_NOT_FOUND, 409 DUPLICATE, 409 INVALID_STATE (inactive) | supplier_update (details: changed field names, not values) |
| POST | /suppliers/{id}/deactivate | manage_procurement | `{reason}` | 200 `Supplier` | 404, 409 INVALID_STATE | supplier_deactivate |

`Supplier` = `{id, name, contact_name, contact_phone, address, status, created_by, created_at, updated_at}`.
`POST /suppliers/{id}/deactivate` (built, P1-04): body `{reason}` as for donors; audit `supplier_deactivate`; 404 SUPPLIER_NOT_FOUND, 409 INVALID_STATE if already inactive. An inactive supplier cannot be edited or receive new purchases.

## Purchases

Built (backend/app/api/purchases.py; `/receive` in services/stock.py). Lifecycle built:
`draft` → `ordered` (`/order`); `draft` or `ordered` → `cancelled` (`/cancel`);
`ordered` → `received` (`/receive`). Only a draft can be edited. Any other change is
**409 INVALID_STATE**, except `/receive`, which answers **409 PURCHASE_NOT_RECEIVABLE**. Missing purchase ids give
**404 PURCHASE_NOT_FOUND**, missing suppliers **404 SUPPLIER_NOT_FOUND**, missing items
**404 ITEM_NOT_FOUND**.

`total_amount` is computed on the server as the sum of `quantity × unit_price` over the
lines. It is not a request field: a body that sends `total_amount` (or any other unknown
field) is refused with **422**, so a client value can never be stored. `unit_price` is a
decimal string ≥ 0 with at most 2 places (D12); `quantity` is a strict integer > 0;
1 to 100 lines, each `item_id` once. A total over NUMERIC(12,2) is 422.

| Method | Path | Capability | Request | Response | Errors | Audit action |
|---|---|---|---|---|---|---|
| GET | /purchases | view_purchases | query: `supplier_id`, `status`, `from`, `to` (`ordered_on` range, inclusive); ordered by id | 200 `Page[Purchase]` | — | — |
| GET | /purchases/{id} | view_purchases | — | 200 `Purchase` (with `items`) | 404 PURCHASE_NOT_FOUND | — |
| POST | /purchases | manage_procurement | `{supplier_id, reference_no, ordered_on?, donation_id?, items: [{item_id, quantity, unit_price}]}` | 201 `Purchase` (status draft; `total_amount` computed) | 404 (supplier/item), 409 DUPLICATE (reference_no), 409 INVALID_STATE (inactive supplier/item), 422 VALIDATION_ERROR (donation_id missing or void) | purchase_create (details: `supplier_id`, `total_amount`, `lines`, plus `donation_id` when linked) |
| PATCH | /purchases/{id} | manage_procurement | any of `{ordered_on, items}` (items replace all lines; total recomputed) | 200 `Purchase` | 404, 404 ITEM_NOT_FOUND, 409 INVALID_STATE (not draft, inactive item) | purchase_update (details: `fields`, `total_amount`) |
| POST | /purchases/{id}/order | manage_procurement | — (`ordered_on` set to today, UTC, if empty) | 200 `Purchase` (ordered) | 404, 409 INVALID_STATE (not draft) | purchase_order (details: `from`, `to`, `total_amount`) |
| POST | /purchases/{id}/receive | record_stock_movements | — (no body; any body is ignored) | 200 `Purchase` (received; `received_at`, `received_by` set; one IN movement per line, D11) | 404 PURCHASE_NOT_FOUND, 409 PURCHASE_NOT_RECEIVABLE (not ordered, including a second receive) | purchase_receive (details: `from`, `to`, `lines`, `total_quantity`) |
| POST | /purchases/{id}/cancel | manage_procurement | `{reason}` (1-255) | 200 `Purchase` (cancelled) | 404, 409 INVALID_STATE (received or already cancelled) | purchase_cancel (details: `from`, `to`, `total_amount`, `reason`) |

`Purchase` = `{id, supplier_id, donation_id (null when not linked), reference_no, status, total_amount ("0.00" string), ordered_on, received_at, received_by, items: [{item_id, quantity, unit_price ("0.00" string)}], created_by, created_at, updated_at}`.
`receipts` is not in the response yet (receipts have their own routes, below). `/receive` locks the
purchase row (`with_for_update()`), calls `stock.apply_movement(IN, reason="purchase_receipt",
reference_id=purchase.id)` for each line in line order, and sets the status in ONE commit: if
any line fails, stock, movements and status are all unchanged. A line whose catalogue item
was switched off after ordering is still received (the goods have arrived). The model has no cancel-reason column, so the cancel `reason` is kept
in the audit entry only. PATCH replacing `items` removes the old lines of that **draft**
purchase (draft lines are working data; ordered/received lines are never changed). `donation_id` (optional, migration 0005, P1-01) links the purchase to the donation that paid
for it: it must exist and must not be void, else 422 VALIDATION_ERROR. It is set on create only;
PATCH still refuses it (422).

## Items

Built (backend/app/api/items.py). Capability for writes:
**manage_procurement** (decision by Muhammad Saad Ansari, 2026-12-05). Missing item ids
give **404 ITEM_NOT_FOUND**. `quantity_on_hand` is never accepted by these endpoints
(422); new items start at 0 and only `services/stock.apply_movement` changes it (D1).

| Method | Path | Capability | Request | Response | Errors | Audit action |
|---|---|---|---|---|---|---|
| GET | /items | view_inventory | query: `status`, `q` (name or SKU contains, case-insensitive), `low_stock` (true = `quantity_on_hand <= reorder_level`); ordered by id | 200 `Page[Item]` | — | — |
| GET | /items/{id} | view_inventory | — | 200 `Item` | 404 ITEM_NOT_FOUND | — |
| POST | /items | manage_procurement | `{sku (1-40, letters/digits/._-, stored upper-case), name (1-120), unit (1-20), reorder_level? (int ≥ 0, default 0)}` | 201 `Item` (`quantity_on_hand` 0) | 409 DUPLICATE (sku) | item_create (details: `sku`) |
| PATCH | /items/{id} | manage_procurement | any of `{name, unit, reorder_level}` (at least one, none null) | 200 `Item` | 404 ITEM_NOT_FOUND, 409 INVALID_STATE (inactive) | item_update (details: `fields`) |
| POST | /items/{id}/deactivate | manage_procurement | `{reason}` | 200 `Item` | 404, 409 INVALID_STATE | item_deactivate |

`Item` = `{id, sku, name, unit, quantity_on_hand, reorder_level, status, created_at, updated_at}`.
`POST /items/{id}/deactivate` (built, P1-04): body `{reason}` as for donors; audit `item_deactivate`; 404 ITEM_NOT_FOUND, 409 INVALID_STATE if already inactive. Stock on hand is not changed. An inactive item cannot be edited, purchased, distributed or adjusted.

## Stock movements

Built (backend/app/services/stock.py, backend/app/api/inventory.py). The paths follow the
stock task (`/inventory/...`), replacing the earlier draft `/stock-movements`.
`quantity_on_hand` changes ONLY through `stock.apply_movement` (D1); there is no endpoint
that sets it, and no PUT, PATCH or DELETE for movements (append-only).

`apply_movement(db, item_id, movement_type, quantity, *, reason, user_id, reference_id=None, note=None) -> None`:
IN adds; OUT is one `UPDATE ... WHERE quantity_on_hand >= :q`; no row changed means 404
ITEM_NOT_FOUND (no such item) or 409 STOCK_TOO_LOW. It inserts the movement row and never
commits. `movement_type` must be `"IN"`/`"OUT"`, `quantity` an int > 0 and `reason` one of the
model's reasons, else `ValueError` (a caller bug, not client input). `note` is an optional
addition to the AGENTS.md section 10 signature (Q14).

| Method | Path | Capability | Request | Response | Errors | Audit action |
|---|---|---|---|---|---|---|
| GET | /inventory/movements | view_inventory | query: `item_id`, `movement_type` (`IN`/`OUT`), `reason`, `from`, `to` (`created_at` date range, UTC, inclusive); newest first (`created_at` desc, then `id` desc) | 200 `Page[Movement]` | — | — |
| POST | /inventory/donation-receipts | record_stock_movements | `{donation_id, item_id, quantity (int > 0), note? (max 255)}`; stored as an IN movement with `reason="donation_receipt"`, `reference_id=donation_id` | 201 `Movement` | 404 DONATION_NOT_FOUND, 404 ITEM_NOT_FOUND, 409 INVALID_STATE (donation is cash or void, or item inactive) | stock_movement_create (details: `item_id`, `movement_type`, `quantity`, `reason`, `donation_id`) |
| POST | /inventory/damage | record_stock_movements | `{item_id, quantity (int > 0), note (1-255, required)}`; stored as an OUT movement with `reason="adjustment_damage"`, no reference | 201 `Movement` | 404 ITEM_NOT_FOUND, 409 INVALID_STATE (inactive item), 409 STOCK_TOO_LOW | stock_movement_create (details: `item_id`, `movement_type`, `quantity`, `reason`) |
| POST | /inventory/adjustments | record_stock_movements | `{item_id, direction ("in"/"out"), quantity (int > 0), note (1-255, the written reason, required)}`; stored with `reason="adjustment_count"` | 201 `Movement` | 404 ITEM_NOT_FOUND, 409 INVALID_STATE (inactive item), 409 STOCK_TOO_LOW | stock_movement_create (details: `item_id`, `movement_type`, `quantity`, `reason`) |

`purchase_receipt`, `distribution` and `distribution_correction` movements are created only
by their own flows. `donation_receipt` (IN for in-kind donations, D11) and `adjustment_damage`
(OUT) have their own routes above (P1-03, 2026-12-13). A donation can be received more than once
(one call per item or delivery); only a recorded in-kind donation can be received.
`Movement` = `{id, item_id, movement_type, quantity, reason, reference_id, note, user_id, created_at}`.

## Receipts

| Method | Path | Capability | Request | Response | Errors | Audit action |
|---|---|---|---|---|---|---|
| POST | /purchases/{id}/receipts | manage_procurement | multipart field `file` (PDF, PNG, JPEG; max 5 MB) | 201 `Receipt` | 404 PURCHASE_NOT_FOUND, 409 INVALID_STATE (cancelled purchase), 415 FILE_TYPE_NOT_ALLOWED (Content-Type not PDF/PNG/JPEG), 400 FILE_CONTENT_MISMATCH (first bytes not `%PDF-`, PNG signature or `FFD8FF` for the declared type), 413 FILE_TOO_LARGE (enforced while streaming), 400 EMPTY_FILE, 422 (no `file` field) | receipt_upload (details: `purchase_id`, `sha256`, `size_bytes`, `content_type`) |
| GET | /receipts/{id}/file | view_purchases | — | 200 file; `Content-Disposition: attachment` with the display name, stored content type, `X-Content-Type-Options: nosniff` | 404 NOT_FOUND, 404 FILE_MISSING | — |
| GET | /receipts/{id}/verify | verify_receipt_hash | — | 200 `{receipt_id, valid, stored_sha256, computed_sha256, reason}` (`reason`: null, `HASH_MISMATCH`, or `FILE_MISSING` with `computed_sha256` null) | 404 NOT_FOUND | receipt_verify (`outcome` success when valid, failure otherwise; details: both hashes, `reason`) |
| GET | /purchases/{id}/receipts | view_purchases | — | 200 `[ReceiptDetail]` (newest first; empty list if none) | 404 PURCHASE_NOT_FOUND | — (reads are not audited) |
| GET | /receipts/{id} | view_purchases | — | 200 `ReceiptDetail` | 404 NOT_FOUND | — (reads are not audited) |

`Receipt` = `{id, purchase_id, original_filename, content_type, size_bytes, sha256, uploaded_by, uploaded_at}`
(`stored_filename` is never returned).

`ReceiptDetail` = `Receipt` + `last_verify`: `null` if never verified, else `{verified_at, valid, reason}` from the newest `receipt_verify` audit entry for that receipt (P1-02, 2026-12-13). Decision: no `verification_status` / `verified_at` columns on `receipts`; the table stays append-only and the audit log is the only record of verifications.

Built 2026-12-05 (SEC-06). Verify is `GET`, as the receipts task asked, not `POST` as D9
says; it still writes an audit entry on every call (Q15). Draft, ordered and received
purchases accept receipts; only cancelled ones refuse them. The stored name is
`uuid4().hex` + `.pdf`/`.png`/`.jpg`; the client file name is only shown, after
`os.path.basename` (backslashes treated as separators), non-printable characters removed and a
120-character limit (`receipt` if nothing is left). Any error deletes the partial file. A
row whose `stored_filename` is not 32 hex characters + extension is treated as
FILE_MISSING and never opened. `python -m app.verify_receipts` prints `OK`, `TAMPERED` or
`FILE_MISSING` per receipt and exits 1 if any is not OK.

## Beneficiaries

Responses pass through `redact_beneficiary` (admin masked, field full, auditor no PII);
lists pass through `scope_beneficiaries` (field sees only assigned people).

| Method | Path | Capability | Request | Response | Errors | Audit action |
|---|---|---|---|---|---|---|
| GET | /beneficiaries | view_beneficiary | query: `region`, `status`, `assigned_officer_id` | 200 `Page[Beneficiary]` (scoped, redacted) | — | — |
| GET | /beneficiaries/{id} | view_beneficiary | — | 200 `Beneficiary` (redacted) | 404 (incl. not own, D8) | beneficiary_view |
| POST | /beneficiaries | register_beneficiary | `{full_name, national_id?, phone?, address?, household_size, region, assigned_officer_id?}`; for field users `assigned_officer_id` is forced to the caller | 201 `Beneficiary` (redacted) | 422 (officer not an active field user) | beneficiary_register |
| POST | /beneficiaries/{id}/assign | assign_beneficiary | `{officer_id}` | 200 `Beneficiary` (redacted) | 404, 409 INVALID_STATE (inactive), 422 (officer not an active field user) | beneficiary_assign |
| PATCH | /beneficiaries/{id} | register_beneficiary (admin, field) | any of `full_name`, `national_id`, `phone`, `address`, `household_size`, `region` (at least one; `national_id`, `phone`, `address` may be `null` to clear; no other field) | 200 `Beneficiary` (redacted by role) | 404 BENEFICIARY_NOT_FOUND (also for a field officer's non-own row), 409 INVALID_STATE (inactive), 422 | beneficiary_update (details `{fields: [names]}`) |
| POST | /beneficiaries/{id}/deactivate | assign_beneficiary (admin only) | no body | 200 `Beneficiary` (redacted) | 404, 409 INVALID_STATE (already inactive) | beneficiary_deactivate (details `{assigned_officer_id}`) |

`Beneficiary` = `{id, full_name, national_id, phone, address, household_size, region, status, assigned_officer_id, registered_by, created_at}`.
Editing and deactivating: see [Needs a decision](#needs-a-decision).

Built (backend/app/api/beneficiaries.py, 2026-12-08). As built:
- Missing and not-own ids both give **404 BENEFICIARY_NOT_FOUND** with the same body (D8).
- For the auditor the four PII fields are `null` (not removed from the body); their rows are never decrypted.
- "Officer not an active field user" is **422 VALIDATION_ERROR** (unknown id, inactive user, or a non-field role).
- Limits: `full_name` 1-120, `national_id` digits and `-` (5-20), `phone` as donors, `address` up to 255,
  `household_size` 1-50, `region` 1-60 (letters, digits, spaces, `. , ' -`); unknown fields are 422.
- A stored token that fails decryption (tampered row) gives **500 DECRYPTION_FAILED**; the row id is logged, never the token.
- Audit details: `beneficiary_register` `{assigned_officer_id}`, `beneficiary_assign` `{officer_id, previous_officer_id}`, `beneficiary_update` `{fields}` (field names, never values), `beneficiary_deactivate` `{assigned_officer_id}`, `beneficiary_view` none. Ids and field names only, never PII.
- PATCH and deactivate built 2026-12-13 (P1-05), decided: PATCH uses `register_beneficiary` and a field officer reaches only their own rows; deactivate uses `assign_beneficiary` (admin). Only the fields in the request are encrypted again (fresh nonce); the others keep their ciphertext. Deactivate takes no body: a free-text reason could hold PII, and the table has no column for it. An inactive beneficiary cannot be edited or assigned. No reactivate route. `assigned_officer_id` changes only through `/assign`.

## Distributions

Built in S-02 (2026-12-09). `signing-payload` and `sign` built in S-03 (2026-12-12); `corrections` built 2026-12-13 (P2-06).
Every route requires `sign_distribution` (field officer) and `can_sign_distribution`
(caller is `officer_id`); write routes also require that the beneficiary is assigned to
the caller and active. Someone else's distribution, or a missing one, is **404
DISTRIBUTION_NOT_FOUND**; someone else's beneficiary is **404 BENEFICIARY_NOT_FOUND** (D8).

| Method | Path | Capability | Request | Response | Errors | Audit action |
|---|---|---|---|---|---|---|
| POST | /distributions | sign_distribution | `{beneficiary_id, items: [{item_id, quantity}]}` (1-50 lines, each `item_id` once, `quantity` a strict integer > 0) | 201 `Distribution` (draft, `officer_id` = caller); no stock moves | 404 BENEFICIARY_NOT_FOUND (not own / missing), 404 ITEM_NOT_FOUND, 409 INVALID_STATE (inactive beneficiary or item), 409 STOCK_TOO_LOW (a line is more than is on hand now; advisory, a draft reserves nothing), 422 | distribution_create (details: `beneficiary_id`, `items`) |
| GET | /distributions | verify_distribution_signature | query `beneficiary_id`, `status` | 200 `Page[Distribution]`, field: own only; admin and auditor: all; newest first | 422 | — |
| GET | /distributions/{id} | verify_distribution_signature | — | 200 `Distribution` | 404 | — |
| PATCH | /distributions/{id} | sign_distribution | `{items}` (replaces every line) | 200 `Distribution` | 404, 409 INVALID_STATE (not draft, inactive beneficiary or item), 409 STOCK_TOO_LOW, 422 | distribution_update (details: `items`) |
| POST | /distributions/{id}/cancel | sign_distribution | `{reason}` (1-255 characters, stored in `cancel_reason`) | 200 `Distribution` (cancelled) | 404, 409 INVALID_STATE (not draft), 422 | distribution_cancel (details: `from`, `to`; the free-text reason is **not** copied into the audit log) |
| POST | /distributions/{id}/complete | sign_distribution | — (no body) | 200 `Distribution` (completed, `completed_at` set); one OUT movement per line (D6) | 404, 409 INVALID_STATE (not draft, inactive beneficiary or item), **409 STOCK_TOO_LOW (nothing moves, status stays draft)** | distribution_complete (details: `from`, `to`, `beneficiary_id`, `items`, `total_quantity`); a 409 writes `outcome=failure` with `{code}` |
| POST | /distributions/{id}/signing-payload | sign_distribution | — | 200 `{version, payload}` (canonical JSON the server would sign now; preview only) | 404, 409 INVALID_STATE (not completed) | — (no state change) |
| POST | /distributions/{id}/sign | sign_distribution | `{password}` (the officer's login password; nothing else is accepted) | 200 `{distribution_id, status: "signed", signed_at, acknowledgment}` with `Acknowledgment` v1; **no stock movement** (already done by complete, D6) | 404, 409 INVALID_STATE (not completed / already signed), **403 INVALID_CREDENTIALS** (wrong password; counts toward the login lockout; 403 not 401 so the web app does not log the officer out), 422 CERTIFICATE_INVALID (none valid: missing, revoked, expired), 422 SIGNING_KEY_UNAVAILABLE (key file missing or protected under another password) | distribution_sign (details: `from`, `to`, `version`, `certificate_serial`, `payload_sha256`); a refusal writes `outcome=failure` with `{code}`; never the password or signature |
| POST | /distributions/{id}/corrections | sign_distribution (own) | `{items, correction_reason, password}`; `items` is the complete corrected list | 201 `Acknowledgment` (version n+1) | 404, 403 INVALID_CREDENTIALS, 409 INVALID_STATE (not signed, or no change), 409 STOCK_TOO_LOW, 409 INTEGRITY_FAILED (record no longer matches its signature), 422 CERTIFICATE_INVALID | acknowledgment_correct |

On `sign` the server builds the payload itself from the database; the client never sends one.
Payload (canonical JSON, sorted keys, no spaces): `{beneficiary_id, distribution_id, items: [{item_id, quantity}] sorted by item_id, officer_id, signed_at (UTC, whole seconds, Z), version}`. Beneficiary by id only, never PII.
`Distribution` = `{id, beneficiary_id, officer_id, status, items: [{item_id, quantity}], created_at, completed_at, signed_at, cancelled_at, cancel_reason}`
(never beneficiary PII; `items` sorted by `item_id`). Status: `draft` → `completed` → `signed`, or `draft` → `cancelled`.
A completed distribution cannot be cancelled; undoing it is a correction (D13, S-03).
Reads need `verify_distribution_signature` (P1-06, decided 2026-12-12): admin and auditor read all, a field officer only their own.

## Acknowledgments

| Method | Path | Capability | Request | Response | Errors | Audit action |
|---|---|---|---|---|---|---|
| GET | /distributions/{id}/acknowledgments | verify_distribution_signature (field: own only; admin and auditor: any) | — | 200 `[Acknowledgment]` (all versions, oldest first) | 404 | — |
| POST | /acknowledgments/{id}/verify | verify_distribution_signature (field: own distributions only) | — | 200 `{acknowledgment_id, signature_valid, payload_hash_match, certificate_status (valid, revoked, expired, untrusted or invalid), previous_version_linked}` in both the good and the bad case (D9) | 404 (missing, or not own for a field officer) | acknowledgment_verify (`outcome=failure` unless all four checks are good) |

`Acknowledgment` = `{id, distribution_id, version, supersedes_id, payload, payload_sha256, signature, certificate_serial, signed_by, correction_reason, signed_at}`.
The payload holds no PII (beneficiary by id only), so these routes need no redaction.

## Certificates

| Method | Path | Capability | Request | Response | Errors | Audit action |
|---|---|---|---|---|---|---|
| GET | /certificates | view_certificates | query: `user_id`, `status` | 200 `Page[Certificate]` (field: own only, via `restrict_to_own` on `user_id`) | — | — |
| GET | /certificates/{serial} | view_certificates | — | 200 `Certificate` | 404 (incl. not own) | — |
| POST | /certificates/{serial}/revoke | revoke_certificates | `{reason}`, one of `unspecified`, `key_compromise`, `affiliation_changed`, `superseded`, `cessation_of_operation` | 200 `Certificate` (revoked; CRL file regenerated, D14) | 404 CERTIFICATE_NOT_FOUND, 409 INVALID_STATE (already revoked), 422, 503 PKI_NOT_CONFIGURED (issuing CA not mounted; nothing changed) | certificate_revoke |

`Certificate` = `{serial, user_id, subject_cn, fingerprint_sha256, status, not_before, not_after, issued_at, revoked_at, revocation_reason, certificate_pem}`.
Built (W-03). `{serial}` is hex, case-insensitive, colons and leading zeros allowed; it is
stored as lowercase hex without leading zeros. A malformed serial is 404, like an unknown one.
Issuing a certificate over the API: see [Needs a decision](#needs-a-decision). Until that is
decided, certificates are issued with `scripts/generate_certificates.sh` and recorded with
`python -m app.pki_admin register` (audit action `certificate_register`); see
[pki.md](pki.md).

## Audit log

| Method | Path | Capability | Request | Response | Errors | Audit action |
|---|---|---|---|---|---|---|
| GET | /audit-logs | view_audit_log | query: `action`, `actor_id`, `target`, `outcome`, `from`, `to` | 200 `Page[AuditEntry]` (newest first) | — | — |
| POST | /audit-logs/verify | view_audit_log | `{from_id?, to_id?}` (default: whole chain) | 200 `{valid, checked, first_bad_id, head_hash}` | — | audit_chain_verify |

`AuditEntry` = `{id, created_at, actor_id, action, target, outcome, details, prev_hash, entry_hash}`.

Built in W-02 (2026-12-09). `from` and `to` are ISO date-times and inclusive; other filters are
exact matches; `outcome` must be `success`, `failure` or `denied` (else 422). Verify accepts no
body or `{}`; `from_id`/`to_id` must be at least 1 and `from_id <= to_id` (else 422); unknown
keys are 422. The `audit_chain_verify` entry has target `audit_log:chain` and details
`{from_id, to_id, valid, checked, first_bad_id, head_hash}`. Chain format, locking and
limitations: [audit_chain.md](audit_chain.md).

## Backups

| Method | Path | Capability | Request | Response | Errors | Audit action |
|---|---|---|---|---|---|---|
| GET | /backups | manage_backups | query: `status` | 200 `Page[Backup]` | — | — |
| POST | /backups | manage_backups | — | 201 `Backup` (completed or failed) | — | backup_create |
| POST | /backups/{id}/verify | manage_backups | — | 200 `{backup_id, hash_match, decrypts}` | 404 | backup_verify |
| POST | /backups/{id}/restore | manage_backups | `{confirm: "<filename>"}` | 200 restore check result (scratch database) | 404, 409 INVALID_STATE, 422 CONFIRM_MISMATCH or INTEGRITY_FAILED, 503 | backup_verify, backup_restore |

**I-04 (2026-12-13): the four routes are built.** `restore` restores into a scratch database only (never the live one), drops it again and returns the check result (`ok`, rows, audit chain, step times); wrong `confirm` is 422 CONFIRM_MISMATCH, a changed file 422 INTEGRITY_FAILED, missing client tools or key 503 BACKUP_UNAVAILABLE. `verify` also returns `ok`, `dump_hash_match` and `error`. The scripts
`scripts/backup.sh` and `scripts/restore.sh` and the service functions in `services/backups.py`
that these routes will call are built; see [backup_restore.md](backup_restore.md), "For I-04".
The scripts already write the audit actions below: `backup_create` (target `backup:<id>`, details
filename, hashes, size, duration, row counts), `backup_verify` (details hash_match, decrypts,
dump_hash_match, error) and `backup_restore` with `details.mode = "scratch"` (restore into a
scratch database, step times, row comparison). No key, PII or data values are in any of them.

`Backup` = `{id, filename, sha256, size_bytes, key_version, status, error, created_by, created_at, completed_at}`.
The `backup_restore` entry is written after the restore, with the pre-restore chain head in
`details` (Q8).

## Cert-login and TOTP

| Method | Path | Capability | Request | Response | Errors | Audit action |
|---|---|---|---|---|---|---|
| POST | /users/{id}/totp/reset | manage_users | `{reason}` | 200 `{user_id, totp_enabled: false}` | 404, 409 INVALID_STATE (not enabled) | totp_reset |

The other cert-login and TOTP endpoints cannot hold a capability or have none that fits;
they are in the next section.

## Needs a decision

No existing capability fits these endpoints. Each row gives the smallest option; until the
team picks one, these routes are not built. Choosing an option never adds a capability; if
the team wants a new one, that is a permission-table change (permissions.py,
permissions.js and test_permissions.py together) and is out of scope here.

| Method | Path | Request → Response | Audit action | Why nothing fits | Options (recommended first) | Decide with |
|---|---|---|---|---|---|---|
| POST | /certificates | `{user_id, public_key_pem or csr_pem, validity_days}` → 201 `Certificate` | certificate_issue | Only viewing and revoking are named | `manage_users` (admin; issuing a user credential); `revoke_certificates` (admin) | PKI stream owner, Ayesha |
| POST | /auth/cert-login | client certificate verified by nginx mTLS, forwarded in a trusted header → 200 token (same shape as `/auth/login`); 401 | cert_login | Runs before the caller is authenticated, like the existing `/auth/login` | Public auth route with no capability, allow-listed in the permission sweep like `/auth/login`; the endpoint checks `pki.is_valid` | Ayesha, PKI stream owner |
| POST | /auth/totp/verify | `{mfa_token, code}` → 200 token; 401 (bad/expired token or code) | totp_login | Second login step, before full authentication | Public auth route like `/auth/login`, accepting only an `mfa_token` (D15) | Ayesha |
| POST | /auth/totp/enroll | → 200 `{otpauth_uri}` (shown once; secret stored encrypted, not yet enabled); 409 INVALID_STATE (already enabled) | totp_enroll | Enrolling your own second factor is not named | `manage_users` (all admins hold it; TOTP is admin-only); authentication only (`get_current_user`, like logout) | Ayesha |
| POST | /auth/totp/confirm | `{code}` → 200 `{totp_enabled: true}`; 422 (wrong code) | totp_enable | as above | as above | Ayesha |

## Audit action names

All snake_case, `<entity>_<verb>`. Each state-changing request writes exactly one entry
(movements created inside a flow are covered by that flow's entry).

donor_create, donor_update, donor_deactivate, donation_create, donation_update,
donation_cancel, supplier_create, supplier_update, supplier_deactivate, purchase_create,
purchase_update, purchase_order, purchase_receive, purchase_cancel, receipt_upload,
receipt_verify, item_create, item_update, item_deactivate, stock_movement_create,
beneficiary_register, beneficiary_view, beneficiary_assign, beneficiary_update,
beneficiary_deactivate, distribution_create, distribution_update, distribution_cancel,
distribution_complete, distribution_sign, acknowledgment_correct, acknowledgment_verify, certificate_issue,
certificate_register, certificate_revoke, audit_chain_verify, backup_create, backup_verify, backup_restore,
cert_login, totp_enroll, totp_enable, totp_login, totp_reset.

## Open questions

| # | Question | Answer (confirmed 2026-12-14, P0-02) |
|---|---|---|
| Q1 | What is the submission date? It decides which modules are built first and which stay documented only. | **Date still to be filled in by the owner (not recorded in the repository).** Order kept as AGENTS.md section 11; Phases 6 and 7 stay cuttable. |
| Q2 | Where do officer private keys live? | Server-held, encrypted (PKCS#8) under the officer's login password, as in D7 (revised 2026-12-12). The device-side design is rejected; "not hardware-backed" is listed as a limitation. |
| Q3 | What does admin see of beneficiary data? | Masked, as `BENEFICIARY_PII` says today (last 4 characters). No unmask route. Holds for exports and audit details: audit entries carry ids and field names only. |
| Q4 | Does completing a distribution reduce stock? | Yes, through `stock.apply_movement` when it is **completed** (`POST /distributions/{id}/complete`), before signing (D6 as revised in S-02, following Implementation Plan 3.4). |
| Q5 | Who owns each stream (names for the "Confirm with" column)? | One-person project: the "Confirm with" column is historical. Only Ayesha (Auth & RBAC) is named in the repository (HANDOFF.md). |
| Q6 | Which capability for each row in [Needs a decision](#needs-a-decision)? | The two beneficiary rows were decided and built on 2026-12-13 (P1-05, see the beneficiaries section). The rest are decided in the table above: certificate issue by script, pre-login routes public if ever built. |
| Q7 | Should donor contact fields be encrypted like beneficiary PII? | No; donors are not in `BENEFICIARY_PII_FIELDS` and all data is synthetic. |
| Q8 | A restore rolls `audit_logs` back to the backup's point in time. Keep a copy of newer entries elsewhere? | Store the pre-restore chain head in the `backup_restore` entry only. |
| Q9 | `token_denylist` rows past expiry may be purged, which is a hard delete. Accept as the one exception? | Yes (existing behaviour; the row has no audit value after expiry). |
| Q10 | Existing auth, users and health endpoints are not repeated here (their files were outside this task's read list), and D15 changes the `/auth/login` response for admins with TOTP. | Decision: document them with the TOTP work if it is built; otherwise they stay in the code and README only. |
| Q11 | The error code names above must match `core/errors.py`, which was not read for this task. | Decision: codes are added to `core/errors.py` when the first endpoint uses them; the permission sweep and route tests exercise the codes in use. |
| Q12 | Duplicate beneficiary detection: encrypted `national_id` (random nonce) cannot carry a UNIQUE index. | No duplicate detection. Alternative: an HMAC-SHA256 lookup column under a separate key. |
| Q13 | The purchases task asks for an optional `donation_id` (must exist and not be void). `purchases` has no such column. Add it (migration, model change) in a later task? | Built 2026-12-13 (P1-01): migration 0005 adds `purchases.donation_id` (nullable FK, RESTRICT, indexed). A missing or void donation is 422. A donation's "cancelled" state is `void` in the model. |
| Q14 | The stock task says adjustments store reason "adjustment", but the model CHECK allows only `adjustment_count` and `adjustment_damage` (no migration in a module task). Also, AGENTS.md section 10 has no `note` parameter on `apply_movement`, but adjustments must store their written reason. | Adjustments are stored as `adjustment_count` for both directions, with the written reason in `note`. `apply_movement` gained an optional keyword `note=None` (existing call shape unchanged); AGENTS.md section 10 should get the same one-word addition. `adjustment_damage` and `donation_receipt` got their own routes on 2026-12-13 (P1-03). |
| Q15 | The receipts task asks for `GET /receipts/{id}/verify`; D9 says verification endpoints are `POST` (they write an audit entry). | Built as `GET` per the task, still audited. Decision (P0-02): the route stays GET and D9 carries the exception. The receipts list and single-receipt reads are built (P1-02). nginx `client_max_body_size` must be at least `6m` for `/api/` or uploads near 5 MB are refused by nginx with its own 413. |
| Q16 | `audit.record` gained an optional keyword `commit=True` (W-02), so `app.seed` can keep its single transaction. The plan's signature `record(db, user_id, action, entity, entity_id, details)` still differs from the code (HANDOFF section 3, point 1). | Code form kept, all callers unchanged; only `app.seed` passes `commit=False`. Decision: the code form stays; the Implementation Plan is updated to match. Other audit decisions (fail-loud on a failed audit write, where the head hash is kept): audit_chain.md, A1 to A5. |
