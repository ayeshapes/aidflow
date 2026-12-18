# What to run on your stack for the 2026-12-15 documentation pass, and what to send back

Written 2026-12-15 for the documentation pass on `main` at merge `2fed6a3` (pki.md, testing_report.md,
risk/, traceability.md, frontend_walkthrough.md). It does not replace
[run_on_your_stack.md](run_on_your_stack.md), which covers `cryptography.md`.
I cannot run your Docker stack. Each step below closes one "not verified" or "PENDING" item.
**Send back only what each step asks for. Never send a key, token, password, `.p12` file, hash or `.env` content.**
All data is synthetic. Run steps marked "throwaway" on a stack you can reset (`./scripts/dev.sh reset-db`).

## A. Baseline test run

```bash
./scripts/dev.sh test                        # scripts/dev.sh line 66: backend pytest + frontend vitest
python scripts/permission_sweep.py           # README.md: writes documentation/evidence/permission_sweep.md
```

Send: the final "N passed" line of each part, the names of any failures, and the PASS/FAIL line of the sweep.

## B. PKI state and CRL expiry (pki.md sections 3 to 5)

```bash
./scripts/generate_certificates.sh status                       # subjects, end dates, CRL nextUpdate
docker compose run --rm backend python -m app.pki_admin status  # what the backend container can see
```

Send: both outputs. They show subjects and dates only, no key material. pki.md section 5 says the
intermediate CRL lasts 30 days (`INT_CRL_DAYS=30`, `settings.pki_crl_days=30`); the `nextUpdate` you send
is what confirms it on your stack.

Then refresh the CRL and check that `nextUpdate` moved:

```bash
docker compose run --rm backend python -m app.pki_admin refresh-crl
./scripts/generate_certificates.sh status
```

Send: the two `nextUpdate` lines (before and after).

## C. Revoked certificate fails an independent OpenSSL check (pki.md section 4, throwaway)

Use the officer you already revoked for the SEC-07 screenshots (`revoke_01..03.png`), or revoke a synthetic one
from the Certificates page. Then:

```bash
openssl verify -crl_check_all -CAfile secrets/pki/ca_chain.crt \
    -CRLfile secrets/pki/crl/crl_bundle.pem secrets/pki/officers/<officer>/<officer>.crt
```

This is the command in pki.md section 4 (`crl_bundle.pem` is written by `write_bundle` in
`scripts/generate_certificates.sh`). If a path does not exist on your machine, send `ls secrets/pki secrets/pki/crl`
instead and I will correct pki.md. Send: the result lines (expected: `error 23 ... certificate revoked`).

## D. nginx does not ask for a client certificate (pki.md section 7)

```bash
openssl s_client -connect localhost:443 -servername localhost </dev/null 2>/dev/null \
  | grep -i "Acceptable client certificate CA names\|No client certificate CA names sent"
```

Send: the line printed. pki.md says "No" because `nginx/aidflow.conf` has no `ssl_verify_client`; the
expected line is `No client certificate CA names sent`.

## E. SEC-04, SEC-05, SEC-06 on the live stack (testing_report.md index: PENDING)

Follow the numbered steps in the SEC-04, SEC-05 and SEC-06 sections of `documentation/testing_report.md`
against `https://localhost`, then fill the "Actual" and "Pass/fail" rows. SEC-05 changes a ciphertext in the
database, so use a throwaway stack. Send: for each test, the status codes you saw, pass or fail, and the
screenshot file names you saved under `documentation/evidence/SEC-0N/`.

## F. SEC-08 tamper on the live stack (throwaway)

The only live evidence is `live_chain_verify.png` (intact chain). To show detection, change one audit row as
the database owner (the app role cannot, see `evidence/P1-07/update_denied.txt`), then:

```bash
docker compose run --rm backend python -m app.verify_audit
echo "exit code: $?"
```

Send: the verifier's summary line and the exit code (audit_chain.md: 1 means tampered). Reset the stack after.

## G. SEC-12 screenshot (testing_report.md, SEC-12 note)

`three_runs.txt` records backup #2 (1398 of 1398 rows) but `timed_restore.png` shows backup #1 (1101 rows,
0.967 s). Either retake the screenshot from a run of backup #2, or tell me which run the screenshot should
stand for:

```bash
./scripts/restore.sh --actor <admin username> latest
```

Send: the new PNG (file name only, you keep the file) and the restore's row-count and time lines.

## H. LAB-HASH (evidence/password_cracking.md: NOT YET RUN)

```bash
python scripts/hash_comparison.py            # writes ./hash_lab/ (git-ignored)
```

Then run the John the Ripper and Hashcat commands listed in `documentation/evidence/password_cracking.md`.
Send: for each hash type, how many of the 6 synthetic passwords were cracked and the time taken. Do not send
the cracked passwords or the hash files.

## I. Risk heatmaps (risk/README.md)

Only needed if you change `documentation/risk/risk_register.csv`:

```bash
python scripts/risk_heatmap.py               # rewrites heatmap_before.png and heatmap_after.png
python -m pytest scripts/test_risk_heatmap.py -q
```

Send: the script's last line and the pytest result line.

## J. Frontend walk-through (frontend_walkthrough.md)

Sign in as each seeded role (`admin1`, `warehouse1`, `field1`, `auditor1`), open every navigation entry, and
fill the "works yes/no" and "mock data seen" columns. Log any problem in the defect log table at the end of
that file. Send: the filled tables.
