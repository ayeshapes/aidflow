# Cryptographic implementation and key management

| | |
|---|---|
| Ticket | D-03 (Implementation Plan, Week 2; section 9 "Cryptographic implementation and key management") |
| Owner | Saleha (Beneficiaries, encryption, distribution, signing) |
| Status | **Draft, 2026-12-10.** Describes the merged code on `develop` plus this branch. Items marked *proposed* need a team decision before they are final. |
| Related | [pki.md](pki.md) (CA, certificates, CRL), [backup_restore.md](backup_restore.md) (backup encryption), [audit_chain.md](audit_chain.md) (hash chain), [testing_report.md](testing_report.md) (SEC-04, SEC-05, SEC-07) |

AidFlow is a lab project that runs on a developer laptop with synthetic data only. Everything below
is sized for that: it shows correct use of standard algorithms, not a production key-management
service. The limitations are listed in [section 7](#7-limitations).

## 1. Summary: every cryptographic mechanism in AidFlow

| Purpose (CIA) | Mechanism | Code | Key / secret | Status | Test |
|---|---|---|---|---|---|
| Confidentiality of beneficiary PII at rest | AES-256-GCM, random 96-bit nonce, column name as AAD | `backend/app/services/crypto.py`, `services/beneficiaries.py` | `FIELD_ENCRYPTION_KEY` | Built (F-07, S-01) | SEC-04, SEC-05 |
| Integrity and non-repudiation of distribution acknowledgments | RSA-PSS with SHA-256 over canonical JSON | `backend/app/services/signing.py` | Officer RSA key, certificate from the project CA | Primitives built (this branch). Storing and serving acknowledgments is S-03, not built | SEC-07 |
| Confidentiality and integrity of backups | AES-256-GCM over the `pg_dump` stream, SHA-256 of the file | `backend/app/services/backups.py` | `BACKUP_KEY` | Built (W-04, Warisha) | SEC-12 (pending) |
| Password storage | bcrypt, cost 12, random salt | `backend/app/core/security.py` | none (per-hash salt) | Built (A-01) | SEC-03 |
| Session tokens | JWT, HMAC-SHA256 (HS256), 30-minute expiry, denylist on logout | `backend/app/core/security.py` | `JWT_SECRET` | Built (A-01) | SEC-01, SEC-02 |
| Integrity of supplier receipts | SHA-256 stored at upload | `backend/app/services/integrity.py` | none | Built (F-08, R-03) | SEC-06 |
| Integrity of the audit log | SHA-256 hash chain | `backend/app/services/audit.py` | none | Built (W-02) | SEC-08 |
| Confidentiality and integrity in transit | TLS 1.2/1.3, ECDHE + AES-GCM / ChaCha20 ciphers only | `nginx/aidflow.conf` | Server key (EC P-256) and CA-issued certificate | Built (A-05, W-01) | SEC-10 |
| Identity of officers and the server | X.509 PKI: root (RSA 4096), intermediate (RSA 3072), CRL | `scripts/generate_certificates.sh`, `services/pki.py` | CA keys | Built (W-01, W-03) | SEC-09 (pending) |

The rest of this document covers the two mechanisms this stream owns (field encryption and
signatures) in detail, then the key management for every key in the table.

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
| `v1:` prefix | Lets a later format or key version (`v2:`) live next to old rows during a key rotation (section 5.2). |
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

### 3.2 Primitives (built on this branch)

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
| RSA at least 2048 bits | `sign` refuses smaller keys; `verify` returns False for them. The CA script issues RSA 3072 officer keys. |
| Algorithm pinned | `verify` accepts PSS only. A PKCS #1 v1.5 signature made with the very same key is rejected (tested). |
| `verify` never raises | A bad certificate, a non-RSA key, a wrong type or a bad signature all return `False`, so a caller cannot accidentally treat an exception path as "verified". |

`canonical_json` makes the signed bytes reproducible: keys sorted, no spaces, UTF-8, `NaN`
refused, floats refused (money travels as `Decimal`/string, quantities as integers, rule 4).
The same data always gives the same bytes, so a verifier can rebuild the payload from the database
rows and compare it byte for byte.

### 3.3 Acknowledgment payload (*proposed* for S-03)

Stored in `acknowledgments.payload` (table already exists, migration 0003). No PII: the
beneficiary is identified by id only.

```json
{"beneficiary_id":7,"completed_at":"2026-12-09T10:30:00+00:00","distribution_id":41,
 "items":[{"item_id":2,"quantity":5},{"item_id":9,"quantity":1}],
 "officer_id":3,"type":"aidflow.distribution_acknowledgment","version":1}
```

Items are sorted by `item_id`. `type` stops a signature over some other AidFlow document being
reused as an acknowledgment. `version` makes each correction a different payload (D13).

### 3.4 Verification (*proposed* for S-03, exercised by SEC-07 tests)

A stored acknowledgment is accepted only if all of these hold:

1. `verify(certificate.certificate_pem, payload, base64decode(signature))` is True.
2. `sha256(payload) == payload_sha256` (quick check only: an attacker can recompute it, which is why check 1 exists; tested).
3. The payload equals the payload rebuilt from the current `distributions` and `distribution_items` rows (detects a changed quantity, item or beneficiary in the business tables).
4. The certificate belongs to the user in `signed_by` (detects swapping in another officer's signature **and** certificate; tested).
5. `pki.is_valid(db, certificate.serial)` was True at `signed_at` (I-02, with Warisha; see open question O3).

Corrections never overwrite: version n+1 points to version n (`supersedes_id`), needs a
`correction_reason`, and gets its own signature. Version 1's signature stays valid and never
covers version 2 (tested).

### 3.5 Not built yet (S-03, waits on D2, D3 and Q6)

- The endpoints: sign, read, verify, correct (capabilities `sign_distribution`,
  `verify_distribution_signature` already exist in the permission table; reads wait on Q6).
- Where the officer's private key lives and how it is unlocked (D3, section 5.1).
- Setting `distributions.status = 'signed'`.

## 4. Other mechanisms (owned elsewhere, summarised)

- **Backups** (Warisha, [backup_restore.md](backup_restore.md)): AES-256-GCM in 1 MiB chunks, binary
  format with an authenticated header (`context: backups`), SHA-256 of the file recorded in the
  `backups` table. Key `BACKUP_KEY`, separate from `FIELD_ENCRYPTION_KEY`. A restored database still
  holds `v1:` tokens, so restoring needs **both** keys.
- **Passwords** (Ayesha): bcrypt cost 12, 12 to 72 bytes; only the hash is stored (SEC-03).
- **JWT** (Ayesha): HS256 with `JWT_SECRET`, 30-minute expiry enforced on decode, logout adds the
  token id to `token_denylist`.
- **Hashes** (Rabia, Warisha): SHA-256 for receipts (SEC-06) and the audit chain (SEC-08). These are
  integrity checks against accidental or unprivileged change, not against someone with full
  database control (audit_chain.md).
- **TLS and PKI** (Ayesha, Warisha): [pki.md](pki.md) and [sec10_tls_evidence.md](sec10_tls_evidence.md).

## 5. Key management

### 5.1 Key inventory

| Key | Format and generation | Stored in | Who can read it | Rotation | If lost | If leaked |
|---|---|---|---|---|---|---|
| `FIELD_ENCRYPTION_KEY` | base64 of 32 random bytes: `openssl rand -base64 32`. The backend refuses to start with any other format (`core/config.decode_field_key`). | `.env` (git-ignored), passed to the backend container as an environment variable | Whoever runs the stack; the backend process | Not implemented; procedure in 5.2 | All beneficiary PII is unrecoverable, including in backups. Keep an offline copy (password manager or printed, in a sealed envelope). | Generate a new key, re-encrypt every row (5.2), treat every database copy and backup made with the old key as exposed. |
| `BACKUP_KEY` | 64 hex characters (32 bytes): `openssl rand -hex 32` | `.env` | As above | One key version (`key_version: v1` in the backup header) | No backup can be opened. Keep an offline copy. | New key; make a fresh backup; old backups remain readable to the attacker. |
| `JWT_SECRET` | `openssl rand -hex 32` | `.env` | As above | Change and restart: every session is logged out | Nothing is lost; users log in again | Attacker can mint tokens for any role: rotate at once. |
| Officer signing key | RSA 3072, made by `generate_certificates.sh officer <user>` (or the officer's own key via `sign-csr`, Q2) | `secrets/pki/officers/<user>/` and the officer's `.p12` today; for S-03 see D3 below | The officer (and today, whoever ran the CA script) | New key and certificate each year (certificate lifetime), or after revocation | Officer cannot sign; old signatures still verify with the stored certificate | Admin revokes the certificate (CRL regenerated); signatures made after the revocation time are rejected. |
| Intermediate CA key | RSA 3072 | `secrets/pki/intermediate/ca.key`, mounted read-only into the backend to sign CRLs | Backend process, CA operator | Re-issue from the root | Cannot issue or revoke until re-issued | Root revokes the intermediate; every officer certificate must be re-issued. |
| Root CA key | RSA 4096, encrypted with AES-256 | `secrets/pki/root/`, used only by the CA script | CA operator | Not planned (10-year lab root) | No new intermediates | Whole PKI must be rebuilt. |
| TLS server key | EC P-256 | `secrets/server.key`, mounted read-only into nginx | nginx | With the certificate | Re-issue | Revoke and re-issue. |

Rules that apply to every key:

1. **Separation**: one key per purpose. The field key never encrypts backups, the backup key never
   encrypts fields, the JWT secret is used only for tokens.
2. **Nothing in Git**: `.env`, `secrets/` and `*.key` are git-ignored; `scripts/check_no_private_keys.sh`
   runs before every push to main. Tests generate throw-away keys at run time.
3. **Generated by a CSPRNG**: `openssl rand` or `os.urandom`; never typed by a person, never a passphrase.
4. **Never logged**: no key, token or plaintext PII in logs, errors or audit details (tested in SEC-04 and SEC-05).

### 5.2 Rotating `FIELD_ENCRYPTION_KEY` (*proposed*, not implemented)

The `v1:` prefix was chosen so this can be added without a schema change:

1. Add `FIELD_ENCRYPTION_KEY_V2` to `.env`; `encrypt_field` writes `v2:` tokens with it; `decrypt_field`
   picks the key by prefix.
2. A one-off command (for example `python -m app.rotate_field_key`) decrypts each `v1:` value and
   re-encrypts it as `v2:` inside one transaction per row, audited with ids only.
3. When no `v1:` token is left, remove the old key from `.env` and take a fresh backup.

### 5.3 Officer key storage (D3, *proposed* answer)

The plan's recommended answer: officer private keys are stored server-side as PKCS #8 encrypted
with a key derived from the officer's password, and unlocked only for the moment of signing, when the
officer re-enters their password. The frozen `sign()` takes an **unencrypted** PEM (it rejects an
encrypted one with "unlock it before signing"), so S-03 would decrypt in memory with
`serialization.load_pem_private_key(pem, password=...)` and pass the result on, or the team agrees to
add a keyword-only `password=None` to `sign()` (a shared-interface change: needs a team-chat note
and an api_contracts.md update in the same PR). The alternative (Q2) is that the key never leaves
the officer's device and the browser signs; that is stronger but much more work in four weeks.

Either way the documented limitation stays: the key is not hardware-backed (no HSM, no smart card).

## 6. Tests

| ID | Objective (Implementation Plan, section 7) | Tests | Result on this branch |
|---|---|---|---|
| SEC-04 | Beneficiary fields are ciphertext | `test_beneficiaries.py` (`test_sec04_*`), `test_crypto.py` | Pass in-process |
| SEC-05 | Tampered ciphertext rejected | `test_sec05_tampered_ciphertext.py` (24), `test_crypto.py` | Pass in-process |
| SEC-07 | Modified signed distribution fails verification | `test_sec07_signatures.py` (38) | Pass in-process |

Details, evidence and the commands for the Docker-stack run are in [testing_report.md](testing_report.md).

## 7. Limitations

1. **Same-column swap between rows.** The AAD binds a token to its column, not to its row. Someone
   with write access to the database can swap two beneficiaries' `full_name_enc` values and both still
   decrypt (to each other's names). Binding the row id would need the id before the insert (or a
   separate random row key) and a migration; not done. The audit chain and backups are the detective
   controls for this case.
2. **The key sits next to the data.** `FIELD_ENCRYPTION_KEY` is in `.env` on the same laptop as the
   database. Encryption protects a stolen database file or backup, not a fully compromised host. A
   production system would use a KMS or HSM.
3. **No key rotation** (5.2) and **one backup key version**.
4. **No search on encrypted fields.** Lookup by name or national id would need a keyed blind index
   (HMAC) column; not built.
5. **Nonce limit.** Random 96-bit nonces are safe for about 2^32 encryptions per key (NIST SP 800-38D);
   the lab dataset is many orders of magnitude below that.
6. **Signatures are not built end to end.** Only the primitives and SEC-07 tests exist; officer key
   storage and the endpoints are S-03. Officer keys are not hardware-backed (D3).
7. **A tampered row is refused as a whole.** This is deliberate (no partial data), but one damaged
   row makes the field officer's list answer 500 until the row is restored.

## 8. Open questions for the team

| # | Question | Proposed answer | Decides |
|---|---|---|---|
| O1 | Accept the acknowledgment payload in 3.3? | Yes | Saleha, Ayesha (API contract) |
| O2 | D3: unlock in S-03 before `sign()`, or add `password=` to `sign()`? | Unlock in S-03; keep `sign()` frozen | Team (shared interface) |
| O3 | A certificate revoked **after** a signature was made: is the old signature still valid? | Yes if `signed_at` is before `revoked_at`; flagged in the verify response | Saleha, Warisha (I-02) |
| O4 | Should list reads that hit a tampered row also be audited? | No (D10 keeps lists unaudited); the log line is enough | Saleha, Warisha |
