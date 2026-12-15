# SEC-05, SEC-07 and the cryptography document: what changed (2026-12-10)

Owner: Saleha. Tickets: S-04 (crypto pytest suite, the SEC-05 and SEC-07 part; SEC-04 was already
done in S-01) and D-03 (cryptographic implementation and key-management document). Built on
`develop` at `710552a` (W-02 audit chain, S-02 distributions and W-04 backups merged).

Not in this change: the acknowledgment endpoints, officer key storage and officer certificates for
signing (S-03, I-02). They wait on D2, D3 and Q6. Nothing of Rabia's stream was touched.

## What it does

**SEC-05, tampered ciphertext rejected.** A new test file proves that any change to a stored
beneficiary field is refused. At the crypto level every single bit of a real token is flipped in
turn (424 variants, all rejected), plus the stream-cipher "edit to a chosen value" attack, a
stripped tag and a token made with another key. At the API level a beneficiary is registered,
one column is changed with raw SQL, and the field officer, the admin and the list all get
`500 DECRYPTION_FAILED` with no PII or token in the body; putting the original token back makes
the record readable again.

One small behaviour change in Saleha's own module: `GET /api/beneficiaries/{id}` now writes an
audit entry `beneficiary_view` with `outcome=failure` and `details={"error":"DECRYPTION_FAILED"}`
when the stored data fails its integrity check, so tampering leaves a trace in the audit chain as
well as in the log. Successful reads are unchanged.

**SEC-07, modified signed distribution fails verification.** `backend/app/services/signing.py`
now exists with the frozen signatures from AGENTS.md section 10 (`sign`, `verify`) plus
`canonical_json`. It is crypto only: RSA-PSS, SHA-256, salt 32, RSA keys of 2048 bits or more,
`verify` never raises. No database, no key storage, no endpoint. The SEC-07 tests sign a
synthetic acknowledgment with officer keys from a throw-away test CA and show that every kind of
change fails: the payload (9 kinds plus every single byte), the signature, another officer's
signature, a correction version, PKCS #1 v1.5 instead of PSS, and, on real `acknowledgments` and
`certificates` rows, a changed distribution line, an edited payload even with a recomputed
SHA-256, and a swapped signature plus certificate. `openssl dgst` agrees with the code.

**D-03 document.** `documentation/cryptography.md`: every cryptographic mechanism in AidFlow in
one table, field encryption and signatures in detail, a key inventory (generation, storage,
rotation, loss, leak) for every key, the SEC-04/05/07 mapping, limitations and open questions.

## Files

New:
- `backend/app/services/signing.py`
- `backend/app/tests/test_sec05_tampered_ciphertext.py` (24 tests)
- `backend/app/tests/test_sec07_signatures.py` (38 tests)
- `documentation/cryptography.md`
- `documentation/CHANGES_2026-12-10_crypto.md` (this file)
- `documentation/evidence/SEC-05/` `sec05_replay.py`, `app_replay.txt`, `pytest_sec05.txt`
- `documentation/evidence/SEC-07/` `sec07_replay.py`, `app_replay.txt`, `pytest_sec07.txt`

Modified:
- `backend/app/api/beneficiaries.py` (audit entry on `DECRYPTION_FAILED`, 9 lines)
- `documentation/testing_report.md` (SEC-05 and SEC-07 sections and summary rows)
- `AGENTS.md` (status, repository map, signing interface, SEC descriptions)

No migration, no new route, no permission change, no frontend change, no new dependency.

## Test results (2026-12-10, in-process, Python 3.13, SQLite)

- Backend: **1325 passed, 4 skipped** (was 1263 passed, 4 skipped on `710552a`: +62 new tests).
  The 4 skips are the PostgreSQL-only tests, as before.
- Frontend: **217 passed** (14 files), unchanged.
- `scripts/check_no_private_keys.sh`: OK. Every test key is generated at run time.

Not run on the Docker stack (Docker was not available here). SEC-05 has Docker-stack commands in
`testing_report.md`; SEC-07's live demo runs with Python and openssl and does not need the stack.

## Decisions for the team (also in cryptography.md section 8)

1. **O1**: the acknowledgment payload fields proposed in cryptography.md section 3.3.
2. **O2 (D3)**: S-03 unlocks the encrypted officer key before calling `sign()` (keeps the frozen
   interface), or `sign()` gets a `password=` keyword (shared-interface change).
3. **O3**: is a signature made before its certificate was revoked still valid? Proposed yes, flagged.
4. **O4**: lists that hit a tampered row are logged but not audited (D10). Confirm.

Known limitation written down, not fixed: the AAD binds a token to its column, not its row, so two
rows can swap the same column without the encryption noticing (cryptography.md section 7).
