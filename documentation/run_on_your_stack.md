# What to run on your stack, and what to send back

Written 2026-12-15 for `documentation/cryptography.md` (final version, `main` at merge `2fed6a3`).
I cannot run your Docker stack. Everything marked "not verified" in that document is covered below.
**Send back only what each step asks for. Never send a key, token, password, hash or `.env` content.**
All data is synthetic. Run the optional steps (C, E) on a throwaway stack only.

## A. Baseline test run (safe, in-memory SQLite)

```bash
./scripts/dev.sh test            # README.md: backend pytest + frontend vitest; limitations.md L-41: SQLite
```

Send: the last 5 lines of the backend part (the "N passed ... in X s" line) and the names of any failures.

For comparison, in my own sandbox (not your stack: Python 3.12, `cryptography` 50.0.2, SQLite) these four
files gave **128 passed**: `test_sec07_api.py` (36), `test_sec07_signatures.py` (38), `test_crypto.py` (30),
`test_sec05_tampered_ciphertext.py` (24). That is not a recorded project result and is not written in the
document. Yours is the one to record.

## B. Which scheme does `officer_keys protect` really use? (cryptography.md 5.3, "not verified")

```bash
docker compose run --rm backend python -c "import cryptography; print(cryptography.__version__)"
openssl asn1parse -in secrets/pki/officers/<user>/<user>.enc.key | grep -E "OBJECT|INTEGER"
```

Send: the version line and the output of the second command. The `grep` removes the encrypted bytes, so only
algorithm names and numbers (salt length, iteration count) remain. If the file does not exist yet, say so.

## C. Password changed behind the application's back (cryptography.md 5.4, optional, throwaway stack)

Only the test `test_key_protected_under_an_old_password_is_unavailable` backs point 3 today. To see it live:

1. Sign in as a synthetic field officer whose key is already protected (signing.md, "Setting up an officer") and
   confirm a normal signing works for one distribution.
2. Make a bcrypt hash of a *new* password without printing the password:
   `docker compose run --rm backend python -c "import getpass; from app.core.security import hash_password; print(hash_password(getpass.getpass()))"`
3. Set it by hand: `UPDATE users SET password_hash = '<that hash>' WHERE username = '<officer>';`
4. With a second completed distribution: try to sign with the **new** password, then with the **old** one.

Send only: the HTTP status and `error.code` of each attempt (expected from the code: new password 422
`SIGNING_KEY_UNAVAILABLE`, old password 403 `INVALID_CREDENTIALS`), and whether the `.enc.key` file's modification
time changed. Do not send the hash.

## D. Can the backend see the plaintext officer key? (cryptography.md 5.4, point 5)

```bash
docker compose run --rm backend ls -l /run/pki/officers/<user>/
```

Send: the file names and sizes only. Expected from `docker-compose.yml` (whole folder mounted read-only): every file
in the host folder is listed, including `<user>.key` and `<user>.p12` if they were not removed.

## E. Does `generate_certificates.sh officer` ask for the root CA passphrase? (cryptography.md 5.2.4, step 3, optional)

`documentation/signing.md` says it does; the script's `cmd_officer` signs with the intermediate CA, which has no
passphrase. On a throwaway PKI: `./scripts/generate_certificates.sh officer throwaway1`.

Send: "prompted for the root passphrase: yes / no" (and for a `.p12` password, which the script does ask for unless
`P12_PASSWORD` is set).

## F. Optional: a first dry run of the rotation procedures

Do 5.2.3 (JWT secret) and 5.2.2 (backup key) on a throwaway stack and note anything in the document that did not
work as written. Send the step number and the error text (no secret values). 5.2.1 cannot be run: its re-encryption
step is not built.

## G. After you copy the files into the repository

```bash
git status --short documentation/
git diff --stat documentation/cryptography.md
```

Send both outputs. `documentation/limitations.md` is already in your zip as an untracked file and is identical
to the upload; the copy in `outputs/documentation/` is the same file.
