# AidFlow Access Control Policy

Owner: not named in the repository for this document (`documentation/api_contracts.md` D8 names
Ayesha as the Auth & RBAC owner; the team should confirm who owns the policy).
Written 2026-12-15 against `main` at merge `2fed6a3`. All data in AidFlow is synthetic
(`AGENTS.md` section 1 and section 6 rule 8).
Related: `documentation/how_to_guard_endpoints.md`, `documentation/evidence/permission_sweep.md`,
`documentation/pki.md`, `documentation/signing.md`, `documentation/audit_chain.md`,
`documentation/risk/`.

**How to read this document.** Paths are relative to the repository root. Every rule has an ID
(`AC-nn`) and names what holds it in place:

- **Enforced by**: the code that does it.
- **Tested by**: the test that fails if the behaviour changes (`file::test_name`).
- **Convention**: written down, but no code or test stops a breach.
- **not verified**: it could not be confirmed in the code or the evidence. Every such item is
  repeated in [section 15](#15-rules-that-could-not-be-confirmed).

Test and sweep results quoted from the repository are marked *recorded*; they were not re-run when
this policy was written. Section 14 says exactly what to run to re-check them.

## 1. Purpose and scope

**Purpose.** State who may do what in AidFlow, how accounts and passwords are handled, how login is
protected, who holds certificate and signing authority, and how any of this is changed. AidFlow is a
lab-scale CS-353 Information Security project (`AGENTS.md` section 1); this policy describes the
system as built, not a production deployment.

**In scope**

- The four application roles and the capability matrix (`backend/app/core/permissions.py`).
- Beneficiary PII visibility by role.
- User accounts, passwords, tokens, login rate limit and lockout.
- Officer certificates, the revocation authority and the authority to sign distributions.
- The process for changing permissions.

**Out of scope (covered elsewhere or not controlled by the application)**

- Backup and recovery rules: a separate policy. Only the access rule for backups is stated here.
- TLS, CA operation and crypto details: `documentation/pki.md`, `documentation/cryptography.md`.
- Risk assessment: `documentation/risk/`.
- Who holds the host laptop, the Docker daemon, the root CA passphrase, `.env` and `secrets/`.
  These are outside the application and no code limits them (convention only, see section 9).

**Authority.** The server is the only authority. The frontend copy of the table
(`frontend/src/auth/permissions.js`) and the route guard (`frontend/src/auth/ProtectedRoute.jsx`)
only decide what to show; their own header comments say editing them in the browser grants nothing.

## 2. Roles

There are exactly four roles. The repository contains no separate job descriptions for them, so each
role is described here only by what the matrix gives it (counts are from `PERMISSIONS`; section 4
has the full matrix).

| Role | Capabilities held | What the matrix gives it |
|---|---|---|
| `admin` | 14 of 17 | Manages users, donations and donors; registers and assigns beneficiaries (PII masked); revokes certificates; reads the audit log; runs backups. Read-only on purchases and inventory. Cannot record stock, run procurement, or sign distributions. |
| `warehouse` | 6 of 17 | Procurement (suppliers, items, purchases, receipt upload) and stock movements. Reads donations, purchases, inventory, and verifies receipt hashes. No access to beneficiaries, distributions, certificates, users, audit log or backups. |
| `field` | 6 of 17 | Reads inventory; registers beneficiaries; creates, completes, signs and corrects distributions; reads own beneficiaries, own distributions and own certificates (full PII for own beneficiaries). |
| `auditor` | 8 of 17 | Read and verify only: donations, purchases, receipts, inventory, beneficiaries (no PII), distribution signatures, certificates and the audit log. Holds no capability that changes business data. |

| ID | Rule | Enforced by | Tested by |
|---|---|---|---|
| AC-01 | Only `admin`, `warehouse`, `field`, `auditor` exist. The database refuses any other value. | `backend/app/models/user.py` (`Role`, check constraint `ck_users_role`); `backend/app/schemas/user.py` (`UserCreate.role`, `RoleUpdate.role`) | `backend/app/tests/test_auth.py::test_create_user_invalid_input_is_422` (role `root`), `::test_change_role` (role `god`) |
| AC-02 | An account has one role (a single `users.role` column). | `backend/app/models/user.py` | Structural; no separate test |
| AC-03 | The role and the active flag come from the database on every request. The `role` claim in the token is informational only, so a role change or deactivation applies to the very next request. | `backend/app/core/permissions.py` (`get_current_user`); `backend/app/core/security.py` (`create_access_token` docstring) | `backend/app/tests/test_auth.py::test_role_comes_from_database_not_token`, `::test_deactivated_user_token_stops_working_immediately` |
| AC-04 | A role that is not in a table gets nothing (fail closed): no capability, and no PII. | `backend/app/core/permissions.py` (`require_capability`, `BENEFICIARY_PII.get(role, NONE)`, `restrict_to_own`) | `backend/app/tests/test_permissions.py::test_role_without_a_pii_rule_sees_none`, `::test_field_officer_sees_only_assigned_beneficiaries` (warehouse gets `[]`) |

Development accounts `admin1`, `warehouse1`, `field1`, `auditor1` are created by
`backend/app/seed.py`. They share one password typed at a hidden prompt; the password is not in the
repository. They are for the lab only.

## 3. Least privilege

| ID | Rule | Enforced by | Tested by |
|---|---|---|---|
| AC-05 | Endpoints ask for a capability, never a role name. No module under `backend/app/api/` may name a role or call `require_roles`. | `backend/app/core/permissions.py` (`require_capability`); convention in `documentation/how_to_guard_endpoints.md` section 1 | `backend/app/tests/test_permissions.py::test_endpoints_do_not_hard_code_roles` |
| AC-06 | Every route needs a valid token unless it is on the public allow-list: `GET /api/health`, `POST /api/auth/login`, `GET`/`HEAD` `/api/docs`, `/api/openapi.json` and `/docs/oauth2-redirect`. | `backend/app/core/permissions.py` (`get_current_user`); allow-list `PUBLIC_ROUTES` in `backend/app/tests/test_security.py` | `backend/app/tests/test_security.py` (SEC-01: `test_sec01_protected_route_returns_401_without_credentials`, `test_sec01_public_allowlist_has_no_stale_entries`) |
| AC-07 | Authentication comes first: no, bad, expired or logged-out token, unknown or inactive user all give the same 401 `Not authenticated`. Only then is the table read (403 `You do not have permission to do this`). | `backend/app/core/permissions.py` (`_unauthorized`, `_forbidden`, `require_capability`) | `backend/app/tests/test_permissions.py::test_no_token_is_401_not_403`, `::test_matrix_row` |
| AC-08 | A capability marked own-only gives a field officer only their own rows. Someone else's row answers 404, the same as a missing row (D8), so ids cannot be probed. | `backend/app/core/permissions.py` (`OWN_ONLY`, `restrict_to_own`, `can_access_row`); `backend/app/services/beneficiaries.py`, `services/distributions.py`, `services/certificates.py`; decision D8 in `documentation/api_contracts.md` | `test_permissions.py::test_can_view_beneficiary_single_row`; `test_beneficiaries.py::test_sec04_officer_a_cannot_read_officer_b_beneficiary`; `test_sec07_api.py::test_who_may_sign`, `::test_who_may_read_and_verify`; `test_certificates.py::test_field_lists_only_own`, `::test_get_own_and_not_others` (all under `backend/app/tests/`) |
| AC-09 | An admin cannot change their own role or deactivate themselves (409 `SELF_CHANGE_FORBIDDEN`). The acting admin therefore always stays an active admin. | `backend/app/api/users.py` (`change_role`, `_set_active`) | `backend/app/tests/test_auth.py::test_admin_cannot_lock_themselves_out` |
| AC-10 | The frontend mirror of the table is for display only. A vitest test compares it with a literal copy of the backend table. | `frontend/src/auth/permissions.js`, `frontend/src/auth/ProtectedRoute.jsx` | `frontend/src/auth/permissions.test.js` (`PERMISSIONS mirrors the backend table`) |
| AC-11 | Every route is called by every role and by an anonymous caller and compared with the matrix. A route missing from the expectation lists fails the sweep, and so does a stale list entry. | `backend/app/tests/test_permission_sweep.py` (`ROUTE_CAPABILITY`, `ANY_AUTHENTICATED`, `PUBLIC_ROUTES`); `scripts/permission_sweep.py` | `backend/app/tests/test_permission_sweep.py`; *recorded* result in `documentation/evidence/permission_sweep.md` (generated 2026-12-13 17:51 UTC: 78 routes, 390 route x caller checks, 0 problems) |

**Separation of duties, as a consequence of the matrix** (`PERMISSIONS`, checked by
`test_permissions.py::test_matrix_row`): the role that registers and assigns beneficiaries (`admin`)
cannot sign distributions; the role that signs (`field`) cannot revoke certificates, read the audit
log or manage users; the role that records stock (`warehouse`) cannot see beneficiaries; the
`auditor` can change nothing. No test names this as a separate rule; it follows from the table.

## 4. Capability x role matrix

Source of truth: `PERMISSIONS` in `backend/app/core/permissions.py`. At `2fed6a3` it is identical to
the expected matrix `EXPECTED` in `backend/app/tests/test_permissions.py`, to `PERMISSIONS` in
`frontend/src/auth/permissions.js`, and to the `BACKEND_MATRIX` literal in
`frontend/src/auth/permissions.test.js` (compared as text when this policy was written; nothing at
run time compares the frontend files with the backend file, see section 11).

`Y` = holds the capability. Qualifiers come from `OWN_ONLY` and `BENEFICIARY_PII` in the same file.

| Capability | admin | warehouse | field | auditor | Routes it guards (from `documentation/evidence/permission_sweep.md`) |
|---|---|---|---|---|---|
| `manage_users` | Y | | | | `/api/users` (list, create, get), `/{id}/role`, `/{id}/activate`, `/{id}/deactivate` |
| `edit_donations` | Y | | | | create/update/cancel donations; create/update/deactivate donors |
| `view_donations` | Y | Y | | Y | read donations and donors |
| `manage_procurement` | | Y | | | create/update/deactivate suppliers and items; create/update/order/cancel purchases; upload receipts |
| `view_purchases` | Y | Y | | Y | read purchases, receipts (and files), suppliers |
| `verify_receipt_hash` | Y | Y | | Y | `GET /api/receipts/{id}/verify` |
| `record_stock_movements` | | Y | | | inventory adjustments, damage, donation receipts; `POST /api/purchases/{id}/receive` |
| `view_inventory` | Y | Y | Y (read only) | Y | `GET /api/items`, `/api/inventory/movements` |
| `register_beneficiary` | Y | | Y (to self; own rows) | | `POST` and `PATCH /api/beneficiaries` |
| `assign_beneficiary` | Y | | | | `/assign` and `/deactivate` on a beneficiary |
| `view_beneficiary` | Y (PII masked) | | Y (own assigned only, full PII) | Y (no PII) | `GET /api/beneficiaries`, `/{id}` |
| `sign_distribution` | | | Y (own only) | | create, update, cancel, complete, signing-payload, sign, corrections on distributions |
| `verify_distribution_signature` | Y | | Y (own only) | Y | `GET /api/distributions` (list, one, acknowledgments); `POST /api/acknowledgments/{id}/verify` |
| `view_audit_log` | Y | | | Y | `GET /api/audit-logs`; `POST /api/audit-logs/verify` |
| `view_certificates` | Y | | Y (own only) | Y | `GET /api/certificates`, `/{serial}` |
| `revoke_certificates` | Y | | | | `POST /api/certificates/{serial}/revoke` |
| `manage_backups` | Y | | | | list, create, verify, restore-check backups |

Counts: 17 capabilities x 4 roles = 68 role/capability checks. Y cells per role: admin 14,
warehouse 6, field 6, auditor 8.

| ID | Rule | Enforced by | Tested by |
|---|---|---|---|
| AC-12 | The server answers each (capability, role) cell exactly as the matrix says: 200 if held, 403 if not, 401 without a token. | `backend/app/core/permissions.py` | `backend/app/tests/test_permissions.py::test_matrix_row` (68 cases), `::test_table_has_exactly_the_matrix_rows_and_roles`, `::test_real_users_endpoint_follows_manage_users`; field token against admin routes: `backend/app/tests/test_sec_02_03_11.py` (SEC-02) |
| AC-13 | A typo in a capability name stops the app at start-up instead of locking everyone out. `require_roles` rejects roles the table does not know. | `backend/app/core/permissions.py` (`roles_with`, `require_roles`, import-time `assert`s) | `backend/app/tests/test_permissions.py::test_unknown_capability_fails_when_route_is_defined`, `::test_require_roles_rejects_roles_the_table_does_not_know` |

**Routes outside the matrix.** Public: see AC-06 (including the Swagger UI and the OpenAPI document,
which anyone can fetch). Any logged-in role: `GET /api/auth/me` and `POST /api/auth/logout`
(`ANY_AUTHENTICATED` in `backend/app/tests/test_permission_sweep.py`).

**Mappings that are easy to misread** (from `ROUTE_CAPABILITY` in the same file):

- Distribution reads use `verify_distribution_signature`, not `sign_distribution`.
- Beneficiary deactivation uses `assign_beneficiary` (admin only); beneficiary edits use
  `register_beneficiary` (own rows only for a field officer).
- The item catalogue (create, edit, deactivate) uses `manage_procurement`, so only `warehouse` can
  edit it; `admin` can read it.
- `POST /api/audit-logs/verify` uses `view_audit_log`, so an auditor may run it; it writes an
  `audit_chain_verify` entry (`backend/app/api/audit_logs.py`).
- Restoring a backup is a check into a scratch database, never a restore of the live one
  (`backend/app/api/backups.py`); the caller must type the backup file name as `confirm`
  (`backend/app/services/backup_api.py`, 422 `CONFIRM_MISMATCH`).

## 5. Beneficiary PII visibility per role

PII fields: `full_name`, `national_id`, `phone`, `address` (`BENEFICIARY_PII_FIELDS` in
`backend/app/core/permissions.py`). Every beneficiary response passes through `to_out` in
`backend/app/services/beneficiaries.py`.

| Role | Can read beneficiaries | PII fields in the response | Rows visible |
|---|---|---|---|
| `admin` | yes | **masked**: the last 4 characters are shown, the rest become `*`; a value of 4 characters or fewer is fully `*` (`mask_value`) | all |
| `field` | yes | **full** | only beneficiaries assigned to them; others answer 404 |
| `auditor` | yes | **none**: the fields are removed and the stored ciphertext is never decrypted | all |
| `warehouse` | no (403) | none | none |
| anonymous | no (401) | none | none |

Non-PII fields returned to every reading role: `id`, `household_size`, `region`, `status`,
`assigned_officer_id`, `registered_by`, `created_at`. Example of masking with the synthetic test
value in `backend/app/tests/test_permissions.py`: `national_id` `3520212345671` becomes
`*********5671` for an admin; `full_name` keeps its last four letters.

| ID | Rule | Enforced by | Tested by |
|---|---|---|---|
| AC-14 | Redaction by role is done in one place. Admin masked, field full, auditor none, any other role none. | `backend/app/core/permissions.py` (`BENEFICIARY_PII`, `redact_beneficiary`, `mask_value`) | `backend/app/tests/test_permissions.py::test_admin_sees_masked_values`, `::test_auditor_sees_no_pii_at_all`, `::test_field_officer_sees_full_values_and_input_is_not_mutated`, `::test_mask_value_edge_cases`; `backend/app/tests/test_beneficiaries.py::test_get_redacts_by_role_and_audits_the_view` |
| AC-15 | A role that may see no PII never causes a decryption. | `backend/app/services/beneficiaries.py` (`to_out`) | `backend/app/tests/test_beneficiaries.py::test_auditor_reads_never_decrypt` |
| AC-16 | PII is stored encrypted (AES-256-GCM, field `context` bound as AAD `beneficiaries.<column>`). A row whose ciphertext fails its integrity check is refused (500 `DECRYPTION_FAILED`), not shown. | `backend/app/services/beneficiaries.py` (`ENCRYPTED_COLUMNS`, `_decrypt_pii`), `backend/app/services/crypto.py` | `backend/app/tests/test_beneficiaries.py::test_sec04_raw_select_shows_only_v1_tokens`, `::test_tampered_row_is_refused_not_shown` |
| AC-17 | A field officer sees only their own beneficiaries in lists and single reads; a field officer registering a beneficiary is always the assigned officer. | `backend/app/services/beneficiaries.py` (`beneficiaries_query`, `get_visible_or_404`, `register`) | `backend/app/tests/test_beneficiaries.py::test_sec04_officer_a_cannot_read_officer_b_beneficiary`, `::test_sec04_officer_list_contains_only_own_rows`, `::test_field_officer_registers_to_themselves_and_sees_full_pii` |
| AC-18 | Reading one beneficiary is audited (`beneficiary_view`, decision D10). Lists are not audited. | `backend/app/api/beneficiaries.py` | `backend/app/tests/test_beneficiaries.py::test_get_redacts_by_role_and_audits_the_view`, `::test_list_is_paginated_filtered_redacted_and_not_audited` |
| AC-19 | No PII in the audit log, in validation errors, or in distribution and signature records (those name a beneficiary by id only). | `backend/app/api/beneficiaries.py`, `backend/app/services/acknowledgments.py` (`build_payload`), `backend/app/schemas/distribution.py` | `backend/app/tests/test_beneficiaries.py::test_sec04_no_pii_in_audit_details`, `::test_validation_error_never_echoes_submitted_pii`; `backend/app/tests/test_beneficiary_update.py::test_audit_entry_has_field_names_only_never_values`; `backend/app/tests/test_sec07_api.py::test_payload_is_deterministic_and_has_no_pii` |

**Property to be aware of.** An admin reads PII masked but can still create and edit any beneficiary
record, because `admin` holds `register_beneficiary` and `PATCH` reaches every row for it
(`backend/app/services/beneficiaries.py::update`; tested by
`backend/app/tests/test_beneficiary_update.py::test_admin_edits_any_record_and_sees_masked_pii`).

**Other personal data is not redacted by role.** Donor `email` and `phone`
(`backend/app/schemas/donor.py::DonorOut`) and supplier `contact_name` and `contact_phone`
(`backend/app/schemas/supplier.py::SupplierOut`) are returned in full to every role that holds the
read capability (`view_donations`: admin, warehouse, auditor; `view_purchases`: same three). The
`BENEFICIARY_PII` rules cover beneficiaries only.

## 6. Account lifecycle

Accounts are created and switched off. They are never deleted.

| Step | Who | How | Enforced by | Tested by |
|---|---|---|---|---|
| Create the first admin | operator with shell access to the backend container | `python -m app.create_admin <username>`; password typed at a hidden prompt and checked with the same policy as the API | `backend/app/create_admin.py` | not verified (no test of this script found) |
| Create any other user | `admin` (`manage_users`) | `POST /api/users` with `username`, `password`, `role`; extra fields are refused; username is lower-cased and must match `^[a-z0-9][a-z0-9._-]{2,49}$`; a duplicate is 409 `USERNAME_TAKEN` | `backend/app/api/users.py`, `backend/app/services/users.py`, `backend/app/schemas/user.py` (`UserCreate`) | `backend/app/tests/test_auth.py::test_create_user_and_new_user_can_log_in`, `::test_create_user_invalid_input_is_422`, `::test_duplicate_username_is_409` |
| Change a role | `admin` | `PATCH /api/users/{id}/role`; not on yourself; takes effect on the next request | `backend/app/api/users.py` (`change_role`); AC-03, AC-09 | `backend/app/tests/test_auth.py::test_change_role`, `::test_admin_cannot_lock_themselves_out` |
| Deactivate | `admin` | `POST /api/users/{id}/deactivate`; not on yourself; login is refused and existing tokens stop working at once | `backend/app/api/users.py` (`_set_active`), `backend/app/services/auth.py` (`authenticate`), `backend/app/core/permissions.py` (`get_current_user`) | `backend/app/tests/test_auth.py::test_deactivate_then_activate`, `::test_deactivated_user_token_stops_working_immediately`, `::test_inactive_user_cannot_log_in_even_with_correct_password` |
| Reactivate | `admin` | `POST /api/users/{id}/activate` | same | `backend/app/tests/test_auth.py::test_deactivate_then_activate` |
| Delete | nobody | There is no `DELETE` route for users or for any other resource in `backend/app/api/`. Accounts are only switched off so audit records keep pointing at a real user row. | `backend/app/api/users.py` (comment on `deactivate`), `backend/app/models/user.py` (comment on `is_active`) | `backend/app/tests/test_auth.py::test_no_hard_delete` (405); the same for beneficiaries, certificates, distributions, donations, items, purchases, suppliers, receipts and inventory in their own test files (for example `test_beneficiaries.py::test_no_delete_route`). No single test covers every route. |
| Log out | the user | `POST /api/auth/logout` adds the token's `jti` to `token_denylist` | `backend/app/api/auth.py`, `backend/app/models/token_denylist.py` | `backend/app/tests/test_auth.py::test_logout_denylists_token` |

| ID | Rule | Enforced by | Tested by |
|---|---|---|---|
| AC-20 | Only an admin creates, re-roles, activates or deactivates accounts; every one of those actions is audited (`user_create`, `role_change`, `user_activate`, `user_deactivate`). The password is never put in the audit entry. | `backend/app/api/users.py` | `backend/app/tests/test_auth.py::test_non_admin_gets_403_and_anonymous_gets_401`, `::test_audit_record_called_for_each_event` |
| AC-21 | A user record never leaves the API with its password hash. | `backend/app/schemas/user.py` (`UserOut` has no hash field) | `backend/app/tests/test_auth.py::test_password_hash_never_appears_in_any_response`, `::test_me_returns_current_user_without_hash` |
| AC-22 | Beneficiaries, certificates, distributions, donations, purchases, stock movements and audit rows are deactivated, cancelled or revoked, never deleted. `stock_movements` and `audit_logs` are append-only for the application database role **when** `APP_DATABASE_URL` is set; otherwise only application code keeps them append-only. | convention `AGENTS.md` section 6 rule 5; `backend/alembic/versions/0006_append_only_app_role.py`; `docker-compose.yml` (`DATABASE_URL: ${APP_DATABASE_URL:-...}`) | the per-resource no-delete tests above; *recorded* `documentation/evidence/P1-07/update_denied.txt` (`permission denied for table audit_logs`) |

**What the code does not do on a lifecycle change** (nothing in `backend/app/api/users.py` or
`backend/app/services/users.py` does it):

- Deactivating a user or changing their role does not revoke their certificates and does not
  reassign their beneficiaries. An admin must revoke certificates separately (section 9).
- There is no route to unlock a locked account; a lock ends on its own (section 8).
- One child-table delete exists: a correction removes a distribution line that the officer left out
  (`db.delete(old[item_id])` in `backend/app/services/acknowledgments.py::correct_distribution`).
  The earlier signed version keeps its own copy of the old lines in its stored payload, and the
  stock difference is recorded as a stock movement. The distribution itself is never deleted.

## 7. Password rules

| ID | Rule | Value | Enforced by | Tested by |
|---|---|---|---|---|
| AC-23 | Minimum length | 12 characters | `backend/app/schemas/user.py` (`MIN_PASSWORD_LENGTH`, `validate_password_policy`) | `backend/app/tests/test_auth.py::test_password_of_exactly_12_chars_is_accepted`, `::test_create_user_invalid_input_is_422` |
| AC-24 | Maximum length | 72 bytes of UTF-8 (a bcrypt limit; longer is refused, not truncated) | `backend/app/schemas/user.py`, `backend/app/core/security.py` (`BCRYPT_MAX_BYTES`) | `backend/app/tests/test_auth.py::test_create_user_invalid_input_is_422` (73 characters), `::test_verify_password_handles_overlong_and_garbage` |
| AC-25 | A password of only spaces is refused. There are no other composition rules (no required digits, case or symbols). | `backend/app/schemas/user.py`; `AGENTS.md` section 6 rule 9 | `backend/app/tests/test_auth.py::test_create_user_invalid_input_is_422` |
| AC-26 | Stored as a salted bcrypt hash, cost 12 (`$2b$12$`). No column holds a plaintext password. | `backend/app/core/security.py` (`BCRYPT_COST`, `hash_password`); `backend/app/models/user.py` | `backend/app/tests/test_auth.py::test_hash_is_bcrypt_cost_12_and_salted`, `::test_db_stores_bcrypt_hash_not_plaintext`; `backend/app/tests/test_sec_02_03_11.py::test_sec03_every_stored_hash_is_bcrypt_and_none_contains_the_plaintext`, `::test_sec03_same_password_gets_different_hashes` |
| AC-27 | Passwords and tokens are never logged or put in an audit entry, and the request models hide them from `repr`. | `backend/app/core/security.py` (module docstring), `backend/app/schemas/auth.py`, `backend/app/schemas/user.py` | `backend/app/tests/test_auth.py::test_login_never_logs_the_password`; `backend/app/tests/test_sec_02_03_11.py::test_sec03_plaintext_and_hashes_do_not_reach_the_logs`; `backend/app/tests/test_sec07_api.py::test_password_and_key_never_appear_in_audit_or_responses` |
| AC-28 | A wrong username and a wrong password look identical, and an unknown username still costs one bcrypt check. | `backend/app/services/auth.py` (`authenticate`), `backend/app/core/security.py` (`burn_dummy_verification`) | `backend/app/tests/test_auth.py::test_wrong_username_and_wrong_password_look_identical`, `::test_unknown_user_still_runs_a_bcrypt_check` (checks that bcrypt runs; response time is not measured, so equal timing is not verified) |
| AC-29 | The first admin and the seed users get their password at a hidden prompt, never from a file, argument or environment variable, and it must pass the same policy. | `backend/app/create_admin.py`, `backend/app/seed.py` | seed: `backend/app/tests/test_seed.py::test_password_is_read_with_getpass_and_never_printed`, `::test_policy_is_checked_with_validate_password_policy`; `create_admin.py`: no test found (not verified) |

**Login accepts what was stored.** `LoginRequest` only bounds length (username 1 to 100, password 1
to 256) and states no policy, so a login error does not teach the rules (`backend/app/schemas/auth.py`).

**Not implemented** (no route, no column and no code for any of these in `backend/app/`): changing
or resetting a password, password expiry, password history, a check against known-breached
passwords, forcing a change at first login. The password-cracking lab that would measure bcrypt
against fast digests is *recorded* as **NOT YET RUN** in `documentation/evidence/password_cracking.md`.
If a password is ever changed outside the API, the officer's signing key must be protected again
(`documentation/signing.md`, Limits).

## 8. Tokens, login rate limit and lockout

**Tokens** (`backend/app/core/security.py`, `backend/app/core/config.py`):

| Property | Value | Source |
|---|---|---|
| Format and algorithm | JWT, HS256; the server fixes the allowed algorithm and refuses `alg: none` | `settings.jwt_algorithm` default `HS256`; `decode_access_token` |
| Lifetime | 30 minutes by default (`access_token_expire_minutes`; also the default in `.env.example` and `docker-compose.yml`). The value in the running `.env` is not verified. | `backend/app/core/config.py` |
| Required claims | `exp`, `sub`, `jti`; a token missing one is refused | `decode_access_token` (tested by `backend/app/tests/test_auth.py::test_token_missing_jti_is_rejected`) |
| Revocation | logout stores the `jti` in `token_denylist` until the token would expire anyway | `backend/app/api/auth.py` |
| Secret | `JWT_SECRET` from the environment; the app does not start without it. A minimum strength is not enforced in code (not verified). | `backend/app/core/config.py` |

**Login protection.** Two mechanisms apply to `POST /api/auth/login`.

| ID | Control | Exact value | Enforced by | Tested by |
|---|---|---|---|---|
| AC-30 | Rate limit | **5 attempts per 60 seconds** for each (client IP, lower-cased username) pair, sliding window. The 6th is 429 `RATE_LIMITED` with a `Retry-After` header. It applies to unknown usernames too. Refused attempts are not counted, so hammering does not extend the wait. Requests that fail validation do not use up attempts. | `backend/app/core/rate_limit.py` (`LOGIN_MAX_ATTEMPTS = 5`, `LOGIN_WINDOW_SECONDS = 60`, `SlidingWindowLimiter`); called first in `backend/app/api/auth.py` (`login`) | `backend/app/tests/test_login_protection.py` (limiter tests, `::test_sixth_attempt_in_a_minute_is_429_in_the_standard_shape`, `::test_429_does_not_reveal_whether_the_account_exists`, `::test_validation_errors_do_not_use_up_attempts`); `backend/app/tests/test_sec_02_03_11.py::test_sec11_six_rapid_bad_logins_return_429` |
| AC-31 | Lockout | **5 consecutive failed logins lock the account for 15 minutes.** The counter and `locked_until` live in the database (`users.failed_login_count`, `users.locked_until`), changed by one atomic `UPDATE`. A correct password is refused while locked. Attempts while locked are not counted and do not extend the lock. A success, or an expired lock, resets the counter. | `backend/app/services/auth.py` (`MAX_FAILED_LOGINS = 5`, `LOCKOUT_DURATION = timedelta(minutes=15)`, `authenticate`, `_register_failure`, `_clear_failures`); `backend/alembic/versions/0002_login_lockout.py` | `backend/app/tests/test_login_protection.py::test_failures_are_counted_and_fifth_one_locks_for_15_minutes`, `::test_locked_account_refuses_even_the_correct_password`, `::test_attempts_while_locked_do_not_extend_the_lock`, `::test_success_resets_the_counter_so_failures_must_be_consecutive`, `::test_lock_expires_and_the_user_gets_a_clean_slate` |
| AC-32 | Same answer for every login failure (unknown user, wrong password, inactive, locked): 401 `Invalid username or password`. The real reason goes only to the audit log (`login_failure`); the lockout is audited once, at the 5th failure (`account_locked`). | `backend/app/api/auth.py`, `backend/app/services/auth.py` | `backend/app/tests/test_login_protection.py::test_locked_account_looks_exactly_like_an_unknown_user`, `::test_lockout_is_audited_once_at_the_fifth_failure`, `::test_inactive_user_with_right_password_is_not_counted_as_a_failure` |
| AC-33 | Signing and correcting a distribution re-check the officer's password with the same function, so a wrong password at the signing screen uses the same lockout counter (5 wrong passwords lock the login too). The IP-and-username rate limiter is **not** applied there (`login_limiter` is called only from `login`). | `backend/app/services/acknowledgments.py` (`sign_distribution`, `correct_distribution` call `auth_svc.authenticate`) | `backend/app/tests/test_sec07_api.py::test_wrong_password_never_signs_is_audited_and_counts_toward_lockout` |

**Interaction of the two.** For an existing user the 5th bad password locks the account; the 6th
request in the same minute is then stopped by the rate limiter (429) before authentication runs. For
an unknown user only the rate limiter acts (`documentation/testing_report.md`, limitations 3).

**Where the client IP comes from.** `docker-compose.yml` starts uvicorn with `--proxy-headers
--forwarded-allow-ips=*`, and the backend publishes no host port; nginx overwrites `X-Forwarded-For`
with the real peer address (`nginx/snippets/proxy_common.conf`). Application code never reads
`X-Forwarded-For` itself (`backend/app/core/rate_limit.py` docstring). Behaviour behind the real
nginx was not re-checked for this policy (not verified). `nginx/` contains no `limit_req` directive.

**Known properties and limits**

- The limiter keeps its counters in process memory. It resets on restart, and with N uvicorn workers
  an attacker gets N times the limit. The compose command starts a single process. The lockout is in
  the database and is not affected (`backend/app/core/rate_limit.py` docstring;
  `documentation/testing_report.md`, limitation 4).
- Anyone who knows a username can lock that account for 15 minutes with 5 bad guesses, an admin
  account included. They cannot extend the lock (`backend/app/services/auth.py`). Nothing in the
  repository says whether the team accepts this trade-off.
- Rate-limited requests are not audited, by design (`documentation/testing_report.md`, limitation 2).

## 9. Certificate and signing authority

Hierarchy (`documentation/pki.md` section 1, values from `scripts/generate_certificates.sh`):
Root CA (RSA 4096, 3650 days by default, key encrypted, offline) issues the Intermediate CA (RSA
3072, 1825 days), which issues the server certificate and the officer certificates (RSA 3072, 365
days). The intermediate CRL lifetime is 30 days (`INT_CRL_DAYS`; `pki_crl_days` in
`backend/app/core/config.py`).

| Action | Who holds the authority | Enforced by | Tested by |
|---|---|---|---|
| Create the CAs, issue an officer certificate | The PKI owner, on the host, with the root CA passphrase: `scripts/generate_certificates.sh`. The root key is not mounted into any container. This is a host-level control, not an application capability. | `docker-compose.yml`: the backend mounts `./secrets/pki/intermediate` (read-only), `./secrets/pki/crl` and `./secrets/pki/officers` (read-only); nginx mounts only the server certificate and key (comment: not the whole `secrets/` folder, which also holds the CA key); `scripts/check_no_private_keys.sh` fails a key outside `secrets/` | `scripts/test_generate_certificates.sh`, `scripts/test_check_no_private_keys.sh` (exist; contents not read, not re-run; not verified) |
| Record an issued certificate for a user | An operator with shell access to the backend container: `python -m app.pki_admin register`. It refuses a private key, a CA certificate, a certificate not issued directly by our intermediate, a certificate without `clientAuth`, a non-RSA key or one under 2048 bits, an expired certificate, an unknown or inactive user, and a duplicate. It does **not** limit registration to `field` users (it only prints a note for other roles). It audits `certificate_register` with **no actor** (`actor_id=None`, details `via: pki_admin`), because it is a command-line tool. | `backend/app/pki_admin.py`, `backend/app/services/certificates.py` (`register_certificate`), `backend/app/services/pki.py` (`parse_client_certificate`) | `backend/app/tests/test_certificates.py::test_cli_register_and_reject_duplicate`, `::test_cli_register_refuses_private_key_and_unknown_user`; `backend/app/tests/test_pki.py::test_parse_good_officer_certificate`, `::test_parse_refuses_private_key_without_echoing_it`, `::test_parse_rejects` |
| Protect an officer's signing key under their login password | An operator: `python -m app.officer_keys protect` (PKCS#8, best available password encryption), file mounted read-only. | `backend/app/services/officer_keys.py` | `backend/app/tests/test_sec07_api.py::test_protect_unlock_roundtrip_and_wrong_password`, `::test_unlock_refuses_key_that_does_not_match_certificate`, `::test_protect_refuses_non_rsa_and_weak_keys` |
| List or read certificates | `admin` and `auditor`: all. `field`: own only (another officer's serial is 404). | `backend/app/api/certificates.py`, `backend/app/services/certificates.py` | `backend/app/tests/test_certificates.py::test_list_permissions`, `::test_field_lists_only_own`, `::test_get_own_and_not_others`, `::test_get_permissions` |
| **Revoke a certificate** | `admin` only (`revoke_certificates`), with a reason. Already revoked is 409. The CRL is regenerated in the same step; if the CA is not mounted the change is rolled back (503 `PKI_NOT_CONFIGURED`). Certificates are never deleted. Audited as `certificate_revoke`. | `backend/app/api/certificates.py`, `backend/app/services/certificates.py` (`revoke_certificate`) | `backend/app/tests/test_certificates.py::test_revoke_permissions`, `::test_revoke_updates_row_crl_and_is_valid`, `::test_revoke_twice_is_409`, `::test_revoke_without_ca_is_503_and_changes_nothing`, `::test_no_delete_route` |
| **Sign a distribution** | A `field` officer, for their **own** distribution only, in status `completed`. The officer re-enters their login password; the server checks it like a login, picks the officer's newest certificate that passes `pki.is_valid`, unlocks the key in memory, signs with RSA-PSS SHA-256, writes the acknowledgment and the status change in one commit, and drops the key. `admin`, `warehouse` and `auditor` get 403; another officer gets 404. A refused signing (bad password, invalid certificate, key unavailable, wrong state) is audited as `distribution_sign` with outcome `failure`. | `backend/app/api/distributions.py`, `backend/app/services/acknowledgments.py` (`sign_distribution`, `signing_certificate`), `backend/app/services/signing.py`, `backend/app/services/officer_keys.py` | `backend/app/tests/test_sec07_api.py::test_who_may_sign`, `::test_sign_verify_then_database_tampering_is_detected`, `::test_wrong_password_never_signs_is_audited_and_counts_toward_lockout`, `::test_no_certificate_and_expired_certificate_cannot_sign`, `::test_double_sign_and_wrong_states_give_409` |
| Correct a signed distribution | The same `field` officer (own, status `signed`), again with their password. It creates a new signed version that supersedes the previous one; earlier versions are never changed; it is refused if the record no longer matches its signature (409 `INTEGRITY_FAILED`). | `backend/app/services/acknowledgments.py` (`correct_distribution`) | `backend/app/tests/test_corrections.py::test_correction_adds_a_version_and_moves_only_the_difference`, `::test_wrong_password_and_no_change_are_refused`, `::test_a_tampered_record_cannot_be_corrected` (test names read; bodies not read, see section 15) |
| Verify a signature | `admin`, `auditor`, and a `field` officer for their own distributions. Always answers 200 with `signature_valid`, `payload_hash_match`, `certificate_status`, `previous_version_linked`; audited as `acknowledgment_verify`. | `backend/app/api/acknowledgments.py`, `backend/app/services/acknowledgments.py` (`verify`, `certificate_status`) | `backend/app/tests/test_sec07_api.py::test_who_may_read_and_verify`, `::test_revoked_certificate_fails_verification_even_though_the_maths_is_right`, `::test_certificate_from_another_ca_is_untrusted` |

| ID | Rule | Enforced by | Tested by |
|---|---|---|---|
| AC-34 | A certificate is valid only if it is known, `active`, inside its dates, and not in the current CRL. A CRL that is unreadable, not signed by our intermediate, or past its `nextUpdate` makes every certificate invalid (fails closed). With no CRL file at all (unit tests, PKI not set up) only the database decides. | `backend/app/services/pki.py` (`is_valid`, `_crl_allows`) | `backend/app/tests/test_pki.py::test_revoked_in_database_is_not_valid`, `::test_expired_is_not_valid`, `::test_serial_listed_in_crl_is_not_valid_even_if_database_says_active`, `::test_crl_signed_by_another_key_fails_closed`, `::test_expired_crl_fails_closed`, `::test_garbage_crl_fails_closed`, `::test_no_crl_file_means_database_decides` (test names read; bodies not read, see section 15); `backend/app/tests/test_sec07_api.py::test_no_certificate_and_expired_certificate_cannot_sign` |
| AC-35 | The officer's signing key is held by the server, encrypted under the officer's login password, and must match the certificate's public key. Wrong password, missing file, corrupt file and mismatched key all give the same error. | `backend/app/services/officer_keys.py` (`unlock`) | `backend/app/tests/test_sec07_api.py::test_protect_unlock_roundtrip_and_wrong_password`, `::test_unlock_refuses_key_that_does_not_match_certificate`, `::test_missing_key_file_is_a_clear_422_and_signs_nothing` |
| AC-36 | There is no API to issue certificates and no certificate-based login. Issuing is by script plus `pki_admin register` (decision Q6). | `backend/app/api/certificates.py` (module docstring: no `POST /certificates`); `backend/app/api/auth.py` has only `login`, `logout`, `me` | no test asserts the absence of an issue route; a new route would first have to be added to the sweep lists (AC-11) |

**Trade-offs to state.** The backend holds the intermediate CA key (read-only mount) so it can
regenerate the CRL on revocation; a backend compromise could therefore issue certificates under that
intermediate. The root stays offline so the intermediate can be replaced (`documentation/pki.md`
section 7). Officer keys are server-held, not hardware-backed (`documentation/signing.md`, Limits).
There is no second-officer (dual) signature, and `AGENTS.md` section 7 lists a live revocation check
as missing. If nobody revokes anything or runs `python -m app.pki_admin refresh-crl` within 30 days,
`is_valid` refuses every officer certificate (AC-34), so nobody can sign.

## 10. Audit of access-control events

What is recorded (`audit.record`, `backend/app/services/audit.py`; hash-chained and append-only,
`documentation/audit_chain.md`):

| Event | Action name | Where |
|---|---|---|
| Login succeeded / failed (with the real reason) / account locked / logout | `login_success`, `login_failure`, `account_locked`, `logout` | `backend/app/api/auth.py` |
| User created / role changed / activated / deactivated | `user_create`, `role_change`, `user_activate`, `user_deactivate` | `backend/app/api/users.py` |
| Certificate revoked / registered | `certificate_revoke`, `certificate_register` | `backend/app/api/certificates.py`, `backend/app/pki_admin.py` |
| Distribution signed (success and refusal) / corrected (success and refusal) / signature verified | `distribution_sign`, `acknowledgment_correct`, `acknowledgment_verify` | `backend/app/api/distributions.py` (first two), `backend/app/api/acknowledgments.py` (verify) |
| One beneficiary read; beneficiary registered, assigned, edited, deactivated | `beneficiary_view`, `beneficiary_register`, `beneficiary_assign`, `beneficiary_update`, `beneficiary_deactivate` | `backend/app/api/beneficiaries.py` |

| ID | Rule | Enforced by | Tested by |
|---|---|---|---|
| AC-37 | Every state-changing route has a code path to `audit.record`. A static check, not proof that every branch writes exactly one row. | `backend/app/tests/test_audit_coverage.py` (only exemption: `signing-payload`) | `backend/app/tests/test_audit_coverage.py::test_every_changing_route_is_audited`; "exactly one entry" is proved per route in the feature tests |

**Not recorded.** A 401 or 403 on a protected route produces no audit entry, although the `outcome`
value `denied` exists in `backend/app/services/audit.py` and in the table's check constraint
(`documentation/testing_report.md`, limitation 1; `AGENTS.md` section 6 rule 3). Rate-limited
requests, and list reads of beneficiaries, are not audited either.

## 11. How permission changes are made (the three-file rule)

"Who may do what" changes in code, never at run time. The only run-time change is an admin giving a
user a different role (section 6, AC-20).

**The three-file rule** (`AGENTS.md` section 4: "Change all three together";
`documentation/how_to_guard_endpoints.md` section 1; header of `backend/app/core/permissions.py`).
A change to who holds a capability, or to a qualifier, is made in **one pull request** that edits:

| # | File | What to edit |
|---|---|---|
| 1 | `backend/app/core/permissions.py` | `PERMISSIONS`; also `OWN_ONLY` or `BENEFICIARY_PII` if a qualifier changes |
| 2 | `backend/app/tests/test_permissions.py` | `EXPECTED`, the independent copy of the matrix |
| 3 | `frontend/src/auth/permissions.js` | `PERMISSIONS` and `BENEFICIARY_PII` (display only) |

Because `frontend/src/auth/permissions.test.js` keeps its own literal `BACKEND_MATRIX`, that literal
is a fourth place to update in the same pull request.

**What fails if a file is missed**

| Missed | What notices | Where |
|---|---|---|
| 2 after 1 | `test_table_has_exactly_the_matrix_rows_and_roles`, `test_matrix_row` | `backend/app/tests/test_permissions.py` |
| 1 after 2 | the same tests, and the sweep | `backend/app/tests/test_permissions.py`, `test_permission_sweep.py` |
| 3 after 1 | **nothing automatic**: the vitest test compares file 3 with its own literal, not with the backend file | `frontend/src/auth/permissions.test.js` |
| file 3 and the literal in its test differ | the vitest comparison | `frontend/src/auth/permissions.test.js` |

**When a route is added, removed or re-guarded**, also edit, in the same pull request:

1. `ROUTE_CAPABILITY` or `ANY_AUTHENTICATED` in `backend/app/tests/test_permission_sweep.py`; a route
   in no list fails the sweep (AC-11). A public route additionally needs an entry in `PUBLIC_ROUTES`
   in `backend/app/tests/test_security.py`, with the reason in a comment and a reviewer's eye
   (`documentation/how_to_guard_endpoints.md` section 3).
2. Regenerate `documentation/evidence/permission_sweep.md` and keep it
   (`documentation/how_to_guard_endpoints.md` section 7).
3. Put the capability on the router or the route with `require_capability`; never a role name
   (AC-05). A new state-changing route must call `audit.record` (AC-37).
4. Update `documentation/api_contracts.md` and, if the matrix changed, section 4 of this policy.
5. Run the full suite: `./scripts/dev.sh test`.

**Review.** The repository's branch model is `feature/<ticket>` to `develop` by pull request, and
`develop` to `main` by pull request with 1 approval (`README.md`). The pull request template has a
reviewer field and a security checklist (`.github/pull_request_template.md`). Whether GitHub
branch protection actually enforces the approval is not verified.

**Known inconsistency.** The security checklist in `.github/pull_request_template.md` says every
endpoint has role checks "(`require_roles`)". That contradicts AC-05, which forbids `require_roles` in
endpoints. The template should say `require_capability`.

## 12. Review cadence

The repository does not define a periodic review interval, and the plan that may define one was not
available when this policy was written. **Review interval: to be set by the team** (not verified).

Triggers that the repository does define:

| Trigger | Action | Source |
|---|---|---|
| Any change to a route or a capability | Re-run the permission sweep and the full test suite, and keep the regenerated sweep report (section 11) | `documentation/how_to_guard_endpoints.md` section 7 |
| Every revocation, and at least every 30 days | The intermediate CRL is regenerated on revocation; otherwise `python -m app.pki_admin refresh-crl` must run before it expires or all officer certificates stop being valid | `documentation/pki.md` sections 4 and 7; `backend/app/core/config.py` (`pki_crl_days = 30`) |
| Before the root CRL's 365 days end | `./scripts/generate_certificates.sh root-crl` | `documentation/pki.md` section 3 |
| Officer certificates (365 days by default) near expiry | Issue and register a new certificate; protect its key again | `scripts/generate_certificates.sh`; `documentation/signing.md` |

**Checklist for each review** (items the repository can answer; none has a number the team has not
already set):

1. Compare section 4 with `PERMISSIONS` and run the sweep (section 14); the matrix, the test literal
   and the frontend table must still agree.
2. List users (`GET /api/users`); deactivate accounts that are no longer needed; check that every
   active officer has a valid certificate and that revoked certificates belong to deactivated or
   re-keyed officers.
3. Read recent audit entries for `login_failure`, `account_locked`, `role_change`,
   `certificate_revoke` and `distribution_sign` failures, and run `POST /api/audit-logs/verify`.
4. Re-read section 13 and decide whether any open item has been closed.

## 13. What is not implemented

| Gap | Evidence | Effect |
|---|---|---|
| Admin TOTP (second factor) | `AGENTS.md` section 7 ("Not started"; `pyotp` installed); `documentation/HANDOFF.md` ("Not built"); no route in `backend/app/api/auth.py` | Login is password only, for every role including admin |
| Certificate login and nginx mTLS | `documentation/pki.md` ("not switched on"; ticket I-03); `nginx/snippets/proxy_common.conf` blanks the client-certificate headers | Certificates are used for signing only, not for authentication |
| Password change, reset, expiry, history, breach check | no route or column in `backend/app/` (section 7) | A forgotten or exposed password has no self-service remedy; no admin reset route either |
| Admin unlock of a locked account | no route in `backend/app/api/users.py` | A lock ends only after 15 minutes |
| Audit of denied requests (401, 403) | `documentation/testing_report.md` limitation 1; `AGENTS.md` section 6 rule 3 | Probing by an authenticated user leaves no trace |
| Shared rate-limit storage | `backend/app/core/rate_limit.py` docstring | Limit is per process (section 8) |
| Per-IP limit on the signing password check | `login_limiter` is used only in `backend/app/api/auth.py` | Guessing at the signing endpoint is limited by lockout only |
| Role-based redaction of non-beneficiary personal data | `backend/app/schemas/donor.py`, `backend/app/schemas/supplier.py` | Donor and supplier contact data is shown in full to every reader |
| Revoking certificates or reassigning beneficiaries when a user is deactivated or re-roled | `backend/app/api/users.py`, `backend/app/services/users.py` | Manual admin steps (section 6) |
| Append-only enforcement in the database without `APP_DATABASE_URL` | `docker-compose.yml`; `backend/alembic/versions/0006_append_only_app_role.py` | Append-only rests on application code alone until the restricted role is configured |
| Issuing certificates through the API; OCSP; hardware-backed keys; dual (second-officer) signing | `documentation/pki.md` sections 7 and 8; `documentation/signing.md`; `AGENTS.md` section 7 | See section 9 |
| Multiple roles per user; custom roles | `backend/app/models/user.py` | Not possible |
| A restore over the live database | `documentation/HANDOFF.md` | Restore is a scratch-database check only |

Also noted: CORS lists `DELETE` among the allowed methods (`backend/app/main.py`) although no route
accepts it; the origin allowed is only `settings.frontend_origin`
(`backend/app/tests/test_cors.py`).

## 14. How to re-verify this policy

Everything in this document is read from code. These commands re-run the checks behind it. Run them
from the repository root with the stack configured (`.env` present).

```bash
# 1. Whole suite: backend (pytest on in-memory SQLite) then frontend (vitest)
./scripts/dev.sh test

# 2. Only the tests this policy leans on most
docker compose run --rm backend pytest \
  app/tests/test_permissions.py app/tests/test_permission_sweep.py app/tests/test_security.py \
  app/tests/test_sec_02_03_11.py app/tests/test_auth.py app/tests/test_login_protection.py \
  app/tests/test_beneficiaries.py app/tests/test_beneficiary_update.py \
  app/tests/test_certificates.py app/tests/test_sec07_api.py app/tests/test_audit_coverage.py -q

# 3. Regenerate the route x role sweep (scripts/ is not mounted in the backend container).
#    This OVERWRITES documentation/evidence/permission_sweep.md with a new timestamp.
#    Windows Git Bash: prefix with MSYS_NO_PATHCONV=1
docker compose run --rm \
  -v "$PWD/scripts:/sweep:ro" -v "$PWD/documentation:/documentation" \
  backend python /sweep/permission_sweep.py --output /documentation/evidence/permission_sweep.md
```

Expected: the pytest summary ends with the 68-check matrix table and `68 role/capability checks, 0
mismatches` (printed by `backend/app/tests/matrix_report.py`); the sweep prints `PASS: N routes, M
route x caller checks, 0 mismatches.` The *recorded* numbers at `2fed6a3` are N = 78, M = 390
(`documentation/evidence/permission_sweep.md`). Any other number means a route was added or removed
since, and section 4 must be re-read.

## 15. Rules that could not be confirmed

Each item below is stated in the body as "not verified" or is a statement this policy depends on.

1. **Policy owner** is not named in the repository (header).
2. **Review interval** is not defined in the repository; the plan "AidFlow: What Is Left" and the
   status report "What Is Done and What Is Left" were not in the material used to write this policy,
   and no copy is in the repository. Nothing here is checked against them (section 12).
3. **The agreed matrix.** `backend/app/tests/test_permissions.py` calls `EXPECTED` a transcription of
   "the project's access control matrix", but the original matrix document is not in the repository,
   so equality with it is not verified. Section 4 is verified only against the code.
4. **Run-time equality of the frontend table** with the backend table: nothing compares them
   automatically (section 11). They were equal at `2fed6a3` by a text comparison made while writing.
5. **Recorded test and sweep results** (68 checks, 78 routes, 390 checks) were not re-run here. The
   sweep was generated 2026-12-13 17:51 UTC; the number of route decorators in `backend/app/api/`
   at `2fed6a3` (72) plus the 6 framework routes (docs, openapi, oauth2 redirect, GET and HEAD) equals
   the 78 rows, but a full path-by-path comparison was not made.
6. **`ACCESS_TOKEN_EXPIRE_MINUTES` in the running `.env`**; only the default (30) is known.
7. **`JWT_SECRET` strength**: `backend/app/core/config.py` requires it to be set but not to be long
   or random.
8. **Equal response time for unknown and known users** (AC-28): the test checks that bcrypt runs,
   not the timing.
9. **Client IP behind the real nginx** for the rate limiter: read from configuration only.
10. **`backend/app/create_admin.py`** has no test (AC-29, section 6). The bodies of
    **`test_corrections.py`** and **`test_pki.py`** were not read (only their test names), and the
    shell tests `scripts/test_generate_certificates.sh` and `scripts/test_check_no_private_keys.sh`
    were not read or run (AC-34, AC-35, section 9).
11. **Host-level controls**: who holds the root CA passphrase, `.env`, `secrets/` and Docker access;
    installation of the pre-commit key-scan hook on each machine; GitHub branch protection and the
    approval requirement for `develop`. All are convention only.
12. **Whether the lab database runs as the restricted role `aidflow_app`**: depends on
    `APP_DATABASE_URL` in `.env`. The *recorded* evidence is `documentation/evidence/P1-07/update_denied.txt`.
13. **Whether the team accepts** that a known username can be locked for 15 minutes (section 8).
14. **Role job descriptions**: none exist in the repository; roles are described by the matrix only.
15. **Password strength against cracking**: the lab that would show it is *recorded* as not yet run
    (`documentation/evidence/password_cracking.md`).
