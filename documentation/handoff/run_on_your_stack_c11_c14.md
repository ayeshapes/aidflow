# What to run on your stack for C11 to C14, and what to send back

Written 2026-12-15 for `main` at merge `2fed6a3`. I cannot run your Docker stack. I ran every script below in my
own sandbox copy of the stack (section F); your run is what counts for the report.
**Send back only what each step asks for. Never send a key, token, password, `.p12` file or `.env` content.**
The scripts never print tokens or passwords; their evidence files are safe to send. All data is synthetic.

## 0. Copy the files in (Git Bash, repo root `/d/aidflow`)

Copy from this package into the repo, keeping the paths:

```
docker-compose.demo.yml
scripts/reset_demo.sh  scripts/sec_live_common.sh  scripts/sec04_live.sh  scripts/sec05_live.sh
scripts/sec06_live.sh  scripts/sec09_crl_check.sh  scripts/test_forged_headers.sh
```

Then:
```bash
chmod +x scripts/*.sh
bash -n scripts/reset_demo.sh scripts/sec_live_common.sh scripts/sec0*_live.sh scripts/sec09_crl_check.sh scripts/test_forged_headers.sh && echo syntax-ok
```
`.gitattributes` already forces LF for `*.sh`. If Git Bash prints `$'\r': command not found`, the files got
CRLF endings on the way in: run `sed -i 's/\r$//' scripts/*.sh docker-compose.demo.yml`.

Send: `syntax-ok` (or the error).

## A. C11: reset the demo stack and time it

```bash
time ./scripts/reset_demo.sh
```
It asks `Type 'yes'`, then ONE demo password twice (12+ characters). That password becomes the password of
`admin1`, `warehouse1`, `field1` and `auditor1` in the DEMO database only. `time` gives the wall-clock figure
"from zero" (plan P10-01, target under ten minutes); the script's own `Elapsed:` line starts after the
password prompt.

Before and after, check that the real volumes are untouched:
```bash
docker volume ls --format '{{.Name}}' | grep aidflow_      # run before AND after
```

Send:
1. the `Elapsed:` line and the `real` line from `time`;
2. every line that starts with `==>` or `ERROR`, plus the lines under "Loading officer certificates";
3. the two `docker volume ls` outputs (names only).

What the script assumes (check these; tell me any that are wrong):
- `.env` exists and is the same file the real stack uses. The demo database is a NEW volume, so Postgres
  initialises it with the same `POSTGRES_USER`/`POSTGRES_PASSWORD`/`POSTGRES_DB`, and `./scripts/dev.sh migrate`
  sets the `aidflow_app` password from `APP_DATABASE_URL` (`backend/app/db_role.py`). If `APP_DATABASE_URL`
  is not set, `db_role` says so and the app keeps using the owner role.
- The demo uses the same Compose project, so it REPLACES the running containers (ports 80/443 can only be
  used once). Back to your real data: `unset COMPOSE_FILE COMPOSE_PATH_SEPARATOR; ./scripts/dev.sh up`.
- Only the three demo volumes (`aidflow_demo_pgdata`, `aidflow_demo_receipts`, `aidflow_demo_backups`) are
  deleted, by name. Before deleting, the script checks that `docker compose config` names the demo volumes and
  no real one, and stops otherwise.
- The demo backend gets its own CRL folder, `secrets/pki_demo/crl` (in `docker-compose.demo.yml`). Without it, a
  revocation in the demo would rewrite your real `secrets/pki/crl/intermediate.crl.pem` from the demo
  database, because the backend rebuilds the CRL from its own `certificates` table
  (`backend/app/services/pki.py`, `build_intermediate_crl`). nginx does not mount the CRL, so it is unaffected.
- "Create the admin" is `python -m app.create_admin admin1`; `python -m app.seed --demo-data` then finds
  `admin1` and creates the other three (`backend/app/seed.py`, `SEED_USERS`). The password goes to both on
  stdin (two lines: password, repeat). Python then prints a `GetPassWarning`, which the script hides. This
  piping worked in my sandbox (Linux); not verified in Git Bash on Windows.
- "Load certificates" = `python -m app.pki_admin register` for every `secrets/pki/officers/<user>/<user>.crt`
  whose user exists in the demo database (normally only `field1`), then `pki_admin refresh-crl`. It issues no new
  certificate and does not touch any key file. Throwaway officers from earlier SEC-09 runs show
  "No active user with that username"; that is expected.
- If `field1`'s certificate is revoked in your REAL database, it is still registered as active in the demo
  (the demo database starts empty). Not verified which certificates are revoked on your stack.
- Signing as `field1` in the demo needs `secrets/pki/officers/field1/field1.enc.key`, which is encrypted under
  field1's login password when it was protected (`backend/app/officer_keys.py`). If the demo password differs
  from that password, signing answers an error until you re-run `python -m app.officer_keys protect` (see its
  docstring). Not verified on your stack.
- `--build` rebuilds the images, so the first reset can take longer than later ones.

## B. C12: SEC-04, SEC-05, SEC-06 on the demo stack

```bash
export COMPOSE_PATH_SEPARATOR=":" COMPOSE_FILE="docker-compose.yml:docker-compose.demo.yml"
./scripts/sec04_live.sh; echo "exit code: $?"
./scripts/sec05_live.sh; echo "exit code: $?"
./scripts/sec06_live.sh; echo "exit code: $?"
```
Each script asks for the passwords it needs (`Enter` reuses the previous one), writes
`documentation/evidence/SEC-0N/live_<UTC time>.txt`, prints expected and actual values for every check, and ends
with `RESULT SEC-0N: N passed, M failed -> PASS/FAIL`. On a database that is not `aidflow_demo_pgdata` it asks
before it adds any rows (add `--yes` to skip the question). Tampering is done as the database OWNER
(`POSTGRES_USER`, psql inside the db container); each output file says so and names the role.

What each one restores:
- SEC-04 tampers with nothing. It creates a throwaway field officer `sec04-f2-<time>` and deactivates it at the end.
- SEC-05 saves `phone_enc`, flips one bit of the first ciphertext byte, and always puts the saved token back,
  also if the script stops early (exit trap). It then checks that the stored token equals the saved one.
- SEC-06 keeps a byte-exact copy of the stored receipt inside the backend container, changes `10.00` to
  `99.00`, and always copies it back (exit trap). It then checks that the file's SHA-256 equals the upload hash.
- Rows they create (beneficiaries, supplier, purchase, receipt, throwaway users) stay, because AidFlow has no
  hard deletes. That is why the demo stack is the place to run them.

For SEC-04 the plan also asks for a psql screenshot. Take it with:
```bash
docker compose exec db sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -c "SELECT id, full_name_enc, phone_enc FROM beneficiaries ORDER BY id DESC LIMIT 3;"'
```

Send: the three `RESULT` lines and exit codes. If any check FAILs, send that whole `live_*.txt` file.

## C. C13: SEC-09

```bash
./scripts/sec09_crl_check.sh; echo "exit code: $?"
```
It creates `sec09-<time>`, issues it a certificate, verifies it with `openssl verify -crl_check` (expect OK),
revokes it through the API, checks that the CRL Number went up and lists the serial, verifies again (expect
`certificate revoked`), and checks that `field1`'s rows and openssl result did not change. `field1` is only read.
At the end it deactivates the throwaway user and deletes its private key and `.p12`.

Send: the last 3 lines (`RESULT`, `SEC-09: PASS/FAIL`, exit code) and the contents of
`documentation/evidence/SEC-09/<time>/verify_before.txt` and `verify_after.txt` (public data only).
Then paste `documentation/testing_report_SEC-09_section.md` over the "SEC-09: not defined" section of
`testing_report.md` and fill in date, tester and log lines, or send me the output and I will.

## D. C14: forged headers

```bash
./scripts/test_forged_headers.sh; echo "exit code: $?"
```
Part D starts two throwaway containers (`python:3.11-slim`, `nginx:1.27-alpine`, both already used by the
stack) on a private network and removes them. Skip it with `--no-replay` if Docker Desktop cannot mount
`secrets/.hdrtest_*` (the script needs drive D: shared, as in AGENTS.md section 2).

Send: the `RESULT` line and exit code. If anything FAILs, the whole
`documentation/evidence/forged_headers/live_<time>.txt`. My answer to "are the headers really blanked" is in
[forged_headers_check.md](forged_headers_check.md).

## E. Back to your real data

```bash
unset COMPOSE_FILE COMPOSE_PATH_SEPARATOR
./scripts/dev.sh up
docker volume ls --format '{{.Name}}' | grep aidflow_
```

## F. My sandbox run (reference only, not your stack)

2026-12-15, my cloud sandbox, a copy of `main` at `2fed6a3`: Docker 29.9.3, Compose v2.32.4, postgres:16,
nginx:1.27-alpine, OpenSSL 3.0.13, CA made with `generate_certificates.sh init` + `server` + `officer field1`.
Two sandbox-only differences, because the sandbox cannot reach the Debian, PostgreSQL apt or npm mirrors: the
backend image was `python:3.11-slim` + `requirements.txt` without `postgresql-client-16` (only backups need
it), and the frontend was a static placeholder server. A third compose file selected those images; it is not
part of this package.

| Script | Result in the sandbox |
|---|---|
| `reset_demo.sh` | completed; `Elapsed: 0 min 44 s` (images already built, placeholder frontend, so not comparable to your machine). Before/after: the real volumes kept their creation time and `secrets/pki/crl/*.pem` kept the same MD5 |
| `sec04_live.sh` | `RESULT SEC-04: 11 passed, 0 failed -> PASS` |
| `sec05_live.sh` | `RESULT SEC-05: 11 passed, 0 failed -> PASS`; also tested an interrupt right after the tamper: the exit trap put the token back |
| `sec06_live.sh` | `RESULT SEC-06: 15 passed, 0 failed -> PASS`; also tested an interrupt right after the file change: the exit trap put the file back and `verify_receipts` reported every receipt OK |
| `sec09_crl_check.sh` | `RESULT SEC-09: 10 passed, 0 failed -> PASS` (CRL Number 4097 -> 4098, `error 23 ... certificate revoked`) |
| `test_forged_headers.sh` | `RESULT forged headers: 16 passed, 0 failed -> PASS` |

Also seen: run against the NON-demo volume, each live script stopped at its "Type 'yes'" question.
The full sandbox outputs are in `sandbox_runs/` in this package. Do not copy them into
`documentation/evidence/`: they are not from your stack.
