# Signing distribution acknowledgments (S-03)

Status 2026-12-12: signing, verification and the officer key unlock are built and tested in-process
(`backend/app/tests/test_sec07_api.py`, 36 tests). Corrections (P2-06) are `POST /distributions/{id}/corrections`: a new signed version supersedes the previous one, only the stock difference moves, and a record that no longer matches its signature is refused (`tests/test_corrections.py`).

## What happens when an officer signs

`POST /api/distributions/{id}/sign` with `{"password": "<login password>"}`:

1. The distribution must be the caller's own (else 404) and `completed` (else 409). Signing moves **no stock**.
2. The password is checked exactly like a login (same bcrypt check, same 5-failure lockout). Wrong password:
   403 `INVALID_CREDENTIALS`, audited as `distribution_sign` / `failure`.
3. The officer's newest certificate that passes `pki.is_valid` is chosen (active, inside its dates, not in the
   CRL). None: 422 `CERTIFICATE_INVALID`.
4. The officer's key file is decrypted with the password, in memory, and must match that certificate's public
   key (else 422 `SIGNING_KEY_UNAVAILABLE`).
5. The payload is rebuilt from the database, signed with `signing.sign` (RSA-PSS, SHA-256), and the
   acknowledgment row and the status change are committed together. The key is dropped.

## Payload

Canonical JSON: `beneficiary_id`, `distribution_id`, `items` (sorted by `item_id`, each `item_id` and
`quantity`), `officer_id`, `signed_at` (UTC, whole seconds), `version`. No names or other PII.

## Verification (`POST /acknowledgments/{id}/verify`)

Returns `signature_valid`, `payload_hash_match`, `certificate_status`, `previous_version_linked`, always with
HTTP 200, and writes `acknowledgment_verify` (`failure` when any check is bad).

* For the **latest** version the payload is recomputed from today's database rows: a quantity changed behind
  the API makes `payload_hash_match` and `signature_valid` false (SEC-07).
* A **superseded** version cannot be recomputed (a correction changed the rows), so it is checked against its own
  stored payload.
* `certificate_status`: `valid`, `revoked` (status or CRL), `expired`, `untrusted` (not issued by the project's
  issuing CA), `invalid`. A revoked certificate leaves `signature_valid` true: the mathematics is fine, the key is
  no longer trusted. If the issuing CA certificate is not mounted (unit tests), the chain check is skipped, as
  `pki.is_valid` does for a missing CRL.

## Setting up an officer (once per officer)

```bash
./scripts/generate_certificates.sh officer field1                 # key + certificate (needs the root CA passphrase)
docker compose run --rm -T backend python -m app.pki_admin register --username field1 \
    < secrets/pki/officers/field1/field1.crt                      # record the public certificate
read -rs OFFICER_PASSWORD; export OFFICER_PASSWORD                # field1's LOGIN password
docker compose run --rm -T -e OFFICER_PASSWORD backend python -m app.officer_keys protect --username field1 \
    < secrets/pki/officers/field1/field1.key > secrets/pki/officers/field1/field1.enc.key
unset OFFICER_PASSWORD
docker compose up -d backend                                      # picks up the read-only mount
```

The plaintext `field1.key` stays on the host in `secrets/` (git-ignored). Delete it once the `.enc.key` exists
if you do not need the `.p12` flow. Git Bash: prefix `MSYS_NO_PATHCONV=1` if a path is rewritten.

## Limits (state them in the report)

* The server holds the officers' encrypted keys; a compromise of the server plus a guessed password exposes them.
  The alternative (key on the officer's device) needs browser-side signing and was judged too large for the lab.
* If an officer changes their password, run `officer_keys protect` again from the plaintext key.
* The login lockout also locks an officer who mistypes the password five times at the signing screen.
* The password travels in the request body over TLS; it is never logged or audited.
