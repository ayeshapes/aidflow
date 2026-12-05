#!/usr/bin/env python3
"""Generate hash material for a password-cracking demonstration.

CS-353 teaching lab. This script takes six SYNTHETIC passwords (ranging from
weak to strong) and writes one file per algorithm so that a human can later
run John the Ripper or Hashcat against them and SEE how the choice of hash
function changes how fast a stolen password store can be cracked.

Nothing here touches the AidFlow database or any real user hash. The six
passwords are invented for the lab and are safe to publish. The point of the
exercise is to contrast fast, unsalted digests (MD5, SHA-1, SHA-256) with the
slow, salted bcrypt that AidFlow actually uses for login
(see backend/app/core/security.py, BCRYPT_COST = 12).

Output (into the directory given on the command line, default ./hash_lab):
  hashes_md5.txt     unsalted MD5     hex, one per line
  hashes_sha1.txt    unsalted SHA-1   hex, one per line
  hashes_sha256.txt  unsalted SHA-256 hex, one per line
  hashes_bcrypt.txt  bcrypt, rounds=12 (the real login cost), one per line
  wordlist.txt       ~1000 common passwords, including the first four test
                     passwords, as the dictionary for a dictionary attack

Usage:
    python scripts/hash_comparison.py [OUTPUT_DIR]

The default output directory (./hash_lab) is git-ignored (see .gitignore) so
that generated hash material is never committed.
"""
from __future__ import annotations

import hashlib
import sys
from pathlib import Path

import bcrypt

# bcrypt cost for this lab, kept equal to the application's BCRYPT_COST so the
# demonstration reflects AidFlow's real login hashing. See
# backend/app/core/security.py.
BCRYPT_ROUNDS = 12

DEFAULT_OUTPUT_DIR = "hash_lab"

# Six SYNTHETIC passwords, ordered weak -> strong. None of these is, or has
# ever been, a real AidFlow credential. The first four appear in wordlist.txt
# so a dictionary attack can crack them; the last two do not, so they show
# what resists a dictionary.
TEST_PASSWORDS: list[str] = [
    "123456",               # 1. trivial, top of every leaked-password list
    "password",             # 2. the classic dictionary word
    "qwerty123",            # 3. keyboard pattern + digits
    "letmein2024",          # 4. common phrase + year
    "Tr0ub4dor&3xplod!ng",  # 5. long, mixed case, symbols, not in the wordlist
    "9f$Kq2!vZx7#Lp4@wR6^mB",  # 6. long random-looking, high entropy
]

# The first four test passwords MUST be reachable by a dictionary attack, so
# they are guaranteed members of the wordlist.
GUARANTEED_IN_WORDLIST = TEST_PASSWORDS[:4]


def build_wordlist(target_size: int = 1000) -> list[str]:
    """Return about `target_size` common passwords for a dictionary attack.

    The list starts from a core of genuinely common leaked passwords and is
    then padded with predictable human patterns (word+digit, word+year,
    capitalised word+symbol) until it reaches the target size. The first four
    test passwords are guaranteed to be present.
    """
    # A core of commonly leaked passwords (public, non-sensitive, synthetic use).
    core = [
        "123456", "password", "123456789", "12345678", "12345", "qwerty",
        "1234567", "111111", "1234567890", "123123", "abc123", "1234",
        "password1", "iloveyou", "000000", "qwerty123", "admin", "welcome",
        "monkey", "dragon", "letmein", "football", "sunshine", "princess",
        "login", "starwars", "shadow", "master", "superman", "michael",
        "jennifer", "trustno1", "hello", "freedom", "whatever", "qazwsx",
        "ninja", "azerty", "solo", "passw0rd", "batman", "zaq12wsx",
        "charlie", "aa123456", "donald", "password123", "qwertyuiop",
        "letmein2024", "secret", "summer", "baseball", "soccer", "hockey",
        "killer", "george", "sexy", "andrew", "thomas", "robert", "daniel",
        "hunter", "ranger", "buster", "thomas1", "tigger", "harley",
        "jordan", "jessica", "pepper", "maggie", "ashley", "liverpool",
        "arsenal", "chelsea", "pokemon", "samsung", "google", "michelle",
        "banana", "orange", "cookie", "flower", "computer", "internet",
        "service", "ranger1", "amanda", "nicole", "chicken", "diamond",
    ]

    seen: set[str] = set()
    words: list[str] = []

    def add(word: str) -> None:
        if word not in seen:
            seen.add(word)
            words.append(word)

    # Guarantee the first four test passwords are present and near the front.
    for pw in GUARANTEED_IN_WORDLIST:
        add(pw)

    for pw in core:
        add(pw)

    # Pad with predictable human-style patterns until we reach the target.
    bases = [
        "password", "welcome", "admin", "summer", "winter", "spring",
        "autumn", "qwerty", "dragon", "monkey", "master", "login",
        "secret", "sunshine", "hello", "freedom", "flower", "orange",
        "banana", "soccer", "hockey", "ninja", "google", "samsung",
    ]
    suffixes = [str(n) for n in range(1, 10)]
    suffixes += [str(y) for y in range(1990, 2026)]
    suffixes += ["!", "@", "#", "123", "1234", "12", "01", "007", "69", "99"]

    # word + suffix
    for base in bases:
        for suf in suffixes:
            if len(words) >= target_size:
                break
            add(base + suf)
        if len(words) >= target_size:
            break

    # Capitalised word + symbol, if still short.
    if len(words) < target_size:
        for base in bases:
            for suf in suffixes:
                if len(words) >= target_size:
                    break
                add(base.capitalize() + suf)
            if len(words) >= target_size:
                break

    return words[:target_size]


def write_lines(path: Path, lines: list[str]) -> None:
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def generate(output_dir: Path) -> dict[str, Path]:
    """Write all hash files and the wordlist into output_dir. Returns paths."""
    output_dir.mkdir(parents=True, exist_ok=True)

    md5_lines, sha1_lines, sha256_lines, bcrypt_lines = [], [], [], []
    for pw in TEST_PASSWORDS:
        data = pw.encode("utf-8")
        md5_lines.append(hashlib.md5(data).hexdigest())
        sha1_lines.append(hashlib.sha1(data).hexdigest())
        sha256_lines.append(hashlib.sha256(data).hexdigest())
        bcrypt_lines.append(
            bcrypt.hashpw(data, bcrypt.gensalt(rounds=BCRYPT_ROUNDS)).decode("ascii")
        )

    paths = {
        "md5": output_dir / "hashes_md5.txt",
        "sha1": output_dir / "hashes_sha1.txt",
        "sha256": output_dir / "hashes_sha256.txt",
        "bcrypt": output_dir / "hashes_bcrypt.txt",
        "wordlist": output_dir / "wordlist.txt",
    }

    write_lines(paths["md5"], md5_lines)
    write_lines(paths["sha1"], sha1_lines)
    write_lines(paths["sha256"], sha256_lines)
    write_lines(paths["bcrypt"], bcrypt_lines)
    write_lines(paths["wordlist"], build_wordlist())

    return paths


def main(argv: list[str]) -> int:
    output_dir = Path(argv[1]) if len(argv) > 1 else Path(DEFAULT_OUTPUT_DIR)
    paths = generate(output_dir)
    print(f"Wrote hash material for {len(TEST_PASSWORDS)} synthetic passwords "
          f"to {output_dir}/")
    for name, path in paths.items():
        print(f"  {name:8} -> {path}")
    print("\nThese are synthetic lab passwords only. No real user hash is used.")
    print("Run the cracking tools from documentation/evidence/password_cracking.md.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
