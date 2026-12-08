# Warisha's stream: CA, certificates, nginx TLS (W-01, W-03, A-05 finish)

Built 2026-12-08 on top of aidflow_updated.zip. No schema change, no new migration.

## What changed

New
- `scripts/generate_certificates.sh`: two-tier CA with `openssl ca`. `init` (root RSA 4096,
  key AES-256 encrypted + intermediate RSA 3072 + empty CRLs), `server` (EC P-256 nginx cert,
  SAN localhost/127.0.0.1/::1, installed to TLS_CERT_PATH/TLS_KEY_PATH, replaces the temporary
  self-signed pair), `officer <user>` (RSA 3072 client cert + .p12), `sign-csr` (key stays on
  the officer's device), `root-crl`, `status`. Random 128-bit serials, keys 0600.
- `scripts/test_generate_certificates.sh`: 36 checks.
- `backend/app/services/pki.py`: `is_valid(db, serial) -> bool` with the frozen signature
  (active, inside validity, not in the CRL; fails closed on a bad or expired CRL), CRL
  generation signed by the intermediate, certificate parsing for registration.
- `backend/app/api/certificates.py`, `schemas/certificate.py`, `services/certificates.py`:
  `GET /api/certificates`, `GET /api/certificates/{serial}`, `POST /api/certificates/{serial}/revoke`
  per api_contracts.md (field: own only, others 404; revoke regenerates the CRL, D14).
- `backend/app/pki_admin.py`: `register` (record an issued officer cert, PEM on stdin),
  `refresh-crl`, `status`.
- Tests: `test_pki.py`, `test_certificates.py`, `pki_helpers.py` (82 tests).
- `documentation/pki.md`: hierarchy, file layout, commands, revocation flow, trade-offs.

Changed
- `nginx/aidflow.conf`: `client_max_body_size 6m;` in `/api/`. Header blanking untouched.
- `docker-compose.yml`: backend gets `./secrets/pki/intermediate` (read-only) and
  `./secrets/pki/crl` (writable) plus three PKI_* env vars. The root CA is never mounted.
- `backend/app/core/config.py`: `pki_issuer_cert_path`, `pki_issuer_key_path`, `pki_crl_dir`,
  `pki_crl_days` (defaults match the compose mounts).
- `backend/requirements.txt`: `cryptography>=42`.
- `backend/app/api/__init__.py`: mounts the certificates router.
- `backend/app/tests/test_permission_sweep.py`: 3 new routes in ROUTE_CAPABILITY.
- `scripts/test_a05_config.sh`: checks the 6m limit and the PKI mounts.
- `.gitignore`: restored `.env`, `secrets/*`, key/cert patterns (the uploaded one had only the
  hash_lab lines, so test_a05 and test_f02 failed).
- `.env.example`: recreated (it was missing; test_f02 needs it). All values CHANGE_ME.
- Docs: README (HTTPS section), AGENTS.md (status, map, limitations), api_contracts.md
  (revoke reasons, 503, register action), sec10_tls_evidence.md, testing_report.md,
  secrets/README.md, evidence/permission_sweep.md (re-generated).
- All scripts are executable again (the zip had lost the bits).

## Test results (this build)
- Backend pytest: 963 passed, 2 skipped (was 881). Permission sweep: 48 routes, 0 mismatches.
- Frontend vitest: 190 passed, 3 skipped (unchanged code).
- Shell: test_a05 36/36, test_f02 25/25, test_check_no_private_keys 5/5,
  test_generate_certificates 36/36, test_check_tls 71 pass (1 skip: no 3DES in OpenSSL).
- `check_no_private_keys.sh`: OK.
- Throwaway Docker stack (postgres + backend + nginx): check_tls.sh 14/15 with the CA-issued
  cert (5b needs a 3DES-capable OpenSSL); register, list, 404 for another officer, 403 officer
  revoke, admin revoke, 409 on repeat; openssl verify with the regenerated CRL bundle says
  "certificate revoked"; 5.8 MB body reaches the backend, 7 MB gets nginx 413.

## Run locally (Docker)
```bash
chmod +x scripts/*.sh
cp .env.example .env                       # only if you have no .env; fill every CHANGE_ME
./scripts/generate_certificates.sh init    # choose and keep the root CA passphrase
./scripts/generate_certificates.sh server  # replaces secrets/server.crt / server.key
./scripts/dev.sh up                        # rebuilds backend (installs cryptography)
./scripts/check_tls.sh secrets/pki/root_ca.crt     # SEC-10 evidence -> documentation/evidence/sec10/
# one certificate per field officer (user must exist first):
./scripts/generate_certificates.sh officer <username>
docker compose run --rm -T backend python -m app.pki_admin register --username <username> \
    < secrets/pki/officers/<username>/<username>.crt
./scripts/dev.sh test
bash scripts/test_generate_certificates.sh && bash scripts/test_a05_config.sh
./scripts/check_no_private_keys.sh
```
If `dev.sh up` ran before `init`, Docker may have created `secrets/pki/...` as root:
`sudo chown -R $USER secrets/pki` and run `init` again.

## Open
- Q6: capability for `POST /certificates` (issue) and `POST /auth/cert-login`. Not built.
- Q2: officer keys generated on the CA machine (`officer`, .p12) or on the device (`sign-csr`).
- I-03: mTLS in nginx, cert-login, spoofing test, CRL reload. Headers stay blanked until then.
- Trade-off to confirm: the backend holds the intermediate CA key (read-only) to sign CRLs (D14).
- CRL is valid 30 days: run `pki_admin refresh-crl` before it lapses or every officer cert fails.
- W-02 (audit chain) and W-04 (backups) are in Developer 3's list but marked unowned in the
  Progress Report. Not started.
- Merge notes for Saleha's parallel work: likely overlaps in `requirements.txt` (both may add
  `cryptography`), `api/__init__.py`, `config.py`, `test_permission_sweep.py` ROUTE_CAPABILITY,
  `.env.example`, AGENTS.md status table. All are additive.
