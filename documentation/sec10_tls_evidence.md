# SEC-10 evidence: trusted TLS connection (ticket A-05)

Goal: show that a client reaches AidFlow over TLS 1.2+, that the server proves its
identity with a certificate chaining to our CA, and that the connection is refused
when it should be.

> The sample output below was captured against a **TEMPORARY self-signed
> certificate** (`scripts/dev_self_signed_cert.sh`). It shows what to look for but is
> **not** SEC-10 evidence. Re-run the commands with the CA-issued certificate and
> attach that output.

## 0. Prepare
`ca.pem` is the **public** certificate of the CA that issued the server certificate:
`secrets/pki/root_ca.crt`, made by `./scripts/generate_certificates.sh init` (never its key).
With the temporary cert, the cert is its own CA: `cp secrets/server.crt ca.pem`.

```bash
./scripts/dev.sh up        # stack running; nginx on https://localhost
```

## 1. curl
```bash
curl -v --cacert ca.pem https://localhost/api/health
```
Look for these lines (sample, trimmed):
```
* CAfile: ca.pem
* SSL connection using TLSv1.3 / TLS_AES_256_GCM_SHA384 / X25519 / id-ecPublicKey
* Server certificate:
*  subject: ... CN=localhost
*  subjectAltName: host "localhost" matched cert's "localhost"
*  issuer: <your CA's name>          (temporary cert: same as subject)
*  SSL certificate verify ok.
< HTTP/1.1 200 OK
< Strict-Transport-Security: max-age=31536000
< X-Content-Type-Options: nosniff
< X-Frame-Options: DENY
< Referrer-Policy: strict-origin-when-cross-origin
< Content-Security-Policy: default-src 'none'; frame-ancestors 'none'
{"status":"ok","db":true}
```

## 2. openssl s_client
The command as requested:
```bash
openssl s_client -connect localhost:443 -showcerts
```
This does not tell openssl which CA to trust, so unless your system already trusts the
CA it ends with `Verify return code: 20 (unable to get local issuer certificate)`
(self-signed: `18`). That is expected, not a TLS fault. For the evidence run, add the CA
and make verification mandatory:
```bash
openssl s_client -connect localhost:443 -servername localhost -showcerts \
  -CAfile ca.pem -verify_hostname localhost -verify_return_error </dev/null
```
Sample (trimmed):
```
Certificate chain
 0 s:O = ..., CN = localhost
   i:<issuer>
   a:PKEY: id-ecPublicKey, 256 (bit); sigalg: ecdsa-with-SHA256
   v:NotBefore: ...; NotAfter: ...
Verified peername: localhost
New, TLSv1.3, Cipher is TLS_AES_256_GCM_SHA384
Verification: OK
Verify return code: 0 (ok)
```

## 3. What proves a trusted TLS connection
All of these, together:

| Evidence | Shows |
|---|---|
| `SSL certificate verify ok` (curl) / `Verify return code: 0 (ok)` and `Verification: OK` (openssl) | The certificate chain validates up to the CA in `ca.pem`: signature, validity dates and key usage all checked. This is what "trusted" means. |
| `subjectAltName: host "localhost" matched` / `Verified peername: localhost` | The certificate is for the host we asked for, so a valid certificate for some other site cannot be swapped in. |
| `issuer:` / `i:` is **our CA**, not equal to `subject` | It was issued by the project CA. Issuer == subject means self-signed (the temporary cert). |
| `SSL connection using TLSv1.3` (or `TLSv1.2` + an `ECDHE-...-GCM`/`CHACHA20` suite) | Modern protocol with forward secrecy and authenticated encryption. |
| `NotBefore`/`NotAfter` covers today | The certificate is currently valid. |
| Response carries `Strict-Transport-Security` etc. | The response came through nginx with the security headers applied. |

Verification only means something if it can fail. These negative checks (all observed
against the sample setup) complete the evidence:
```bash
curl https://localhost/api/health                  # no --cacert: curl: (60) SSL certificate problem
openssl s_client -connect localhost:443 -CAfile ca.pem -verify_hostname evil.example -verify_return_error
                                                   # verify error: hostname mismatch
openssl s_client -connect localhost:443 -tls1_1 -cipher 'ALL:@SECLEVEL=0'
                                                   # tlsv1 alert protocol version (alert 70)
openssl s_client -connect localhost:443 -tls1_2 -cipher 'AES128-SHA:DES-CBC3-SHA'
                                                   # handshake failure (alert 40): no weak suite
curl -si http://localhost/api/health | head -1     # HTTP/1.1 301 Moved Permanently
curl -sS http://localhost:8000/api/health          # connection refused: backend has no host port
```
(The `-SECLEVEL=0` option only lowers the *client's* own limits so it actually attempts
the old protocol; without it OpenSSL 3 refuses locally and proves nothing about the server.)

## 4. Header spoofing (SEC-10)
`X-SSL-Client-Verify` and `X-SSL-Client-S-DN` are set to `""` on every proxied request,
so nginx never forwards a client-supplied value. Checked against a header-echo upstream
with the temporary setup: a request sending both headers (and a forged `X-Forwarded-For`)
reached the upstream with neither `X-SSL-*` header present and `X-Forwarded-For` replaced
by the real peer address. Same result on `/`, `/api/` and `/api/docs`.

## 5. Swapping in the CA-issued certificate, and `check_tls.sh`
When the CA-issued server certificate is ready (the stack must be running):
```bash
# 1. Create the CA (once) and the nginx certificate. `server` writes leaf + intermediate
#    and the key to TLS_CERT_PATH / TLS_KEY_PATH (default ./secrets/server.crt / .key),
#    replacing the temporary self-signed pair. See documentation/pki.md.
./scripts/generate_certificates.sh init
./scripts/generate_certificates.sh server

# 2. nginx reads the files only at start, so restart it
docker compose restart nginx

# 3. Verify against the PUBLIC root certificate (never its key)
./scripts/check_tls.sh secrets/pki/root_ca.crt      # host defaults to localhost
```
Dry run on a throwaway Docker stack, 2026-12-08 (not the team's evidence run; re-run on your
machine and attach that output): 14 passed, 1 failed. Check 2 PASSED (issuer `CN=AidFlow
Intermediate CA`, chains to the root); 4a TLS 1.2 `ECDHE-ECDSA-AES256-GCM-SHA384`, 4b TLS 1.3
`TLS_AES_256_GCM_SHA384`; 4c/4d/5a refused by the server; 5b COULD NOT VERIFY (stock OpenSSL 3
has no 3DES, see the note below); 6, 7, 8a, 8b PASS.
The script prints PASS/FAIL per check and exits 0 only if every check passed:

| # | Check |
|---|---|
| 1 | certificate and key at `TLS_CERT_PATH` / `TLS_KEY_PATH` have the same public key |
| 1b | *(extra)* the certificate nginx actually serves is the one in that file (catches a forgotten `docker compose restart nginx`) |
| 2 | served certificate is **not** self-signed (issuer != subject) and `openssl verify` chains it to `ca.pem` |
| 3a / 3b | SAN contains the host / certificate is currently valid |
| 4a-4d | TLS 1.2 and 1.3 handshakes succeed; TLS 1.0 and 1.1 are refused |
| 5a / 5b | weak suites `AES128-SHA` and `DES-CBC3-SHA` get a handshake failure |
| 6 | `http://host` answers 301 to https |
| 7 | the backend is not reachable on host port 8000 |
| 8a / 8b | HSTS, X-Content-Type-Options, X-Frame-Options, Referrer-Policy and CSP present on `/` and `/api/health` |

The raw `openssl` / `curl` output of every check, with the exact command, is saved in
`documentation/evidence/sec10/` (`00_...` to `08b_...`, `summary.txt`, and the served public
certificate as `served_leaf.crt`). Attach those to the report. Each run **replaces** the previous
run's files. No private key is ever written there.

Notes
- **A run is SEC-10 evidence only if check 2 passes.** Against the temporary self-signed
  certificate check 2 correctly reports FAIL (`issuer == subject`) and the script says so.
- A check that cannot really be carried out is reported as `FAIL ... COULD NOT VERIFY`, never PASS.
  The usual case is 5b: **stock Ubuntu/Debian OpenSSL builds have no 3DES**, so the client cannot
  even offer `DES-CBC3-SHA` and nothing is sent to the server. For that check run the script with an
  OpenSSL built with `enable-weak-ssl-ciphers`: `OPENSSL=/path/to/that/openssl ./scripts/check_tls.sh ca.pem`.
- Checks 4c, 4d, 5a, 5b offer the old protocol/suite with `-cipher '...:@SECLEVEL=0'` (see section 3:
  that only lowers the *client's* limits). Check 8 uses `curl -k`, because it is about headers
  only; trust is judged by check 2.
- Needs OpenSSL 3.x and curl on the machine running it (not macOS's built-in LibreSSL).
  Optional environment: `TLS_CERT_PATH`, `TLS_KEY_PATH` (also read from `.env`), `HTTPS_PORT`,
  `HTTP_PORT`, `BACKEND_PORT`, `EVIDENCE_DIR`, `OPENSSL`.
- If the host is not `localhost`, check 7 tests port 8000 on **that** host, from wherever you run the script.
- Its tests: `bash scripts/test_check_tls.sh` (throwaway nginx with the real config and fake certificates).
