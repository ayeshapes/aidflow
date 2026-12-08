# AidFlow PKI (tickets W-01, W-03, A-05 finish)

Owner: PKI stream (Warisha). Status: built and tested in-process and on a throwaway Docker
stack (2026-12-08). mTLS in nginx and cert-login are ticket I-03 and are **not** switched on.

## 1. Hierarchy

```
AidFlow Root CA                RSA 4096, 10 years, key AES-256 encrypted, offline
  └─ AidFlow Intermediate CA   RSA 3072, 5 years, pathlen:0, issues everything below
       ├─ server (CN=localhost) EC P-256, 1 year, serverAuth, SAN localhost/127.0.0.1/::1  → nginx (SEC-10)
       └─ officer (CN=<username>) RSA 3072, 1 year, clientAuth, digitalSignature + nonRepudiation
                                → acknowledgment signatures (RSA-PSS, D4/D7) and later mTLS (I-03)
```

Why two tiers: the root key signs only the intermediate and the root CRL, so it can stay
encrypted and unused. The intermediate is the one that must be online (the backend signs CRLs
with it). If it is ever compromised, the root revokes it and issues a new one; officer
certificates are re-issued, the root and every client's trust in it stay.

Every certificate gets a random 128-bit serial (RFC 5280: unpredictable, positive).
Officer keys are RSA because D4 signs acknowledgments with RSA-PSS using the certificate key.

## 2. Where the files are

All under `secrets/pki/` (git-ignored; `scripts/check_no_private_keys.sh` fails on any key
outside `secrets/`).

| Path | What | Who may see it |
|---|---|---|
| `root_ca.crt` | root certificate (public) = the `ca.pem` clients and `check_tls.sh` trust | anyone |
| `ca_chain.crt` | intermediate + root (public) | anyone |
| `root/ca.key` | root key, passphrase-encrypted | PKI owner only; never mounted, never shared |
| `intermediate/ca.key`, `ca.crt` | issuing CA | mounted **read-only** into the backend (CRL signing) |
| `crl/root.crl.pem` | root CRL, signed by the root (1 year) | public |
| `crl/intermediate.crl.pem` | intermediate CRL, signed by the intermediate (30 days) | public; rewritten by the backend |
| `crl/crl_bundle.pem` | both CRLs in one file, for nginx `ssl_crl` (I-03) | public |
| `server/` | nginx key and certificate; installed to `TLS_CERT_PATH` / `TLS_KEY_PATH` | nginx only |
| `officers/<user>/` | `<user>.key`, `<user>.crt`, `<user>.p12` | the officer only (hand over the .p12 securely) |

## 3. Commands

```bash
export ROOT_CA_PASSPHRASE=...   # optional; otherwise openssl prompts. Never on the command line.
./scripts/generate_certificates.sh init           # root + intermediate + empty CRLs
./scripts/generate_certificates.sh server         # replaces the TEMPORARY self-signed nginx pair
docker compose restart nginx
./scripts/check_tls.sh secrets/pki/root_ca.crt    # SEC-10

./scripts/generate_certificates.sh officer officer1          # key + cert + .p12 (P12_PASSWORD or prompt)
docker compose run --rm -T backend python -m app.pki_admin register --username officer1 \
    < secrets/pki/officers/officer1/officer1.crt               # record it; public cert only

./scripts/generate_certificates.sh sign-csr officer2 officer2.csr   # Q2 option: key never leaves the device
./scripts/generate_certificates.sh status
docker compose run --rm backend python -m app.pki_admin status       # what the backend can see
docker compose run --rm backend python -m app.pki_admin refresh-crl  # re-sign the CRL (< 30 days)
./scripts/generate_certificates.sh root-crl                          # re-sign the root CRL (yearly)
```

`register` refuses: a private key in the input, a certificate not issued directly by our
intermediate, a CA certificate, a certificate without `clientAuth`, a non-RSA or < 2048-bit key,
an expired certificate, an unknown or inactive user, a duplicate. It writes the audit action
`certificate_register`.

## 4. Revocation (D14)

`POST /api/certificates/{serial}/revoke {"reason": "key_compromise"}` (admin,
`revoke_certificates`):

1. locks the row; 409 INVALID_STATE if it is already revoked;
2. sets status, `revoked_at`, `revoked_by`, `revocation_reason` and flushes;
3. builds the new intermediate CRL (every revoked row in the table, RFC 5280 reason codes, CRL
   number = previous + 1) and the bundle into temp files. If the CA is not mounted: rollback,
   **503 PKI_NOT_CONFIGURED**, nothing changed;
4. commits, then swaps the CRL files in with an atomic rename, then writes the audit entry.

The database is the source of truth; the CRL is derived from it. The script never revokes, so
the two cannot disagree. Certificates are never deleted.

## 5. `pki.is_valid(db, serial) -> bool`

True only if the serial is well-formed, the row exists, `status == 'active'`,
`not_before <= now < not_after`, **and** the current intermediate CRL does not list it. The CRL
check fails closed: a CRL that is unreadable, not signed by our intermediate, or past its
`nextUpdate` makes every certificate invalid. With no CRL file at all (unit tests, PKI not set up
yet) only the database decides. It never raises for bad input.

## 6. Evidence that it works (2026-12-08, throwaway Docker stack)

- `check_tls.sh secrets/pki/root_ca.crt`: 14 of 15 checks PASS, including check 2 (served
  certificate is not self-signed and chains to our root). 5b (DES-CBC3-SHA) is COULD NOT VERIFY
  because stock OpenSSL 3 cannot offer 3DES; see sec10_tls_evidence.md.
- Officer certificate registered, listed by its owner, 404 for another officer, 403 when an
  officer tries to revoke, revoked by admin, second revoke 409.
- After the revoke, `openssl verify -crl_check_all -CRLfile secrets/pki/crl/crl_bundle.pem ...`
  on the officer certificate: `error 23 ... certificate revoked`. The server certificate still
  verifies `OK`. `pki.is_valid` went from True to False.
- A 5.8 MB body to `/api/` reached the backend (its own 422); a 7 MB body got nginx's 413.

## 7. Trade-offs and limits

- **The backend holds the intermediate key** (read-only mount) because D14 makes it regenerate
  the CRL. A backend compromise would let an attacker issue certificates under our intermediate.
  Mitigation: the root stays offline, so the intermediate can be revoked and replaced. The
  alternative (a host-side job signs the CRL) breaks D14's "revoke regenerates the CRL".
- The intermediate key is unencrypted on disk (the backend has to load it unattended); it is
  0600 and lives only in `secrets/`.
- CRL lifetime is 30 days (`PKI_CRL_DAYS`). If nobody revokes anything or runs `refresh-crl` for
  30 days, `is_valid` (and nginx, once mTLS is on) refuses every officer certificate.
- The server certificate is not in the certificates table, so it cannot be revoked over the API.
  Re-issue it with `generate_certificates.sh server --force`.
- No OCSP; the CRL is the only revocation channel (enough for a lab).
- nginx still blanks `X-SSL-Client-Verify` / `X-SSL-Client-S-DN`. They are switched on only with
  `ssl_verify_client` + `ssl_client_certificate ca_chain.crt` + `ssl_crl crl_bundle.pem` in I-03.

## 8. Open questions

- **Q6**: capability for `POST /certificates` (issue) and `POST /auth/cert-login`. Not built.
- **Q2**: where officer private keys live. `officer` generates the key on the CA machine and
  hands over a .p12 (simplest for the lab); `sign-csr` supports keys generated on the officer's
  device (matches D7). The team should pick one for the report.
- I-03 (mTLS, cert-login, spoofing test, nginx CRL reload on revocation) is the next PKI ticket.
