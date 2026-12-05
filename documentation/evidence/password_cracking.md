# Password-cracking comparison lab (LAB-HASH)

Objective: show, by measurement, why AidFlow stores login passwords as salted
bcrypt (cost 12) and not as a fast unsalted digest. We hash the same six
synthetic passwords with MD5, SHA-1, SHA-256 and bcrypt, then attempt to crack
each set with John the Ripper and Hashcat and compare how far each attack gets.

> **Synthetic data only.** Every password in this lab is invented for teaching
> (see `scripts/hash_comparison.py`, `TEST_PASSWORDS`). **No real AidFlow user
> hash is ever used, exported, or attacked.** Do not point these tools at the
> application database, a database dump, or any file under `aidflow_*` volumes.

| Field | Content |
|---|---|
| **ID** | LAB-HASH |
| **Objective** | Compare crackability of MD5, SHA-1, SHA-256 and bcrypt(cost 12) on identical synthetic passwords, weak to strong. |
| **Preconditions** | John the Ripper and/or Hashcat installed. `bcrypt` available for Python. No database access needed. |
| **Result** | **NOT YET RUN** — a team member runs the cracking tools and fills the table below. |
| **Date** | _(fill in on the run)_ |
| **Initialled by** | _(team member initials)_ |

This test id is a new lab exercise defined by the task; it is not one of the
repo's existing SEC/I/A ids. See **Open questions** about giving it a formal id.

## Step 1 — Generate the hash material

Run from the repository root. The output directory defaults to `./hash_lab`,
which is git-ignored (see `.gitignore`); pass another path as the first
argument if you prefer.

```bash
cd backend && . .venv/bin/activate && cd ..   # or any env with bcrypt installed
python scripts/hash_comparison.py ./hash_lab
```

This writes, for the six synthetic passwords:

| File | Contents |
|---|---|
| `hash_lab/hashes_md5.txt` | unsalted MD5, hex, one per line |
| `hash_lab/hashes_sha1.txt` | unsalted SHA-1, hex, one per line |
| `hash_lab/hashes_sha256.txt` | unsalted SHA-256, hex, one per line |
| `hash_lab/hashes_bcrypt.txt` | bcrypt, `$2b$12$...`, one per line |
| `hash_lab/wordlist.txt` | ~1000 common passwords; includes the first four test passwords |

The six passwords, in order (line N of each hash file corresponds to password N):

| # | Password | In wordlist? | Expectation |
|---|---|---|---|
| 1 | `123456` | yes | cracked almost instantly by every fast digest |
| 2 | `password` | yes | cracked almost instantly by every fast digest |
| 3 | `qwerty123` | yes | cracked by dictionary |
| 4 | `letmein2024` | yes | cracked by dictionary |
| 5 | `Tr0ub4dor&3xplod!ng` | no | should resist dictionary; needs brute force |
| 6 | `9f$Kq2!vZx7#Lp4@wR6^mB` | no | should resist both attacks in any reasonable time |

## Step 2 — John the Ripper

Dictionary attack with the generated wordlist. Run each, then `--show` to list
what cracked.

```bash
# MD5 (raw, unsalted)
john --format=raw-md5    --wordlist=hash_lab/wordlist.txt hash_lab/hashes_md5.txt
john --format=raw-md5    --show hash_lab/hashes_md5.txt

# SHA-1 (raw, unsalted)
john --format=raw-sha1   --wordlist=hash_lab/wordlist.txt hash_lab/hashes_sha1.txt
john --format=raw-sha1   --show hash_lab/hashes_sha1.txt

# SHA-256 (raw, unsalted)
john --format=raw-sha256 --wordlist=hash_lab/wordlist.txt hash_lab/hashes_sha256.txt
john --format=raw-sha256 --show hash_lab/hashes_sha256.txt

# bcrypt (salted, cost 12)
john --format=bcrypt     --wordlist=hash_lab/wordlist.txt hash_lab/hashes_bcrypt.txt
john --format=bcrypt     --show hash_lab/hashes_bcrypt.txt
```

Capture the per-format `c/s` (candidates per second) line John prints, and save
the terminal output to `documentation/evidence/LAB-HASH/john_<format>.txt`.

## Step 3 — Hashcat

Same dictionary attack. Hash-mode numbers:

| Algorithm | Hashcat `-m` |
|---|---|
| MD5 | `0` |
| SHA-1 | `100` |
| SHA-256 | `1400` |
| bcrypt | `3200` |

```bash
hashcat -m 0    -a 0 hash_lab/hashes_md5.txt    hash_lab/wordlist.txt
hashcat -m 100  -a 0 hash_lab/hashes_sha1.txt   hash_lab/wordlist.txt
hashcat -m 1400 -a 0 hash_lab/hashes_sha256.txt hash_lab/wordlist.txt
hashcat -m 3200 -a 0 hash_lab/hashes_bcrypt.txt hash_lab/wordlist.txt

# Show cracked results and the recovered plaintext:
hashcat -m 0    hash_lab/hashes_md5.txt    --show
hashcat -m 100  hash_lab/hashes_sha1.txt   --show
hashcat -m 1400 hash_lab/hashes_sha256.txt --show
hashcat -m 3200 hash_lab/hashes_bcrypt.txt --show
```

Capture the `Speed.#*` (H/s) line Hashcat reports, and save the session output
to `documentation/evidence/LAB-HASH/hashcat_<mode>.txt`.

## Results table — NOT YET RUN

Fill one row per (password, algorithm). "Cracked" = the plaintext was recovered;
"Time" = wall-clock to recover it (or how long the attack ran if not cracked);
"H/s" = the tool's reported hashes-per-second (candidates per second) for that
algorithm. **Do not fill with invented numbers; copy from a real run.**

| Password | Algorithm | Cracked? | Time | Hashes/sec |
|---|---|---|---|---|
| `123456` | MD5 | NOT YET RUN | | |
| `123456` | SHA-1 | NOT YET RUN | | |
| `123456` | SHA-256 | NOT YET RUN | | |
| `123456` | bcrypt | NOT YET RUN | | |
| `password` | MD5 | NOT YET RUN | | |
| `password` | SHA-1 | NOT YET RUN | | |
| `password` | SHA-256 | NOT YET RUN | | |
| `password` | bcrypt | NOT YET RUN | | |
| `qwerty123` | MD5 | NOT YET RUN | | |
| `qwerty123` | SHA-1 | NOT YET RUN | | |
| `qwerty123` | SHA-256 | NOT YET RUN | | |
| `qwerty123` | bcrypt | NOT YET RUN | | |
| `letmein2024` | MD5 | NOT YET RUN | | |
| `letmein2024` | SHA-1 | NOT YET RUN | | |
| `letmein2024` | SHA-256 | NOT YET RUN | | |
| `letmein2024` | bcrypt | NOT YET RUN | | |
| `Tr0ub4dor&3xplod!ng` | MD5 | NOT YET RUN | | |
| `Tr0ub4dor&3xplod!ng` | SHA-1 | NOT YET RUN | | |
| `Tr0ub4dor&3xplod!ng` | SHA-256 | NOT YET RUN | | |
| `Tr0ub4dor&3xplod!ng` | bcrypt | NOT YET RUN | | |
| `9f$Kq2!vZx7#Lp4@wR6^mB` | MD5 | NOT YET RUN | | |
| `9f$Kq2!vZx7#Lp4@wR6^mB` | SHA-1 | NOT YET RUN | | |
| `9f$Kq2!vZx7#Lp4@wR6^mB` | SHA-256 | NOT YET RUN | | |
| `9f$Kq2!vZx7#Lp4@wR6^mB` | bcrypt | NOT YET RUN | | |

## Conclusions to confirm after the run

These are the four claims the lab is designed to demonstrate. Mark each
**CONFIRMED** or **NOT CONFIRMED** against your own measured output; do not
mark any as confirmed before running the tools.

1. **Fast digests fall to a dictionary instantly.** The first four passwords
   are cracked against MD5, SHA-1 and SHA-256 in a trivial amount of time,
   because those functions are fast and unsalted. _(confirm: ______)_
2. **bcrypt is orders of magnitude slower to attack.** The reported
   hashes/sec for bcrypt (mode 3200) is dramatically lower than for MD5,
   SHA-1 or SHA-256, so the same dictionary run takes far longer — this is the
   cost-12 work factor doing its job. _(confirm: ______)_
3. **Salting defeats precomputation.** The bcrypt hashes each carry a unique
   salt, so identical passwords produce different hashes and no rainbow-table
   or cross-hash reuse is possible; the fast unsalted digests have none of this
   protection. _(confirm: ______)_
4. **Length and entropy beat the dictionary.** The last two passwords, which
   are not in the wordlist, are not recovered by the dictionary attack against
   any algorithm, showing that password strength matters regardless of the
   hash — but bcrypt additionally protects the weak ones. _(confirm: ______)_

## Evidence to attach

Save the captured tool output under `documentation/evidence/LAB-HASH/` and link
it here after the run, for example:

- `documentation/evidence/LAB-HASH/john_raw-md5.txt`
- `documentation/evidence/LAB-HASH/hashcat_m3200.txt`
