# Change summary: beneficiaries and AES-256-GCM field encryption (Saleha's stream)

Date: 2026-12-08. Tickets: F-07, S-01 (SEC-04). Built on top of feature/W-01-ca-pki (Warisha's
CA/PKI work). Not run on the Docker stack yet.

## What changed

Backend
- `app/services/crypto.py` (new): `encrypt_field(plaintext, *, context="")` and
  `decrypt_field(token, *, context="")` with the frozen signatures from AGENTS.md section 10.
  AES-256-GCM, random 12-byte nonce, `v1:` + base64(nonce + ciphertext + tag), `context` as
  AAD. `decrypt_field` raises `ValueError` on tampered, truncated, malformed, wrong-key or
  wrong-context input. Also `encrypt_optional` / `decrypt_optional` for nullable columns.
- `app/core/config.py`: `decode_field_key()`; `FIELD_ENCRYPTION_KEY` must be strict base64 of
  exactly 32 bytes or the app refuses to start.
- `app/schemas/beneficiary.py`, `app/services/beneficiaries.py`, `app/api/beneficiaries.py`
  (new), mounted in `app/api/__init__.py`: `POST /beneficiaries`, `GET /beneficiaries`,
  `GET /beneficiaries/{id}`, `POST /beneficiaries/{id}/assign` per api_contracts.md.
- `requirements.txt`: unchanged here; `cryptography>=42` already comes from W-01. Rebuild the backend image.
- No migration, no model change, no change to the capability table.

Tests
- `app/tests/test_crypto.py` (30 tests), `app/tests/test_beneficiaries.py` (59 tests, includes SEC-04).
- `app/tests/conftest.py`: test `FIELD_ENCRYPTION_KEY` is now a valid base64 32-byte value.
- `app/tests/test_permission_sweep.py`: 4 new routes in `ROUTE_CAPABILITY`.
- Backend: 1061 passed, 2 skipped (W-01 tree: 963). Permission sweep: PASS, 52 routes, 0 mismatches.

Frontend
- `src/pages/Beneficiaries.jsx` (+ test, 12 tests): list with region/status filters and paging,
  register form (admin may pick an officer id; field officers are assigned to themselves by the
  server), assign form (admin only). Shows what the server returns: full, masked or "hidden".
- `src/App.jsx` route under `view_beneficiary`; `src/auth/navigation.js` menu entry.
- `src/auth/permissions.js`: `BENEFICIARY_PII` mirror and `beneficiaryPiiLevel()` (display only;
  `PERMISSIONS` unchanged).
- Frontend: 205 passed. `vite build` succeeds.

Docs and evidence
- README: FIELD_ENCRYPTION_KEY format confirmed (`openssl rand -base64 32`, 32 bytes).
- testing_report.md: SEC-04 section; evidence in `documentation/evidence/SEC-04/pytest_sec04.txt`.
- evidence/permission_sweep.md regenerated; api_contracts.md "as built" notes; AGENTS.md status.
- `scripts/permission_sweep.py` and the SEC-06 replay note use a valid key format.
- `.env.example`: comment on the FIELD_ENCRYPTION_KEY format (value stays CHANGE_ME; test_f02 25/25).
- `documentation/risk/risk_register.csv`: CRLF converted to LF (the only CRLF file; matches .gitattributes).

## Open questions

1. Q6: capability for `PATCH /beneficiaries/{id}` and `POST /beneficiaries/{id}/deactivate`.
   Not built.
2. Q3: admin sees masked PII (last 4 characters) as BENEFICIARY_PII says. Keep?
3. Q12: no duplicate detection (random nonce means no UNIQUE on national_id). An HMAC lookup
   column would need migration 0004.
4. Any existing `.env` whose FIELD_ENCRYPTION_KEY is not base64 of 32 bytes will now stop the
   backend at startup. Regenerate it with `openssl rand -base64 32`.
5. Error codes chosen: 404 `BENEFICIARY_NOT_FOUND`, 500 `DECRYPTION_FAILED` for a tampered
   row, 422 `VALIDATION_ERROR` for a bad officer id. Confirm.
6. Auditor gets `null` PII fields (keys kept) rather than keys removed.
7. Admin picks officers by numeric id in the UI: there is no "list field officers" endpoint
   for the page to call except `/users` (manage_users), which has no role filter.
8. Distributions and RSA signing (S-02/S-03) are next: pki.is_valid now exists (W-01).
9. Key rotation is not implemented (the `v1:` prefix allows a later format).
10. SEC-04 has not been run on the Docker stack.
