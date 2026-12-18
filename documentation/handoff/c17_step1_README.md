# C17 step 1 (Phase 6): nginx client-certificate verification, CRL, header overwrite

Plan text used: "AidFlow - Remaining Work Detailed Workflow", section 6, Phase 6, first bullet (nginx) plus
"Mount chain and CRL into the container". Builds on C15/C16 (`aidflow_main_c15_c16.zip`).

## Files changed
- `nginx/aidflow.conf`: `ssl_client_certificate /etc/nginx/pki/ca_chain.crt`, `ssl_verify_client optional`,
  `ssl_verify_depth 2`, `ssl_crl /etc/nginx/pki/crl/crl_bundle.pem` in the 443 server.
- `nginx/snippets/proxy_common.conf`: the two blanking lines replaced by
  `X-SSL-Client-Verify $ssl_client_verify`, `X-SSL-Client-S-DN $ssl_client_s_dn`, `X-SSL-Client-Serial $ssl_client_serial`.
- `docker-compose.yml`: nginx gets `./secrets/pki/ca_chain.crt` and the folder `./secrets/pki/crl`, both read-only,
  `create_host_path: false`. No key is mounted into nginx.
- `scripts/test_a05_config.sh`: section 6 now checks the overwrite (and that no X-SSL header is copied from
  `$http_*`); new section 6b checks the mTLS directives and read-only public mounts.
- Docs: `documentation/pki.md` (section 7 rewritten, intro and section 8 lines), `AGENTS.md` (sections 7, 13).

The backend is unchanged in this step: nothing reads the headers yet (that is step 2, cert-login).

## Tests / commands I ran (cloud, not your stack)
See `lab_run_cloud.txt`. Summary: forged headers without a certificate reach the upstream as `NONE`; a valid
officer certificate gives `SUCCESS` + DN + serial; another CA's certificate and a revoked one get 400; a
revoked certificate keeps working until `nginx -s reload`. `test_a05_config.sh`: all new checks pass.
`check_no_private_keys.sh .`: OK. No Python/JS code changed, so the pytest/vitest results from C15/C16 stand
(1618 passed, 4 skipped; 233 passed).

## What you need to run (Git Bash, /d/aidflow, after copying files/aidflow/ over your checkout)
1. `bash scripts/test_a05_config.sh`  -> send the FAIL lines, if any.
2. `ls secrets/pki/ca_chain.crt secrets/pki/crl/crl_bundle.pem`  (both must exist; made by `generate_certificates.sh init`)
3. `docker compose up -d --force-recreate nginx && docker compose exec nginx nginx -t`  -> send the output.
4. No certificate, forged header (must still work normally; the backend ignores the header in this step):
   `curl -s -o /dev/null -w "%{http_code}\n" --cacert secrets/pki/root_ca.crt -H "X-SSL-Client-Verify: SUCCESS" https://127.0.0.1/api/health`  -> expect 200
5. A certificate from a different CA must be refused by nginx:
   ```
   mkdir -p /tmp/evil && cd /tmp/evil
   openssl req -x509 -newkey rsa:2048 -nodes -keyout ca.key -out ca.crt -days 2 -subj "//CN=evil-ca"
   openssl req -newkey rsa:2048 -nodes -keyout c.key -out c.csr -subj "//CN=admin1"
   openssl x509 -req -in c.csr -CA ca.crt -CAkey ca.key -CAcreateserial -out c.crt -days 2
   cd /d/aidflow
   curl -s -w " %{http_code}\n" --cacert secrets/pki/root_ca.crt --cert /tmp/evil/c.crt --key /tmp/evil/c.key https://127.0.0.1/api/health
   ```
   -> expect `The SSL certificate error ... 400`. (`//CN=` is the Git Bash form; it is a throw-away key, delete /tmp/evil after.)
6. If an officer's plain key still exists at `secrets/pki/officers/<user>/<user>.key` (not verified: signing.md
   says keys are protected into `.enc.key`), the same curl with `--cert secrets/pki/officers/<user>/<user>.crt
   --key secrets/pki/officers/<user>/<user>.key` should give 200. If curl complains about the certificate
   format on Windows, tell me the message.
7. Open https://127.0.0.1 in the browser: the site must still load and password login must still work.

## What this step assumes
- `generate_certificates.sh init` has been run (AGENTS.md section 7 says the CA was created 2026-12-12).
  With only the TEMPORARY self-signed certificate, nginx will not start now (the ca_chain mount is required).
- nginx 1.27-alpine behaves like the 1.24 used in the lab run (not verified on 1.27).

## Open questions
1. The task message said `/auth/cert`; the plan says `POST /auth/cert-login` (and api_contracts.md uses
   `cert_login`). Step 2 will use `/auth/cert-login` unless you say otherwise.
2. A browser that holds a revoked certificate gets 400 on every page until it stops offering it. Acceptable for
   the demo, or should a revoked certificate instead fall back to password login (`ssl_verify_client
   optional_no_ca` + backend check)? The plan says `optional`, so that is what is built.
