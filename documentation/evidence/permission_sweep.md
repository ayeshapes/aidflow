# Permission sweep (I-06)

Generated 2026-12-13 17:51 UTC by `scripts/permission_sweep.py`. **Result: PASS**: 78 routes, 390 route x caller checks, 0 problem(s).

Every route of the app is read from `app.routes` and called once per caller, against a throw-away in-memory database with one active user per role. Path parameters use a dummy id (`999999`) and no body, so only the permission decision is measured.

- `allow NNN`: the caller got through the permission check (any status except 401, 403 or 5xx; e.g. 200, 404 for the dummy id, 422 for the empty body).
- `deny 401`: no credentials. `deny 403`: logged in, but the role lacks the capability.
- `**FAIL** NNN (want ...)`: the status disagrees with the matrix.

| Route | Policy | anonymous | admin | warehouse | field | auditor |
|---|---|---|---|---|---|---|
| `POST /api/acknowledgments/{acknowledgment_id}/verify` | verify_distribution_signature | deny 401 | allow 404 | deny 403 | allow 404 | allow 404 |
| `GET /api/audit-logs` | view_audit_log | deny 401 | allow 200 | deny 403 | deny 403 | allow 200 |
| `POST /api/audit-logs/verify` | view_audit_log | deny 401 | allow 200 | deny 403 | deny 403 | allow 200 |
| `POST /api/auth/login` | public | allow 422 | allow 422 | allow 422 | allow 422 | allow 422 |
| `POST /api/auth/logout` | any authenticated | deny 401 | allow 200 | allow 200 | allow 200 | allow 200 |
| `GET /api/auth/me` | any authenticated | deny 401 | allow 200 | allow 200 | allow 200 | allow 200 |
| `GET /api/backups` | manage_backups | deny 401 | allow 200 | deny 403 | deny 403 | deny 403 |
| `POST /api/backups` | manage_backups | deny 401 | allow 409 | deny 403 | deny 403 | deny 403 |
| `POST /api/backups/{backup_id}/restore` | manage_backups | deny 401 | allow 422 | deny 403 | deny 403 | deny 403 |
| `POST /api/backups/{backup_id}/verify` | manage_backups | deny 401 | allow 404 | deny 403 | deny 403 | deny 403 |
| `GET /api/beneficiaries` | view_beneficiary | deny 401 | allow 200 | deny 403 | allow 200 | allow 200 |
| `POST /api/beneficiaries` | register_beneficiary | deny 401 | allow 422 | deny 403 | allow 422 | deny 403 |
| `GET /api/beneficiaries/{beneficiary_id}` | view_beneficiary | deny 401 | allow 404 | deny 403 | allow 404 | allow 404 |
| `PATCH /api/beneficiaries/{beneficiary_id}` | register_beneficiary | deny 401 | allow 422 | deny 403 | allow 422 | deny 403 |
| `POST /api/beneficiaries/{beneficiary_id}/assign` | assign_beneficiary | deny 401 | allow 422 | deny 403 | deny 403 | deny 403 |
| `POST /api/beneficiaries/{beneficiary_id}/deactivate` | assign_beneficiary | deny 401 | allow 404 | deny 403 | deny 403 | deny 403 |
| `GET /api/certificates` | view_certificates | deny 401 | allow 200 | deny 403 | allow 200 | allow 200 |
| `GET /api/certificates/{serial}` | view_certificates | deny 401 | allow 404 | deny 403 | allow 404 | allow 404 |
| `POST /api/certificates/{serial}/revoke` | revoke_certificates | deny 401 | allow 422 | deny 403 | deny 403 | deny 403 |
| `GET /api/distributions` | verify_distribution_signature | deny 401 | allow 200 | deny 403 | allow 200 | allow 200 |
| `POST /api/distributions` | sign_distribution | deny 401 | deny 403 | deny 403 | allow 422 | deny 403 |
| `GET /api/distributions/{distribution_id}` | verify_distribution_signature | deny 401 | allow 404 | deny 403 | allow 404 | allow 404 |
| `PATCH /api/distributions/{distribution_id}` | sign_distribution | deny 401 | deny 403 | deny 403 | allow 422 | deny 403 |
| `GET /api/distributions/{distribution_id}/acknowledgments` | verify_distribution_signature | deny 401 | allow 404 | deny 403 | allow 404 | allow 404 |
| `POST /api/distributions/{distribution_id}/cancel` | sign_distribution | deny 401 | deny 403 | deny 403 | allow 422 | deny 403 |
| `POST /api/distributions/{distribution_id}/complete` | sign_distribution | deny 401 | deny 403 | deny 403 | allow 404 | deny 403 |
| `POST /api/distributions/{distribution_id}/corrections` | sign_distribution | deny 401 | deny 403 | deny 403 | allow 422 | deny 403 |
| `POST /api/distributions/{distribution_id}/sign` | sign_distribution | deny 401 | deny 403 | deny 403 | allow 422 | deny 403 |
| `POST /api/distributions/{distribution_id}/signing-payload` | sign_distribution | deny 401 | deny 403 | deny 403 | allow 404 | deny 403 |
| `GET /api/docs` | public | allow 200 | allow 200 | allow 200 | allow 200 | allow 200 |
| `HEAD /api/docs` | public | allow 200 | allow 200 | allow 200 | allow 200 | allow 200 |
| `GET /api/donations` | view_donations | deny 401 | allow 200 | allow 200 | deny 403 | allow 200 |
| `POST /api/donations` | edit_donations | deny 401 | allow 422 | deny 403 | deny 403 | deny 403 |
| `GET /api/donations/{donation_id}` | view_donations | deny 401 | allow 404 | allow 404 | deny 403 | allow 404 |
| `PATCH /api/donations/{donation_id}` | edit_donations | deny 401 | allow 422 | deny 403 | deny 403 | deny 403 |
| `POST /api/donations/{donation_id}/cancel` | edit_donations | deny 401 | allow 422 | deny 403 | deny 403 | deny 403 |
| `GET /api/donors` | view_donations | deny 401 | allow 200 | allow 200 | deny 403 | allow 200 |
| `POST /api/donors` | edit_donations | deny 401 | allow 422 | deny 403 | deny 403 | deny 403 |
| `GET /api/donors/{donor_id}` | view_donations | deny 401 | allow 404 | allow 404 | deny 403 | allow 404 |
| `PATCH /api/donors/{donor_id}` | edit_donations | deny 401 | allow 422 | deny 403 | deny 403 | deny 403 |
| `POST /api/donors/{donor_id}/deactivate` | edit_donations | deny 401 | allow 422 | deny 403 | deny 403 | deny 403 |
| `GET /api/health` | public | allow 200 | allow 200 | allow 200 | allow 200 | allow 200 |
| `POST /api/inventory/adjustments` | record_stock_movements | deny 401 | deny 403 | allow 422 | deny 403 | deny 403 |
| `POST /api/inventory/damage` | record_stock_movements | deny 401 | deny 403 | allow 422 | deny 403 | deny 403 |
| `POST /api/inventory/donation-receipts` | record_stock_movements | deny 401 | deny 403 | allow 422 | deny 403 | deny 403 |
| `GET /api/inventory/movements` | view_inventory | deny 401 | allow 200 | allow 200 | allow 200 | allow 200 |
| `GET /api/items` | view_inventory | deny 401 | allow 200 | allow 200 | allow 200 | allow 200 |
| `POST /api/items` | manage_procurement | deny 401 | deny 403 | allow 422 | deny 403 | deny 403 |
| `GET /api/items/{item_id}` | view_inventory | deny 401 | allow 404 | allow 404 | allow 404 | allow 404 |
| `PATCH /api/items/{item_id}` | manage_procurement | deny 401 | deny 403 | allow 422 | deny 403 | deny 403 |
| `POST /api/items/{item_id}/deactivate` | manage_procurement | deny 401 | deny 403 | allow 422 | deny 403 | deny 403 |
| `GET /api/openapi.json` | public | allow 200 | allow 200 | allow 200 | allow 200 | allow 200 |
| `HEAD /api/openapi.json` | public | allow 200 | allow 200 | allow 200 | allow 200 | allow 200 |
| `GET /api/purchases` | view_purchases | deny 401 | allow 200 | allow 200 | deny 403 | allow 200 |
| `POST /api/purchases` | manage_procurement | deny 401 | deny 403 | allow 422 | deny 403 | deny 403 |
| `GET /api/purchases/{purchase_id}` | view_purchases | deny 401 | allow 404 | allow 404 | deny 403 | allow 404 |
| `PATCH /api/purchases/{purchase_id}` | manage_procurement | deny 401 | deny 403 | allow 422 | deny 403 | deny 403 |
| `POST /api/purchases/{purchase_id}/cancel` | manage_procurement | deny 401 | deny 403 | allow 422 | deny 403 | deny 403 |
| `POST /api/purchases/{purchase_id}/order` | manage_procurement | deny 401 | deny 403 | allow 404 | deny 403 | deny 403 |
| `GET /api/purchases/{purchase_id}/receipts` | view_purchases | deny 401 | allow 404 | allow 404 | deny 403 | allow 404 |
| `POST /api/purchases/{purchase_id}/receipts` | manage_procurement | deny 401 | deny 403 | allow 422 | deny 403 | deny 403 |
| `POST /api/purchases/{purchase_id}/receive` | record_stock_movements | deny 401 | deny 403 | allow 404 | deny 403 | deny 403 |
| `GET /api/receipts/{receipt_id}` | view_purchases | deny 401 | allow 404 | allow 404 | deny 403 | allow 404 |
| `GET /api/receipts/{receipt_id}/file` | view_purchases | deny 401 | allow 404 | allow 404 | deny 403 | allow 404 |
| `GET /api/receipts/{receipt_id}/verify` | verify_receipt_hash | deny 401 | allow 404 | allow 404 | deny 403 | allow 404 |
| `GET /api/suppliers` | view_purchases | deny 401 | allow 200 | allow 200 | deny 403 | allow 200 |
| `POST /api/suppliers` | manage_procurement | deny 401 | deny 403 | allow 422 | deny 403 | deny 403 |
| `GET /api/suppliers/{supplier_id}` | view_purchases | deny 401 | allow 404 | allow 404 | deny 403 | allow 404 |
| `PATCH /api/suppliers/{supplier_id}` | manage_procurement | deny 401 | deny 403 | allow 422 | deny 403 | deny 403 |
| `POST /api/suppliers/{supplier_id}/deactivate` | manage_procurement | deny 401 | deny 403 | allow 422 | deny 403 | deny 403 |
| `GET /api/users` | manage_users | deny 401 | allow 200 | deny 403 | deny 403 | deny 403 |
| `POST /api/users` | manage_users | deny 401 | allow 422 | deny 403 | deny 403 | deny 403 |
| `GET /api/users/{user_id}` | manage_users | deny 401 | allow 404 | deny 403 | deny 403 | deny 403 |
| `POST /api/users/{user_id}/activate` | manage_users | deny 401 | allow 404 | deny 403 | deny 403 | deny 403 |
| `POST /api/users/{user_id}/deactivate` | manage_users | deny 401 | allow 404 | deny 403 | deny 403 | deny 403 |
| `PATCH /api/users/{user_id}/role` | manage_users | deny 401 | allow 422 | deny 403 | deny 403 | deny 403 |
| `GET /docs/oauth2-redirect` | public | allow 200 | allow 200 | allow 200 | allow 200 | allow 200 |
| `HEAD /docs/oauth2-redirect` | public | allow 200 | allow 200 | allow 200 | allow 200 | allow 200 |

## Expected roles per policy (capability roles come from the matrix literal in `test_permissions.py`)

| Policy | Roles |
|---|---|
| `verify_distribution_signature` | admin, field, auditor |
| `view_audit_log` | admin, auditor |
| public | everyone, including anonymous |
| any authenticated | any logged-in role |
| `manage_backups` | admin |
| `view_beneficiary` | admin, field, auditor |
| `register_beneficiary` | admin, field |
| `assign_beneficiary` | admin |
| `view_certificates` | admin, field, auditor |
| `revoke_certificates` | admin |
| `sign_distribution` | field |
| `view_donations` | admin, warehouse, auditor |
| `edit_donations` | admin |
| `record_stock_movements` | warehouse |
| `view_inventory` | admin, warehouse, field, auditor |
| `manage_procurement` | warehouse |
| `view_purchases` | admin, warehouse, auditor |
| `verify_receipt_hash` | admin, warehouse, auditor |
| `manage_users` | admin |
