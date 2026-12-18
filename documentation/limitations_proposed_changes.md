# Proposed changes to `documentation/limitations.md`

Written 2026-12-15 against `main` at merge `2fed6a3`, from the code read for `documentation/cryptography.md`.
`documentation/limitations.md` itself is **not changed**: it was added to the project folder as uploaded
(identical to the copy already in the zip). These rows are for the team to paste in if they agree.
Status "Confirmed (code read)" means read in the file named, not run.

## Rows to change

| ID | Change |
|---|---|
| L-18 | Evidence column: replace "Rotation procedure is planned, not written" with "Procedures are written in `documentation/cryptography.md` section 5.2; the field-key re-encryption command and re-encryption of old backups are not built." |
| L-09 | Add to the Limitation text: "An officer's signing key is encrypted under the login password (`documentation/cryptography.md` section 5.4); if a password were ever changed by hand, the key file would not follow." |
| L-26 | Add: "The login password protects both the bcrypt hash in the database and the key file, so one guess tests both offline (`documentation/cryptography.md` section 5.3)." |

## Rows to add (section 4, "Integrity, audit and signatures")

| ID | Limitation | Reason (one line) | Risk | Evidence | Status |
|---|---|---|---|---|---|
| L-53 | Verification judges the certificate at the time of verifying, not at signing. An officer certificate that is revoked later, or that simply expires (365 days by default), makes that officer's older acknowledgments report `revoked` or `expired`; `signature_valid` stays true. | `certificate_status` uses the current time and status; `revoked_at` is not compared with `signed_at`. | R07, R10 | `backend/app/services/acknowledgments.py` (`certificate_status`); `backend/app/tests/test_sec07_api.py` (`test_revoked_certificate_fails_verification_even_though_the_maths_is_right`); `scripts/generate_certificates.sh` (`OFFICER_DAYS=365`) | Confirmed (code read) |
| L-54 | `verify` does not check that the certificate belongs to the officer in `signed_by`. With database write access and another registered officer's key, signature and `certificate_id` can both be replaced and `verify` reports a valid signature and a `valid` certificate. | The check exists only in the test helper `check()` (`signer_owns_cert`). | R10 | `backend/app/services/acknowledgments.py` (`verify`); `backend/app/api/acknowledgments.py`; `backend/app/tests/test_sec07_signatures.py` (`check`, `test_sec07_swapping_signature_and_certificate_is_caught_by_ownership`) | Confirmed (code read) |
| L-55 | If an officer's login password were changed (no route exists, so only by editing the database), the encrypted key file is not re-encrypted: signing answers 422 `SIGNING_KEY_UNAVAILABLE`. `officer_keys protect` accepts only an unencrypted key, so once the plaintext key is deleted the only way back is a new key and certificate. | No password-change path and no re-wrap command. | R06, R08 | `backend/app/services/officer_keys.py`; `backend/app/officer_keys.py`; `backend/app/services/users.py`; `backend/app/api/users.py`; `backend/app/tests/test_sec07_api.py` (`test_key_protected_under_an_old_password_is_unavailable`) | Confirmed (code read; test not re-run on the Docker stack) |
| L-56 | `docker-compose.yml` mounts the whole `secrets/pki/officers` folder into the backend (read-only). A plaintext `<user>.key` or `.p12` left in it is visible inside the container, although the code opens only `<user>.enc.key`. Deleting the plaintext key removes that exposure but also the way to re-protect after a password change (L-55). | Folder-level mount; no decision recorded. | R06 | `docker-compose.yml`; `backend/app/services/officer_keys.py` (docstring); `documentation/signing.md` | Confirmed (code read). Whether the plaintext files are still there on the lab host: NOT CONFIRMED. |
| L-57 | The CA has no renewal command. Replacing the intermediate or root CA is a full rebuild of `secrets/pki` and re-issue of every officer certificate. `pki.is_valid` does not check the chain to the CA, so an old certificate row left `active` still passes it after a rebuild unless it is revoked. | `generate_certificates.sh init` refuses when a CA exists; `is_valid` checks status, dates and CRL only. | R07 | `scripts/generate_certificates.sh` (`cmd_init`); `backend/app/services/pki.py` (`is_valid`) | Confirmed (code read) |
| L-58 | The acknowledgment payload has no document-type field, so nothing in the signed bytes says what was signed. Today only acknowledgments are signed with an officer key. | The draft's `type` field was not built. | none | `backend/app/services/acknowledgments.py` (`build_payload`); only `signing.sign` callers are in that file | Confirmed (code read) |

## Rows to add (section 7, "Documents that disagree with the code")

| ID | Document says | Code or evidence says | Status |
|---|---|---|---|
| L-59 | `documentation/signing.md` ("Limits"), `documentation/api_contracts.md` D7 and the docstring of `backend/app/officer_keys.py`: "if an officer changes their password, run `protect` again". | There is no way to change a password (L-09), and `protect` cannot re-wrap an already encrypted key. | Confirmed (code read) |
| L-60 | `documentation/signing.md` ("Setting up an officer"): `generate_certificates.sh officer` "needs the root CA passphrase". | `cmd_officer` signs with the intermediate CA (`ca_sign "$INT" ...`), which has no passphrase. | Confirmed (script read, not run; step E in `run_on_your_stack.md` checks it) |
| L-61 | Docstring of `backend/app/services/officer_keys.py`: the plaintext key "never has to reach the backend". | The whole officers folder is mounted into the backend, so a plaintext key left in it does (L-56). | Confirmed (code read) |
| L-62 | `documentation/signing.md` and the error text of `SIGNING_KEY_UNAVAILABLE`: "ask an administrator to protect it again". | `protect` needs the officer's current password and the plaintext key; an admin has neither by default. | Confirmed (code read) |
