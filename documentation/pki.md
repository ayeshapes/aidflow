# AidFlow PKI (tickets W-01, W-03, A-05 finish)

Owner: PKI stream (Warisha). Updated 2026-12-15 against `main` at merge `2fed6a3`.
Status: CA script, certificate registration, list/get/revoke API, CRL regeneration and the
backend revocation check are built and tested in-process; revocation was also shown on the live
stack on 2026-12-12 (`documentation/evidence/SEC-07/revoke_*.png`). **nginx does not verify client
certificates** (section 7); mTLS and certificate login are ticket I-03 and are not built.

Every statement below names the file it was read from. "Not verified" means neither the code nor a
file in `documentation/evidence/` shows it.

## 1. Hierarchy

```
AidFlow Root CA                RSA 4096, 10 years, key AES-256 encrypted, offline
  └─ AidFlow Intermediate CA   RSA 3072, 5 years, pathlen:0, issues everything below
       ├─ server (CN=localhost) EC P-256, 1 year, serverAuth, SAN localhost/127.0.0.1/::1  → nginx (SEC-10)
       └─ officer (CN=<username>) RSA 3072, 1 year, clientAuth, digitalSignature + nonRepudiation
                                → acknowledgment signatures (RSA-PSS, D4/D7); mTLS (I-03) not built
```

Source: `scripts/generate_certificates.sh` (`cmd_init`, `cmd_server`, `cmd_officer`, the
`v3_*` sections of `write_ca_config`, and the `*_DAYS` defaults: `ROOT_DAYS=3650`,
`INT_DAYS=1825`, `SERVER_DAYS=365`, `OFFICER_DAYS=365`, `ROOT_CRL_DAYS=365`, `INT_CRL_DAYS=30`).

Why two tiers: the root key signs only the intermediate and the root CRL, so it can stay
encrypted and unused. The intermediate must be online because the backend signs CRLs with it
(section 4). If the intermediate is compromised, the root revokes it and issues a new one; officer
certificates are re-issued and every client's trust in the root stays.

Every certificate gets a random 128-bit serial (`next_serial` in the script). Officer keys are RSA
because acknowledgments are signed with RSA-PSS using the certificate key (D4;
`pki.parse_client_certificate` refuses a non-RSA or < 2048-bit key).

## 2. Where the files are

All under `secrets/pki/` (git-ignored, `secrets/README.md`; `scripts/check_no_private_keys.sh` fails on
any key outside `secrets/`).

| Path | What | Who may see it | Mounted into |
|---|---|---|---|
| `root_ca.crt` | root certificate (public); the CA file for `check_tls.sh` and clients | anyone | nothing |
| `ca_chain.crt` | intermediate + root (public) | anyone | nothing |
| `root/ca.key` | root key, passphrase-encrypted, plus the root's openssl database | PKI owner only | never mounted |
| `intermediate/ca.key`, `ca.crt` | issuing CA; the key is **not** encrypted (the backend loads it unattended) | PKI owner, backend | backend, read-only, `/run/pki/intermediate` |
| `crl/root.crl.pem` | root CRL, signed by the root (365 days) | public | backend, `/run/pki/crl` |
| `crl/intermediate.crl.pem` | intermediate CRL, signed by the intermediate (30 days) | public; rewritten by the backend | backend, `/run/pki/crl` (writable) |
| `crl/crl_bundle.pem` | intermediate + root CRL in one file, meant for nginx `ssl_crl` once I-03 exists | public | backend only (nginx does **not** mount it) |
| `server/` | nginx key, leaf and full chain; copied to `TLS_CERT_PATH` / `TLS_KEY_PATH` | nginx only | nginx gets only the two copied files |
| `officers/<user>/` | `<user>.key`, `<user>.crt`, `<user>.p12`, and `<user>.enc.key` after `officer_keys protect` | the officer; the backend for `.enc.key` | backend, read-only, `/run/pki/officers` (whole folder) |

Mounts: `docker-compose.yml` (backend `volumes:` and the two nginx `type: bind` entries). The backend
reads the paths from `PKI_ISSUER_CERT_PATH`, `PKI_ISSUER_KEY_PATH`, `PKI_CRL_DIR` (set in
`docker-compose.yml`) and `officer_key_dir` (default `/run/pki/officers`, `backend/app/core/config.py`).
Because the whole `officers/` folder is mounted, the plaintext `<user>.key` is also visible to the
backend if it was not removed (`documentation/signing.md`, "Setting up an officer").

## 3. Reproducing the PKI from a clean machine

Prerequisites: Docker Desktop with Compose v2, Git, and **OpenSSL 3.x** on the host
(`generate_certificates.sh` stops with "OpenSSL 3.x required" otherwise). On Windows use Git Bash
from the repository folder (AGENTS.md section 2). Use only synthetic users.

```bash
# 0. Repository and environment (README.md "First-time setup")
chmod +x scripts/*.sh
cp .env.example .env                 # fill every CHANGE_ME; never commit .env

# 1. CA: root + intermediate + empty CRLs. Asks for a NEW root passphrase (keep it off this machine).
#    Git Bash: pass it through the environment for this one command (AGENTS.md section 2).
read -rs ROOT_CA_PASSPHRASE; export ROOT_CA_PASSPHRASE
./scripts/generate_certificates.sh init
unset ROOT_CA_PASSPHRASE

# 2. nginx server certificate (replaces a TEMPORARY self-signed pair; --force replaces a CA-issued one)
./scripts/generate_certificates.sh server

# 3. Stack, migrations, users
./scripts/dev.sh up                  # https://127.0.0.1 on Windows (AGENTS.md section 2)
./scripts/dev.sh migrate             # migrations as the database owner, then app.db_role
docker compose run --rm backend python -m app.seed     # admin1, warehouse1, field1, auditor1 (one hidden password)

# 4. Check what the backend can see (expects the intermediate cert, key and three CRL files)
docker compose run --rm backend python -m app.pki_admin status

# 5. SEC-10 against the CA-issued server certificate
./scripts/check_tls.sh secrets/pki/root_ca.crt 127.0.0.1
```

If `dev.sh up` ran before `init`, Docker may have created `secrets/pki/...` as root; the script then
stops with "is not writable". Fix: `sudo chown -R $USER secrets/pki` and run `init` again
(`cmd_init` in the script).

### 3.1 Issuing an officer certificate

```bash
# a) key + certificate + .p12, signed by the INTERMEDIATE (no root passphrase needed;
#    the script asks for a .p12 export password unless P12_PASSWORD is set)
./scripts/generate_certificates.sh officer field1

# b) record the PUBLIC certificate in the database (stdin), so the API and pki.is_valid know it
docker compose run --rm -T backend python -m app.pki_admin register --username field1 \
    < secrets/pki/officers/field1/field1.crt

# c) for signing only: protect the private key under field1's CURRENT login password
read -rs OFFICER_PASSWORD; export OFFICER_PASSWORD
docker compose run --rm -T -e OFFICER_PASSWORD backend python -m app.officer_keys protect --username field1 \
    < secrets/pki/officers/field1/field1.key > secrets/pki/officers/field1/field1.enc.key
unset OFFICER_PASSWORD
docker compose up -d backend
```

Sources: `cmd_officer` and `print_officer_next` in `scripts/generate_certificates.sh`;
`backend/app/pki_admin.py` (`register`); `backend/app/officer_keys.py`. `register` refuses: input over
64 KiB, a private key in the input, a certificate not issued directly by our intermediate, a CA
certificate, no `clientAuth`, a non-RSA or < 2048-bit key, an expired certificate, a certificate without
a CN (`pki.parse_client_certificate`), an unknown or inactive user (`pki_admin._register`) and a
duplicate serial or fingerprint (`services/certificates.register_certificate`, 409 DUPLICATE). It writes
the audit action `certificate_register` with `actor_id` null and `details.via = "pki_admin"`. It
accepts a non-field user and only prints a note.

`sign-csr <username> <file.csr>` issues a certificate for a key that never leaves the officer's device.
It is kept in the script, but the decided design is the server-held key (Q2, D7 in api_contracts.md),
and the server cannot sign with a key it does not hold.

Re-issuing: `officer` refuses while `officers/<user>/<user>.crt` exists. Revoke the old certificate
through the API (section 4), delete that folder, then run 3.1 again.

There is no `POST /certificates`: issuing over the API was decided against (api_contracts.md,
"Plan questions decided", Q6 certificate issue).

## 4. Revocation and CRL regeneration (D14)

`POST /api/certificates/{serial}/revoke` with `{"reason": "<reason>"}`, capability
`revoke_certificates` (admin only, `backend/app/core/permissions.py`). Reasons are an allow-list:
`unspecified`, `key_compromise`, `affiliation_changed`, `superseded`, `cessation_of_operation`
(`REVOCATION_REASONS` in `backend/app/services/pki.py`). The Certificates page offers the same action to
an admin (`frontend/src/pages/Certificates.jsx`, `canRevoke`).

What happens (`services/certificates.revoke_certificate`):

1. the row is read with `SELECT ... FOR UPDATE`; 404 CERTIFICATE_NOT_FOUND if unknown or malformed,
   409 INVALID_STATE if already revoked;
2. `status`, `revoked_at`, `revoked_by`, `revocation_reason` are set and flushed (not committed);
3. `pki.prepare_crl` builds a new intermediate CRL from **every** revoked row in the table (RFC 5280 reason
   codes; `unspecified` is written without a reason extension; CRL number = previous + 1) and the bundle,
   into temp files. If the CA or the CRL folder is not mounted: rollback and **503 PKI_NOT_CONFIGURED**,
   nothing changed;
4. commit, then the temp files replace the CRL files with `os.replace` (atomic rename);
5. the router writes the audit entry `certificate_revoke` with `{reason, user_id}`
   (`backend/app/api/certificates.py`).

The database is the source of truth and the CRL is derived from it. The script never revokes anything
and its own openssl `index.txt` is not updated by a revocation, so `openssl ca` would never produce a
CRL that disagrees with the database: only the backend writes `intermediate.crl.pem` after `init`.
Certificates are never deleted (`test_no_delete_route`, `test_service_has_no_delete` in
`backend/app/tests/test_certificates.py`).

Check a revocation from the host:

```bash
openssl crl -in secrets/pki/crl/intermediate.crl.pem -noout -text | grep -A3 "Serial Number"
openssl verify -crl_check_all -CAfile secrets/pki/ca_chain.crt \
    -CRLfile secrets/pki/crl/crl_bundle.pem secrets/pki/officers/field1/field1.crt
# expected after a revoke: "error 23 ... certificate revoked"
```

The `error 23` result is reported for the 2026-12-08 throwaway stack in `CHANGES_warisha_pki.md`; no
output file for it is in `documentation/evidence/` (not verified from evidence).

## 5. CRL expiry: 30 days, and how to refresh it

| CRL | Lifetime | Set by | Refreshed by |
|---|---|---|---|
| intermediate | 30 days | `INT_CRL_DAYS=30` at `init`; afterwards `settings.pki_crl_days = 30` (`backend/app/core/config.py`, env `PKI_CRL_DAYS`, not set in `docker-compose.yml`, so the default applies) | every revoke, or `pki_admin refresh-crl` |
| root | 365 days | `ROOT_CRL_DAYS=365` | `./scripts/generate_certificates.sh root-crl` (needs the root passphrase) |

**After `nextUpdate` has passed, `pki.is_valid` returns False for every certificate** (`_crl_allows`
in `services/pki.py`: "CRL has expired; run: python -m app.pki_admin refresh-crl" in the backend log).
Effect: signing and corrections answer 422 CERTIFICATE_INVALID, and `POST /acknowledgments/{id}/verify`
reports `certificate_status: "revoked"` for a certificate that is not revoked, because
`certificate_status` maps any `is_valid` failure to `revoked` (`services/acknowledgments.py`). Tested by
`test_expired_crl_fails_closed` (`backend/app/tests/test_pki.py`).

Check the date, then refresh (no passphrase needed; the intermediate key is mounted):

```bash
./scripts/generate_certificates.sh status            # prints nextUpdate of both CRLs
docker compose run --rm backend python -m app.pki_admin refresh-crl
#   -> "CRL re-signed in /run/pki/crl (valid 30 days)."
./scripts/generate_certificates.sh status            # nextUpdate moved 30 days ahead
```

`refresh-crl` rebuilds the CRL from the database (`pki.regenerate_crl`) and writes **no** audit entry
(`pki_admin._refresh`). Run it before every demo day if the last revoke or refresh is close to 30 days
old. AGENTS.md section 7 records nextUpdate 2027-01-11 for the CRL on the dev laptop; that file is not in
the repository (not verified here).

## 6. How the backend enforces revocation

`pki.is_valid(db, serial) -> bool` (`backend/app/services/pki.py`) is True only if the serial is
well-formed, the row exists, `status == 'active'`, `not_before <= now < not_after`, **and** the current
intermediate CRL does not list it. The CRL check fails closed: a CRL that is unreadable, not issued and
signed by our intermediate, or past its `nextUpdate` makes every certificate invalid. With no CRL file at
all (unit tests, PKI not set up) only the database decides. It never raises for bad input.

Where it is called (`backend/app/services/acknowledgments.py`):

| Caller | What a revoked certificate causes |
|---|---|
| `signing_certificate` (used by `POST /distributions/{id}/sign` and `POST /distributions/{id}/corrections`) | the officer's newest certificate that passes `is_valid` is used; none: **422 CERTIFICATE_INVALID**, nothing signed |
| `certificate_status` (used by `POST /acknowledgments/{id}/verify`) | `certificate_status: "revoked"`; `signature_valid` stays true (the mathematics is fine, the key is no longer trusted); the `acknowledgment_verify` entry has `outcome=failure` (`documentation/signing.md`) |

Not affected by revocation: login and every other route. Officers log in with username and password and
a JWT (`backend/app/api/auth.py`); no route reads a client certificate, and there is no certificate login.

Evidence:

- In-process: `test_revoked_in_database_is_not_valid`, `test_serial_listed_in_crl_is_not_valid_even_if_database_says_active`,
  `test_crl_signed_by_another_key_fails_closed`, `test_expired_crl_fails_closed`, `test_garbage_crl_fails_closed`,
  `test_regenerated_crl_lists_revoked_serials_with_reason`, `test_crl_number_increases` (`test_pki.py`);
  `test_revoke_updates_row_crl_and_is_valid`, `test_revoke_twice_is_409`, `test_revoke_without_ca_is_503_and_changes_nothing`
  (`test_certificates.py`). No saved pytest output for these two files is in `documentation/evidence/`.
- Live stack, 2026-12-12: `documentation/evidence/SEC-07/revoke_01_api_200.png` (admin revokes a synthetic
  officer's certificate with `key_compromise`, HTTP 200, `status: "revoked"`),
  `revoke_02_sign_refused.png` (signing then answers 422 CERTIFICATE_INVALID),
  `revoke_03_verify_revoked.png` (verify shows "Officer certificate is revoked" while the signature and the
  record still match).

## 7. Does nginx verify client certificates? **No.**

- `nginx/aidflow.conf` has no `ssl_verify_client`, `ssl_client_certificate` or `ssl_crl` directive.
- `docker-compose.yml` mounts only the server certificate and key into nginx; neither `ca_chain.crt` nor
  `crl/crl_bundle.pem` is mounted.
- `nginx/snippets/proxy_common.conf` sets `X-SSL-Client-Verify ""` and `X-SSL-Client-S-DN ""`, which strips
  any value a client sends, so the backend can never be told a certificate was verified.

What nginx does verify is the other direction: it presents the CA-issued server certificate (SEC-10,
`documentation/evidence/sec10/summary.txt`, 14 passed and 1 not verifiable, 2026-12-12). Officer certificates
are used only for acknowledgment signatures (section 6). Switching mTLS on is ticket I-03: add
`ssl_verify_client`, `ssl_client_certificate ca_chain.crt` and `ssl_crl crl_bundle.pem`, mount both files,
replace the two blanking lines with `$ssl_client_verify` / `$ssl_client_s_dn`, add a certificate-login route,
and make nginx reload after each revocation. None of this is built.

## 8. Trade-offs and limits

- **The backend holds the intermediate key** (read-only mount) because D14 makes it regenerate the CRL. A
  backend compromise would let an attacker issue certificates under our intermediate. Mitigation: the root
  stays offline, so the intermediate can be revoked and replaced. The alternative (a host-side job signs the
  CRL) breaks D14's "revoke regenerates the CRL".
- The intermediate key is unencrypted on disk; the script writes it with `umask 077`. It lives only in `secrets/`.
- CRL lifetime is 30 days (section 5). Nothing refreshes it automatically.
- The server certificate is not in the certificates table, so it cannot be revoked over the API. Re-issue it
  with `generate_certificates.sh server --force`.
- No OCSP; the CRL is the only revocation channel.
- The server holds each officer's private key, encrypted under the officer's login password (D7,
  `documentation/signing.md`).
- No mTLS and no certificate login (section 7).

## 9. Open questions

- Should `pki_admin refresh-crl` write an audit entry like `certificate_register` does? Today it writes none.
- Should `certificate_status` report a stale or unreadable CRL as something other than `revoked`
  (for example `invalid`)? Changing it is a code change, not made here.
- I-03 (mTLS, certificate login, spoofing test, nginx CRL reload) is not built; the report should list it as a
  limitation.
