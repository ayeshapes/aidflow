# Cryptographic implementation and key management

| | |
|---|---|
| Ticket | D-03 (Implementation Plan, Week 2; section 9 "Cryptographic implementation and key management") |
| Owner | Saleha (Beneficiaries, encryption, distribution, signing) |
| Status | **Final, 2026-12-15.** Checked against `main` at merge `2fed6a3`. Nothing is marked *proposed* any more: each earlier proposal is settled in [section 8](#8-decisions-that-were-open). Where the code or evidence could not confirm a statement, it says "not verified". |
| Related | [signing.md](signing.md) (signing steps and officer set-up), [pki.md](pki.md) (CA, certificates, CRL), [backup_restore.md](backup_restore.md) (backup encryption), [audit_chain.md](audit_chain.md) (hash chain), [testing_report.md](testing_report.md) (SEC-04, SEC-05, SEC-07, SEC-12), [limitations.md](limitations.md) (L-09, L-16 to L-18, L-26, L-29, L-30), [api_contracts.md](api_contracts.md) (D3, D4, D7, Q2) |

AidFlow is a lab project that runs on a developer laptop with synthetic data only. Everything below
is sized for that: it shows correct use of standard algorithms, not a production key-management
service. The limitations are listed in [section 7](#7-limitations). Paths are relative to the
repository root; test files are under `backend/app/tests/`. All data is synthetic.

## 1. Summary: every cryptographic mechanism in AidFlow

| Purpose (CIA) | Mechanism | Code | Key / secret | Status | Test |
|---|---|---|---|---|---|
| Confidentiality of beneficiary PII at rest | AES-256-GCM, random 96-bit nonce, column name as AAD | `backend/app/services/crypto.py`, `services/beneficiaries.py` | `FIELD_ENCRYPTION_KEY` | Built (F-07, S-01) | SEC-04, SEC-05 |
| Integrity and non-repudiation of distribution acknowledgments | RSA-PSS with SHA-256 over canonical JSON | `backend/app/services/signing.py`, `services/acknowledgments.py` | Officer RSA key (3072 bits from the CA script), certificate from the project CA | Built (S-03, P2-06) | SEC-07 |
| Confidentiality of officer signing keys at rest | PKCS #8 encryption under the officer's login password (the `cryptography` library's "best available" scheme; exact algorithm not verified, see section 5.3) | `backend/app/services/officer_keys.py`, `backend/app/officer_keys.py` | The officer's login password | Built (S-03) | `test_sec07_api.py` |
| Confidentiality and integrity of backups | AES-256-GCM over the `pg_dump` stream, SHA-256 of the file | `backend/app/services/backups.py` | `BACKUP_KEY` | Built (W-04, Warisha) | SEC-12 (section 6) |
| Password storage | bcrypt, cost 12, random salt | `backend/app/core/security.py` (`BCRYPT_COST`) | none (per-hash salt) | Built (A-01) | SEC-03 |
| Session tokens | JWT, HMAC-SHA256 (HS256), 30-minute expiry, denylist on logout | `backend/app/core/security.py` | `JWT_SECRET` | Built (A-01) | SEC-01, SEC-02 |
| Integrity of supplier receipts | SHA-256 stored at upload | `backend/app/services/integrity.py` | none | Built (F-08, R-03) | SEC-06 |
| Integrity of the audit log | SHA-256 hash chain | `backend/app/services/audit.py` | none | Built (W-02) | SEC-08 |
| Confidentiality and integrity in transit | TLS 1.2/1.3; the TLS 1.2 cipher list is ECDHE with AES-GCM or ChaCha20 only (`ssl_ciphers`) | `nginx/aidflow.conf` | Server key (EC P-256) and CA-issued certificate | Built (A-05, W-01) | SEC-10 |
| Identity of officers and the server | X.509 PKI: root (RSA 4096), intermediate (RSA 3072), CRL | `scripts/generate_certificates.sh`, `backend/app/services/pki.py` | CA keys | Built (W-01, W-03). Certificate login and nginx mTLS are not built (limitations.md L-01) | none defined (SEC-09 is not described anywhere in the repository, limitations.md L-44) |

The rest of this document covers the two mechanisms this stream owns (field encryption and
signatures) in detail, then the key management for every key in the table, including how each key
is rotated (section 5.2) and what happens to an officer's signing key when the login password changes
(section 5.4).

## 2. Field encryption (AES-256-GCM)

### 2.1 What is encrypted

| Column | Encrypted? | Why |
|---|---|---|
| `beneficiaries.full_name_enc`, `national_id_enc`, `phone_enc`, `address_enc` | Yes | Personal data that identifies a vulnerable person |
| `beneficiaries.region`, `household_size`, `status`, officer ids | No | Needed for filtering and reports; not identifying on their own in this lab dataset |

The plaintext columns do not exist at all: a raw `SELECT` returns only `v1:` tokens (SEC-04).

### 2.2 Algorithm and format

`encrypt_field(plaintext, *, context="") -> str` and `decrypt_field(token, *, context="") -> str`
(frozen signatures, AGENTS.md section 10).

```
token = "v1:" + base64( nonce (12 bytes) || ciphertext (same length as the UTF-8 text) || tag (16 bytes) )
AAD   = context, by convention "table.column", e.g. "beneficiaries.full_name"
```

| Choice | Reason |
|---|---|
| AES-256-GCM (`cryptography`'s `AESGCM`, OpenSSL underneath) | Authenticated encryption: one primitive gives confidentiality **and** tamper detection, so there is no separate MAC to forget. NIST SP 800-38D. 256-bit key as the project proposal states. |
| 12-byte nonce from `os.urandom`, new for every call | The size GCM is designed for. Encrypting the same name twice gives two different tokens, so equal values cannot be spotted in the table. |
| Context bound as AAD | A token copied from one column into another (for example the phone token into the name column) fails authentication. |
| `v1:` prefix | Leaves room for a later format or key version. Today `decrypt_field` accepts **only** `v1:` (`backend/app/services/crypto.py`, `VERSION_PREFIX`), so a `v2:` needs a code change (section 5.2.1). |
| Text token, not bytes | Stored in a `TEXT` column, portable between PostgreSQL and the SQLite used by the tests. The Implementation Plan (section 3.2) wrote `-> bytes`; the merged code and AGENTS.md section 10 use `str`. |

### 2.3 Who decrypts

Decryption happens only in `services/beneficiaries.to_out`, and only for roles whose PII view is
not "none" (D7):

| Role | Sees | Decrypts? |
|---|---|---|
| Field officer | Full values, own assigned beneficiaries only (others are 404, D8) | Yes |
| Admin | Masked values (last 4 characters) | Yes, then masks |
| Auditor | No PII (`null`) | **Never**: the code path skips decryption entirely |
| Warehouse | No access | Never |

No PII value or token is ever written to a log line or to `audit_logs.details` (tested in SEC-04).

### 2.4 What happens when ciphertext is tampered with (SEC-05)

`decrypt_field` raises `ValueError` for every token that is not valid for this key and context:
wrong prefix, bad base64, too short, any changed bit in nonce, ciphertext or tag, wrong key, wrong
column. The message never contains the token or the plaintext.

The API turns that into one fixed answer for the whole record, instead of showing garbled data
or the fields that still decrypt:

```
HTTP 500  {"error": {"code": "DECRYPTION_FAILED", "message": "Stored beneficiary data failed its integrity check"}}
```

It also leaves two traces: an `ERROR` log line with the row id and column name only
(`beneficiary 12: phone_enc failed decryption (integrity check)`), and, for `GET /beneficiaries/{id}`,
an audit-chain entry `beneficiary_view` with `outcome = failure` and `details = {"error": "DECRYPTION_FAILED"}`
(added on this branch). Lists are not audited (D10), so a tampered row seen through the list leaves
the log line only.

Why 500 and not 4xx: the client did nothing wrong. The stored data is damaged, which is a server
fault that an administrator must investigate (restore the row from a backup, section 5).

## 3. Digital signatures (RSA-PSS)

### 3.1 What is signed and why

When a field officer completes a distribution, they sign an acknowledgment of exactly what was
handed to which beneficiary. The signature gives:

- **Integrity**: changing any signed value afterwards is detectable (SEC-07).
- **Authenticity and non-repudiation**: only the holder of the officer's private key could have
  made it, and the key is bound to that officer by a certificate from the project CA (D2).

### 3.2 Primitives

`backend/app/services/signing.py`, frozen interface from AGENTS.md section 10:

```
sign(private_key_pem: bytes, payload: bytes) -> bytes
verify(certificate_pem: bytes, payload: bytes, signature: bytes) -> bool
canonical_json(data) -> bytes
```

| Choice | Reason |
|---|---|
| RSA-PSS, SHA-256, MGF1-SHA-256 | PSS is the RSA signature scheme recommended for new designs (PKCS #1 v2.2, RFC 8017); it is randomised and has a security proof. RSA (not EC) because officer certificates are RSA (D4, pki.md). |
| Salt length 32 bytes (= digest length) | Fixed, so the same signature can be checked with `openssl dgst -sigopt rsa_padding_mode:pss -sigopt rsa_pss_saltlen:32` for the live demo; the test `test_sec07_openssl_agrees` proves it. |
| RSA at least 2048 bits | `sign` refuses smaller keys; `verify` returns False for them (`signing.MIN_RSA_BITS`). The CA script issues RSA 3072 officer keys (`scripts/generate_certificates.sh`, `cmd_officer`). |
| Algorithm pinned | `verify` accepts PSS only. A PKCS #1 v1.5 signature made with the very same key is rejected (tested). |
| `verify` never raises | A bad certificate, a non-RSA key, a wrong type or a bad signature all return `False`, so a caller cannot accidentally treat an exception path as "verified". |

`canonical_json` makes the signed bytes reproducible: keys sorted, no spaces, UTF-8, `NaN`
refused, floats refused (money travels as `Decimal`/string, quantities as integers, rule 4).
The same data always gives the same bytes, so a verifier can rebuild the payload from the database
rows and compare it byte for byte.

### 3.3 Acknowledgment payload (as built)

`services/acknowledgments.build_payload` builds the bytes, from the database every time; the client
never sends a payload (`documentation/api_contracts.md`, the `sign` row). The result is stored in
`acknowledgments.payload` with `payload_sha256`, the base64 `signature`, `certificate_id`, `signed_by`,
`signed_at`, `version`, `supersedes_id` and `correction_reason` (`backend/app/models/acknowledgment.py`,
`services/acknowledgments.py`). No PII: the beneficiary is identified by id only.

```json
{"beneficiary_id":7,"distribution_id":41,"items":[{"item_id":2,"quantity":5},{"item_id":9,"quantity":1}],
 "officer_id":3,"signed_at":"2026-12-12T10:00:00Z","version":1}
```

(Keys are sorted by `canonical_json`; the example is wrapped over two lines here, the real payload is one
line without spaces. Values are synthetic.)

- Items are sorted by `item_id` (`services/distributions.lines`, `order_by(DistributionItem.item_id)`).
- `signed_at` is UTC, whole seconds, format `%Y-%m-%dT%H:%M:%SZ` (`_iso`).
- `version` makes each correction a different payload (D13).
- The earlier proposal had `completed_at` and a `type` field. Neither was built; `signed_at` was added
  instead. See section 7, item 9, for what the missing `type` means.
- `POST /distributions/{id}/signing-payload` shows what would be signed now and changes nothing
  (`api/distributions.py`).

### 3.4 Verification (as built)

`POST /acknowledgments/{id}/verify` (`api/acknowledgments.py`, `services/acknowledgments.verify`)
always answers HTTP 200 with four values and writes an `acknowledgment_verify` audit entry:

| Result field | What the code does |
|---|---|
| `signature_valid` | `signing.verify(certificate_pem, payload, signature)` is True. For the **latest** version the payload is rebuilt from today's `distributions` and `distribution_items` rows; for a **superseded** version it is the version's own stored payload (a correction changed the rows, so it cannot be rebuilt). |
| `payload_hash_match` | `sha256(stored payload) == payload_sha256` **and** the hash of the payload being checked equals `payload_sha256`. For the latest version that second part is the rebuilt payload, so a quantity, item or beneficiary changed behind the API makes it False (SEC-07). The hash alone is a quick check: an attacker can recompute it, which is why the signature check exists. |
| `certificate_status` | `valid`, `revoked` (status or CRL), `expired`, `untrusted` (not issued by the mounted issuing CA) or `invalid` (no certificate row). Checked **at the moment of verification** (`certificate_status`, `pki.is_valid`). |
| `previous_version_linked` | Version 1 has no `supersedes_id`; version n points at version n-1. |

The audit entry is `success` only if the signature is valid, the hash matches, the certificate is
`valid` and the link is intact (`api/acknowledgments.py`).

How the five checks proposed on 2026-12-10 ended up:

| Proposed check | Result in the final code |
|---|---|
| 1. Signature verifies against the stored certificate | Built (`signature_valid`). |
| 2. `sha256(payload) == payload_sha256` | Built (`payload_hash_match`). |
| 3. Payload equals the payload rebuilt from the rows | Built for the latest version only (see the table). |
| 4. The certificate belongs to the user in `signed_by` | **Not in the production code.** `services/acknowledgments.verify` and `api/acknowledgments.py` never compare `Certificate.user_id` with `Acknowledgment.signed_by` (searched: the only comparison is `signer_owns_cert` in the test helper `check()` in `tests/test_sec07_signatures.py`). The test `test_sec07_swapping_signature_and_certificate_is_caught_by_ownership` proves the helper, not the API. See section 7, item 8. |
| 5. The certificate was valid **at `signed_at`** | **Not built.** Status is evaluated at verification time. The stored `certificates.revoked_at` is used for the CRL entry (`services/pki.build_intermediate_crl`) but not by `verify`. See section 8, O3, and section 7, item 7. |

Corrections never overwrite: version n+1 points to version n (`supersedes_id`), needs a
`correction_reason`, and gets its own signature (`POST /distributions/{id}/corrections`,
`services/acknowledgments.correct_distribution`). A correction is refused with `409 INTEGRITY_FAILED`
when the current record no longer matches the signature of the previous version, so a changed record
cannot be legitimised by signing over it (`test_a_tampered_record_cannot_be_corrected`). Version 1's
stored payload is left unchanged and both versions verify
(`test_correction_adds_a_version_and_moves_only_the_difference`, `tests/test_corrections.py`).

### 3.5 Endpoints and status (built)

| Route | Capability (`core/permissions.py`) | Effect |
|---|---|---|
| `POST /distributions/{id}/signing-payload` | `sign_distribution` (field officer, own) | Preview, no state change |
| `POST /distributions/{id}/sign` | `sign_distribution` | Checks the password like a login, unlocks the officer key, signs, sets `distributions.status = 'signed'` in the same commit as the acknowledgment row |
| `POST /distributions/{id}/corrections` | `sign_distribution` | New signed version, only the stock difference moves |
| `GET /distributions/{id}/acknowledgments` | `verify_distribution_signature` (same route guard as verify) | Lists versions |
| `POST /acknowledgments/{id}/verify` | `verify_distribution_signature` (admin, auditor, field officer for own) | Section 3.4 |

The step-by-step flow, the error codes and the one-time officer set-up are in [signing.md](signing.md).

## 4. Other mechanisms (owned elsewhere, summarised)

- **Backups** (Warisha, [backup_restore.md](backup_restore.md)): one AES-256-GCM message over the
  whole dump, read and written in 1 MiB chunks (a single nonce and a single tag, not one tag per
  chunk: `backend/app/services/backups.py`, `encrypt_stream`). Binary format with an authenticated
  header (`context: backups`, `key_version: v1`), SHA-256 of the file recorded in the `backups` table.
  Key `BACKUP_KEY`, separate from `FIELD_ENCRYPTION_KEY`. A restored database still holds `v1:`
  tokens, so restoring needs **both** keys; the restore check reports a mismatch between the backup and
  the field key (`_spot_check_beneficiary`).
- **Passwords** (Ayesha): bcrypt cost 12; policy 12 characters minimum and 72 bytes maximum
  (`backend/app/schemas/user.py`); only the hash is stored (SEC-03).
- **JWT** (Ayesha): HS256 with `JWT_SECRET`, 30-minute expiry enforced on decode (`ACCESS_TOKEN_EXPIRE_MINUTES`,
  `core/config.py`), logout adds the token id to `token_denylist` (`api/auth.py`).
- **Officer signing keys** (Saleha, Warisha): section 5.3.
- **Hashes** (Rabia, Warisha): SHA-256 for receipts (SEC-06) and the audit chain (SEC-08). These are
  integrity checks against accidental or unprivileged change, not against someone with full
  database control (audit_chain.md).
- **TLS and PKI** (Ayesha, Warisha): [pki.md](pki.md) and [sec10_tls_evidence.md](sec10_tls_evidence.md).

## 5. Key management

### 5.1 Key inventory

| Key | Format and generation | Stored in | Who can read it | Rotation | If lost | If leaked |
|---|---|---|---|---|---|---|
| `FIELD_ENCRYPTION_KEY` | base64 of 32 random bytes: `openssl rand -base64 32`. The backend refuses to start with any other format (`core/config.decode_field_key`). | `.env` (git-ignored), passed to the backend container as an environment variable (`docker-compose.yml`) | Whoever runs the stack; the backend process | Re-encryption step **not built**; procedure in 5.2.1 | All beneficiary PII is unrecoverable, including in backups. Keep an offline copy (password manager or printed, in a sealed envelope). | Generate a new key, re-encrypt every row (5.2.1), treat every database copy and backup made with the old key as exposed. |
| `BACKUP_KEY` | 64 hex characters (32 bytes): `openssl rand -hex 32`. Checked when a backup command runs, not at startup (`core/config.py`, `services/backups.decode_backup_key`). | `.env` | As above | One key at a time; procedure in 5.2.2 | No backup can be opened. Keep an offline copy (`.env.example` says the same). | New key; make a fresh backup; old backups remain readable to the attacker. |
| `JWT_SECRET` | `openssl rand -hex 32` (`.env.example`). The code requires it to be set, not to be long or random (`core/config.py`: `jwt_secret: str`). | `.env` | As above | Change and recreate the backend (5.2.3): every session is logged out | Nothing is lost; users log in again | Attacker can mint tokens for any role: rotate at once. |
| Officer signing key | RSA 3072, made by `generate_certificates.sh officer <user>` (or the officer's own key via `sign-csr`, which was not chosen: Q2). Re-encrypted under the officer's login password by `python -m app.officer_keys protect` (5.3). | Plaintext key, `.csr`, `.crt` and `.p12` from the script: `secrets/pki/officers/<user>/`. Encrypted key used by the backend: `secrets/pki/officers/<user>/<user>.enc.key`. The **whole** `secrets/pki/officers` folder is mounted read-only into the backend (`docker-compose.yml`). | Whoever has the host folder; the backend container (read-only) | Officer certificate lifetime is 365 days (`OFFICER_DAYS`, `scripts/generate_certificates.sh`); procedure in 5.2.4 | Officer cannot sign; old signatures still verify against the certificate stored in the database | Admin revokes the certificate through `POST /certificates/{serial}/revoke` (CRL regenerated in the same step); the old signatures then report `revoked` (section 7, item 7). |
| Intermediate CA key | RSA 3072, **unencrypted** on disk | `secrets/pki/intermediate/ca.key`, mounted read-only into the backend to sign CRLs | Backend process, CA operator | Lifetime 1825 days (`INT_DAYS`). No renewal command: only a full rebuild (5.2.5) | Cannot issue or revoke until re-issued | Rebuild the PKI (5.2.5); every officer certificate must be re-issued. |
| Root CA key | RSA 4096, encrypted with AES-256 (`-aes-256-cbc`) and a passphrase | `secrets/pki/root/`, used only by the CA script; never mounted | CA operator | Lifetime 3650 days (`ROOT_DAYS`). No renewal command: full rebuild (5.2.5) | No new intermediates, no new root CRL | Whole PKI must be rebuilt. |
| TLS server key | EC P-256 | `secrets/server.key` (copied from `secrets/pki/server/`), mounted read-only into nginx | nginx | Certificate lifetime 365 days (`SERVER_DAYS`); `server --force` (5.2.6) | Re-issue | Re-issue; the server certificate is not in the certificates table, so it cannot be revoked through the API (pki.md section 7). |

Rules that apply to every key:

1. **Separation**: one key per purpose. The field key never encrypts backups, the backup key never
   encrypts fields, the JWT secret is used only for tokens.
2. **Nothing in Git**: `.env`, `secrets/` and `*.key` are git-ignored (`.gitignore`).
   `scripts/check_no_private_keys.sh` is a pre-commit hook that each developer installs
   (`AGENTS.md`, `README.md`); it looks for PEM private-key headers only, so it does not catch
   `BACKUP_KEY`, `JWT_SECRET` or any other hex secret (limitations.md L-20). Tests generate throw-away
   keys at run time.
3. **Generated by a CSPRNG**: the symmetric keys and the JWT secret come from `openssl rand` (or
   `os.urandom` for nonces), never from a person. Two human secrets exist by design: the root CA
   passphrase, and each officer's login password, which also protects that officer's signing key (5.3).
4. **Never logged**: no key, token or plaintext PII in logs, errors or audit details (tested in SEC-04
   and SEC-05; `services/officer_keys.py` raises one detail-free `OfficerKeyError` for every failure).

### 5.2 Rotation procedures

Rotation was listed as "not implemented" on 2026-12-10. The table says what the repository can do today.
Steps that need a tool that does not exist are marked **NOT BUILT** and are not described as if they
worked. Commands are the ones already in the repository; none of the procedures below has been run by
the author of this document (the stack cannot be run from here), so treat every one as untested until
the team has done it once on synthetic data. Never paste a key, token or password into a chat, a ticket
or this file; type them at a prompt or put them in `.env`.

| Key | Can the repository rotate it today? | Section |
|---|---|---|
| `FIELD_ENCRYPTION_KEY` | **No.** The re-encryption command is not built. | 5.2.1 |
| `BACKUP_KEY` | New backups: yes. Re-encrypting old backups: no tool. | 5.2.2 |
| `JWT_SECRET` | Yes. | 5.2.3 |
| Officer signing key | Yes, with the CA script, `pki_admin` and `officer_keys`. | 5.2.4 |
| Intermediate CA, root CA | Only by rebuilding the whole PKI. | 5.2.5 |
| TLS server key | Yes. | 5.2.6 |

#### 5.2.1 `FIELD_ENCRYPTION_KEY`

What the code does today (`backend/app/services/crypto.py`): `encrypt_field` always writes `v1:` tokens
with the one key in `settings.field_encryption_key`; `decrypt_field` accepts only `v1:` and the same
key. There is no second key setting and no re-encryption command. Replacing the value in `.env` without
re-encrypting makes every beneficiary read fail with `500 DECRYPTION_FAILED` (section 2.4), and a backup
made before the change no longer matches (the restore check's spot check returns False,
`services/backups._spot_check_beneficiary`).

Procedure (steps 3 and 4 are **NOT BUILT**):

1. Take a backup and run the restore check (`./scripts/backup.sh --actor <admin>`, then
   `./scripts/restore.sh --actor <admin>`, backup_restore.md). Keep the old key offline with the date and
   the backup file name. This backup is the way back.
2. Generate the new key: `openssl rand -base64 32`. Do not put it in `.env` yet.
3. **NOT BUILT:** a one-off command (for example `python -m app.rotate_field_key`) that holds both keys at
   once and, for every row of `beneficiaries` and every column in `ENCRYPTED_COLUMNS`
   (`full_name_enc`, `national_id_enc`, `phone_enc`, `address_enc`, `services/beneficiaries.py`):
   decrypts with the old key and the context `beneficiaries.<field>`, encrypts with the new key and the
   same context, and writes the row, one transaction per row. It must write ids only to the audit log, never
   a value or a token. The only callers of `encrypt_field` and `encrypt_optional` in the application are
   in `services/beneficiaries.py` (searched), so those four columns are the whole scope today.
4. **NOT BUILT:** if the team wants old and new tokens to coexist during the change, `decrypt_field` has
   to pick the key by prefix (`v1:` old, `v2:` new) as the 2026-12-10 draft proposed. The other
   option, a short maintenance window with the backend stopped, needs no prefix change.
5. Put the new key in `.env`, recreate the backend (`docker compose up -d backend`; standard Compose
   behaviour, not tested here), and check that `GET /api/beneficiaries/{id}` answers 200 for a synthetic
   record and that a new backup passes `restore.sh`.
6. Retire the old key only when no database copy or backup that you still need was made with it. Backups
   made before the change need the old key **and** the old field key to be useful (section 4).

If the key is leaked rather than rotated on schedule, step 3 does not undo the exposure: every database
copy and backup made with the old key stays readable to the attacker.

#### 5.2.2 `BACKUP_KEY`

What the code does today (`backend/app/services/backups.py`): one key from `BACKUP_KEY`. The header of
every backup says `key_version: v1`, `decrypt_stream` refuses any other version, and a file made with a
different key fails the GCM tag check with "decryption failed ... BACKUP_KEY is not the key that made
it". Because every key is "v1", the file does not say **which** key made it.

1. Take and check a backup with the current key (`./scripts/backup.sh --actor <admin>`,
   `./scripts/restore.sh --actor <admin>`).
2. Write down which backup files the old key opens (`./scripts/backup.sh list`) and store the old key
   offline next to that list.
3. Generate the new key: `openssl rand -hex 32`. Put it in `.env`, recreate the backend
   (`docker compose up -d backend`).
4. Take a new backup and run `restore.sh` on it. From now on new backups use the new key.
5. Old backups cannot be opened with the new key. **NOT BUILT:** a command that re-encrypts an old backup
   under the new key; the `key_version` field would also need a second value. Until then keep the old key
   for as long as the old backups are kept, or delete the old backups (there is no pruning either,
   limitations.md L-37).
6. To open an old backup, put the old key back in `.env` for that restore only.

#### 5.2.3 `JWT_SECRET`

1. `openssl rand -hex 32`. Put the value in `.env` as `JWT_SECRET` (the compose file stops with an error if it
   is unset, `docker-compose.yml`). A shorter value than 32 bytes triggers a PyJWT warning
   (`backend/app/tests/conftest.py`, comment on `JWT_SECRET`).
2. Recreate the backend: `docker compose up -d backend`.
3. Effect: every token signed with the old secret fails `decode_access_token` (`core/security.py`), and
   the callers turn that into one generic 401. Everyone logs in again. No data changes. Rows in
   `token_denylist` stay harmless: they are keyed by token id and are deleted after expiry at the next
   logout (`api/auth.py`).
4. Check: log in through the UI; a token saved before the change must answer 401 on `GET /api/auth/me`
   (not verified here).
5. Rollback: put the old value back. Tokens issued under it and not yet expired (30 minutes at most)
   work again.

#### 5.2.4 Officer signing key

When: yearly (the certificate lifetime), after a suspected leak of the key file, the `.p12` or the
officer's password, or when the officer's key file cannot be unlocked and no plaintext key is left
(5.4).

1. Decide about revocation. **Leak:** an admin revokes the old certificate (`POST /api/certificates/{serial}/revoke`,
   capability `revoke_certificates`, reasons in `services/pki.REVOCATION_REASONS`); the CRL is regenerated in
   the same step. **Routine renewal:** revoking is optional, but note section 7, item 7: with the code as it is,
   an old certificate that is revoked **or has expired** makes the officer's earlier acknowledgments report
   `revoked` or `expired` when they are verified later.
2. Delete (or securely move away) the officer's old folder. `generate_certificates.sh officer` refuses to
   run while `secrets/pki/officers/<user>/<user>.crt` exists (its own message says to revoke, then delete
   the folder). The public certificate stays in the database (`certificates.certificate_pem`), so old
   signatures can still be checked without the file.
3. `./scripts/generate_certificates.sh officer <user>` (new key, certificate and `.p12`). The script's
   `officer` command signs with the intermediate CA, which has no passphrase; `documentation/signing.md`
   says it needs the root CA passphrase, which the script does not support (script read, not run).
4. Record the new certificate: `docker compose run --rm -T backend python -m app.pki_admin register --username <user> < secrets/pki/officers/<user>/<user>.crt`.
5. Protect the new key under the officer's **current** login password, with the commands in
   [signing.md](signing.md) ("Setting up an officer"). The command checks the password against the stored
   hash and refuses a wrong one (`backend/app/officer_keys.py`).
6. Check that the officer can sign a synthetic completed distribution and that `verify` reports
   `certificate_status: valid` for the new acknowledgment. `signing_certificate` picks the newest active
   certificate that passes `pki.is_valid` (`services/acknowledgments.py`).
7. Delete the new plaintext `<user>.key` or keep it: that is the trade-off in 5.4.

#### 5.2.5 Intermediate CA and root CA

The script has no renewal command. `generate_certificates.sh init` stops when an intermediate CA already
exists ("Delete $PKI yourself to start over (this invalidates every certificate)"). The only supported
path is a rebuild:

1. Take a backup and keep a copy of the old **public** `root_ca.crt` and `intermediate/ca.crt` with it, so
   that old signatures can still be checked by hand.
2. Revoke every active officer certificate through the API (or do it right after the rebuild: the CRL is
   built from the database rows, `services/pki.build_intermediate_crl`). Reason: `pki.is_valid` checks the
   database status, the dates and the CRL, **not** the chain to the CA (`services/pki.py`), so an old
   certificate row left `active` still passes it after the rebuild. Revoking closes that.
3. Delete `secrets/pki` and run `./scripts/generate_certificates.sh init` (asks for a new root passphrase), then
   `./scripts/generate_certificates.sh server --force`, then `docker compose restart nginx`. Give the new
   `secrets/pki/root_ca.crt` to whoever checks TLS (`scripts/check_tls.sh`).
4. For every officer, run the whole of 5.2.4 (new key, certificate, `register`, `protect`). Restart the
   backend so that it reads the new intermediate (`docker compose up -d backend`).
5. Effect on history: old acknowledgments keep `signature_valid: true`, but `certificate_status` is no longer
   `valid`: `revoked` if step 2 was done (status is checked first), otherwise `untrusted` because the
   certificate no longer chains to the mounted CA (`services/acknowledgments.certificate_status`,
   `_chains_to_ca`).
6. Check: `./scripts/generate_certificates.sh status`, `docker compose run --rm backend python -m app.pki_admin status`.

Routine (not rotation): the intermediate CRL lasts 30 days (`PKI_CRL_DAYS`); run
`docker compose run --rm backend python -m app.pki_admin refresh-crl` before it expires or every officer
certificate is refused (limitations.md L-30). The root CRL lasts 365 days; `./scripts/generate_certificates.sh root-crl`
re-signs it and needs the root passphrase. Changing the root key's passphrase has no command: **NOT BUILT**
(an `openssl` re-encryption by hand was not verified).

#### 5.2.6 TLS server key

`./scripts/generate_certificates.sh server --force`, then `docker compose restart nginx`, then
`./scripts/check_tls.sh <path to root_ca.crt>` for the evidence (pki.md, sec10_tls_evidence.md). A new
key and certificate are made every time (`cmd_server`). Needs no change in the database.

### 5.3 Officer key storage (D3, as built)

The plan's recommended answer was built, and Q2's device-side alternative was rejected
(`documentation/api_contracts.md`, D7 and Q2). The server holds each field officer's private key as PKCS #8,
encrypted under the officer's login password, and unlocks it only while the officer types that password.

```
password -> officer_keys.unlock(username, password, certificate_pem) -> unencrypted PEM in memory
         -> signing.sign(pem, payload) -> reference dropped
```

| Point | Behaviour | Code |
|---|---|---|
| Making the file | `python -m app.officer_keys protect --username <u>` reads the plaintext key from stdin and the password from the environment variable `OFFICER_PASSWORD`, checks it against the stored bcrypt hash, and writes the encrypted key to stdout. Refuses a non-RSA key or one under 2048 bits. | `backend/app/officer_keys.py`, `services/officer_keys.protect` |
| Encryption scheme | `BestAvailableEncryption`: the `cryptography` library chooses the algorithm. The scheme and cost actually used by the library version in the backend image are **not verified**: `requirements.txt` has `cryptography>=42`, unpinned. | `services/officer_keys.py` |
| Where it lives | `secrets/pki/officers/<user>/<user>.enc.key`, found through `OFFICER_KEY_DIR` (default `/run/pki/officers`). The user name must match the username rule, and the resolved path may not leave the folder. | `core/config.py`, `services/officer_keys.key_path` |
| Unlocking | Wrong password, missing file, corrupt file, a file over 16 KiB, and a key that does not match the certificate's public key all raise the same `OfficerKeyError`. The API answers `422 SIGNING_KEY_UNAVAILABLE` for all of them. | `services/officer_keys.unlock`, `services/acknowledgments.sign_distribution` |
| `sign()` | Unchanged and still frozen: it takes an unencrypted PEM and rejects an encrypted one ("unlock it before signing"). No `password=` argument was added. | `services/signing.py` |
| Password check | Same bcrypt check and same lockout counter as login, so guessing at the signing screen costs attempts. | `services/acknowledgments.py` (`auth_svc.authenticate`) |

The login password does two jobs: the database holds its bcrypt hash, and the key file is encrypted under
the same password. Someone who has a copy of the database **and** of `secrets/pki/officers/` can test
guesses against both offline. The key is not hardware-backed (no HSM, no smart card).

### 5.4 What happens to an officer's signing key when the login password changes

Read from `backend/app/services/officer_keys.py`, `backend/app/officer_keys.py`,
`backend/app/services/acknowledgments.py`, `backend/app/api/auth.py` and `backend/app/api/users.py`.

1. **The application has no way to change a password.** `password_hash` is written only when a user is
   created: `services/users.create_user`, `seed.py` and `create_admin.py` (searched for every assignment).
   `api/auth.py` has `login`, `logout` and `me`; `api/users.py` has create, list, get, role change,
   activate and deactivate. There is no change, reset or forced-change route (limitations.md L-09). As built,
   an officer's login password never changes, so their key file never falls out of step through the
   application.
2. **The documents assume a change path that does not exist.** `documentation/signing.md` ("Limits"),
   `documentation/api_contracts.md` (D7) and the docstring of `backend/app/officer_keys.py` all say to run `protect`
   again after a password change. That can only follow a change made by editing the database directly or
   by code added later.
3. **If the hash were changed anyway** (direct database edit), nothing re-encrypts the key file:
   - Login with the new password works.
   - Signing with the new password passes the bcrypt check, then `unlock` cannot decrypt the file made under the old
     password, so the officer gets `422 SIGNING_KEY_UNAVAILABLE` ("Ask an administrator to protect it
     again"). Nothing is signed and the distribution stays `completed`.
   - Signing with the old password fails the bcrypt check: `403 INVALID_CREDENTIALS`, audited, and it counts
     toward the 5-failure lockout.
   - Test: `test_key_protected_under_an_old_password_is_unavailable` (`tests/test_sec07_api.py`) covers the
     login-password-right, key-password-wrong case. Recorded result in the repository: not verified.
4. **Ways back.**
   - The plaintext `<user>.key` is still on the host: run `protect` again (signing.md, "Setting up an
     officer"). The command needs the officer's **current** login password in `OFFICER_PASSWORD`, so an admin
     cannot do it without the officer.
   - The plaintext key was deleted (signing.md suggests deleting it): **no command can re-wrap the
     encrypted file.** `protect` loads its input with no password, so an encrypted file is refused
     ("Input is not a usable unencrypted RSA private key"). The only way back is a new key and certificate
     (5.2.4), which leaves the old acknowledgments checkable but changes their `certificate_status`
     (section 7, item 7).
5. **The trade-off is real.** `docker-compose.yml` mounts the whole `secrets/pki/officers` folder into the
   backend, read-only. A plaintext `<user>.key` or `.p12` left there is visible inside the container, although
   the code only ever opens `<user>.enc.key`. The module docstring of `services/officer_keys.py` says the
   plaintext key "never has to reach the backend"; that holds only if the plaintext file is moved out of that folder.
   Keeping it makes a password change recoverable; removing it makes a stolen container or folder less useful.
   The team has not decided which; it is listed as a limitation (section 7, item 10).
6. The `SIGNING_KEY_UNAVAILABLE` message tells the officer to ask an administrator. What the administrator can
   actually do is in point 4.

## 6. Tests

| ID | Objective (Implementation Plan, section 7) | Tests (collected with `pytest --collect-only`) | Result recorded in the repository |
|---|---|---|---|
| SEC-04 | Beneficiary fields are ciphertext | `test_beneficiaries.py` (`test_sec04_*`), `test_crypto.py` (30) | testing_report.md: not yet run on the Docker stack; app-level checks pass (22 passed, 2026-12-08, `evidence/SEC-04/pytest_sec04.txt`) |
| SEC-05 | Tampered ciphertext rejected | `test_sec05_tampered_ciphertext.py` (24), `test_crypto.py` | testing_report.md: not yet run on the Docker stack; app-level checks pass (`evidence/SEC-05/`) |
| SEC-07 | Modified signed distribution fails verification | `test_sec07_signatures.py` (38, primitives and stored rows), `test_sec07_api.py` (36, signing, verification, officer keys), `test_corrections.py` (5) | `evidence/SEC-07/pytest_sec07.txt`: 38 passed (the primitives file only). No recorded result for `test_sec07_api.py` or `test_corrections.py`: not verified. Screenshots of the live check and of revocation are in `evidence/SEC-07/`. |
| SEC-12 | Encrypted backup restore (timed) | `test_backups.py` (73), `scripts/test_backup_scripts.sh` | Three timed restores are recorded in `evidence/SEC-12/three_runs.txt`. The summary table in testing_report.md still says "NOT YET RUN": the two disagree and the report has not been updated (limitations.md L-47). |

Details, evidence and the commands for the Docker-stack run are in [testing_report.md](testing_report.md).
Nothing in sections 5.2 and 5.4 (rotation, password change) has a test of its own except the one named in 5.4.

## 7. Limitations

1. **Same-column swap between rows.** The AAD binds a token to its column, not to its row. Someone
   with write access to the database can swap two beneficiaries' `full_name_enc` values and both still
   decrypt (to each other's names). Binding the row id would need the id before the insert (or a
   separate random row key) and a migration; not done. The audit chain and backups are the detective
   controls for this case.
2. **The keys sit next to the data.** `FIELD_ENCRYPTION_KEY`, `BACKUP_KEY` and `JWT_SECRET` are in `.env` on the
   same laptop as the database, and the intermediate CA key is unencrypted under `secrets/`. Encryption
   protects a stolen database file or backup, not a fully compromised host. A production system would use a
   KMS or HSM.
3. **Rotation is partly manual and partly not built** (5.2). There is no command that re-encrypts beneficiary
   fields under a new key, `decrypt_field` accepts only `v1:`, and backups have one key version (`v1`) with
   no way to tell which key made a file. Replacing the intermediate or root CA is a full rebuild.
4. **No search on encrypted fields.** Lookup by name or national id would need a keyed blind index
   (HMAC) column; not built.
5. **Nonce limit.** Random 96-bit nonces are safe for about 2^32 encryptions per key (NIST SP 800-38D);
   the lab dataset is many orders of magnitude below that.
6. **Officer keys are server-held and not hardware-backed** (5.3). A server compromise plus a guessed
   password exposes them (signing.md, "Limits"; limitations.md L-26).
7. **Certificate status is judged when verifying, not when signing.** `certificate_status` uses the current time
   and the current status (`services/acknowledgments.certificate_status`). A certificate revoked after
   a correct signature, or one that has simply expired (365 days by default, `OFFICER_DAYS`), makes the
   old acknowledgment report `revoked` or `expired` and the verify audit entry `failure`, while
   `signature_valid` stays true (`test_revoked_certificate_fails_verification_even_though_the_maths_is_right`).
   `certificates.revoked_at` is not compared with `signed_at`. Every yearly officer renewal has this effect.
8. **Verification does not tie the certificate to `signed_by`** (3.4, check 4). Someone with write access to the
   database who also holds another registered officer's key could replace both the signature and the
   `certificate_id` and `verify` would report a valid signature and a `valid` certificate. The payload does carry
   `officer_id`, but `verify` does not compare it with the certificate's owner. A one-line comparison of
   `Certificate.user_id` with `Acknowledgment.signed_by` would close it; not built.
9. **The payload has no document-type field.** The 2026-12-10 draft proposed `type`. The only caller of
   `signing.sign` in the application is `services/acknowledgments.py` (searched), so today nothing else is
   signed with an officer key; if a second kind of signed document is ever added, give it a distinct field first.
10. **Password change and the officer key** (5.4). There is no password change, so the problem cannot arise
    through the application; if the hash is changed by hand the key file is not re-encrypted, and with the plaintext
    key deleted no command can recover it. Keeping the plaintext key in `secrets/pki/officers/<user>/` exposes it
    inside the backend container. No decision recorded.
11. **A tampered row is refused as a whole.** This is deliberate (no partial data), but one damaged
    row makes the field officer's list answer 500 until the row is restored.

## 8. Decisions that were open

All four questions of the 2026-12-10 draft are settled by the merged code or by `documentation/api_contracts.md`.
Where the code differs from what was proposed, the table says so.

| # | Question (draft) | Proposed then | Final | Evidence |
|---|---|---|---|---|
| O1 | Accept the acknowledgment payload in 3.3? | Yes, with `completed_at` and `type` | Built **without** `completed_at` and `type`, **with** `signed_at`. Team sign-off on the field list is not recorded: D4 in `api_contracts.md` confirms the canonical-JSON rule, not the fields. | `services/acknowledgments.build_payload`; `tests/test_sec07_api.py` (`test_payload_is_deterministic_and_has_no_pii`) |
| O2 | D3: unlock in S-03 before `sign()`, or add `password=` to `sign()`? | Unlock in S-03; keep `sign()` frozen | **Unlock outside `sign()`; `sign()` unchanged.** Q2 and D7 record the server-held key. | `services/officer_keys.unlock`, `services/signing.sign`; `api_contracts.md` D7, Q2 |
| O3 | A certificate revoked **after** a signature was made: is the old signature still valid? | Yes if `signed_at` is before `revoked_at`, flagged in the response | **Not as proposed.** `signature_valid` stays true, but `certificate_status` is `revoked` whatever the dates, and the audit entry is `failure`. No comparison with `revoked_at`. Recorded as a limitation (section 7, item 7). | `services/acknowledgments.certificate_status`; `tests/test_sec07_api.py` (`test_revoked_certificate_fails_verification_even_though_the_maths_is_right`) |
| O4 | Should list reads that hit a tampered row also be audited? | No (D10 keeps lists unaudited); the log line is enough | **No.** D10 is confirmed: only `GET /beneficiaries/{id}` writes `beneficiary_view`. | `api_contracts.md` D10 (confirmed 2026-12-14); `api/beneficiaries.py` |

Still open for the team (none of these blocks a build): which way to go on the plaintext officer key (5.4,
point 5); whether to add the `signed_by` check (7, item 8); whether to build the field-key re-encryption command
(5.2.1) or accept the limitation.
