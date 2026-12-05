"""Tests for scripts/hash_comparison.py.

These confirm the generated hash material is well formed before a human runs
the cracking tools:
  - MD5 / SHA-1 / SHA-256 digests have the expected hex lengths (32/40/64).
  - Every bcrypt line verifies with bcrypt.checkpw at cost 12.
  - The wordlist is ~1000 entries and contains the first four test passwords.

Run from the repository root:
    pytest scripts/test_hash_comparison.py
"""
from __future__ import annotations

import importlib.util
from pathlib import Path

import bcrypt
import pytest

# Load the sibling script by path so the test does not depend on how pytest
# is invoked or on scripts/ being an importable package.
_SCRIPT = Path(__file__).resolve().parent / "hash_comparison.py"
_spec = importlib.util.spec_from_file_location("hash_comparison", _SCRIPT)
hash_comparison = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(hash_comparison)


@pytest.fixture()
def generated(tmp_path):
    """Generate the hash material once into a temp dir and return the paths."""
    return hash_comparison.generate(tmp_path)


def _lines(path: Path) -> list[str]:
    return path.read_text(encoding="utf-8").splitlines()


def test_one_line_per_password(generated):
    n = len(hash_comparison.TEST_PASSWORDS)
    for key in ("md5", "sha1", "sha256", "bcrypt"):
        assert len(_lines(generated[key])) == n


def test_md5_digests_are_32_hex_chars(generated):
    for line in _lines(generated["md5"]):
        assert len(line) == 32
        int(line, 16)  # raises if not valid hex


def test_sha1_digests_are_40_hex_chars(generated):
    for line in _lines(generated["sha1"]):
        assert len(line) == 40
        int(line, 16)


def test_sha256_digests_are_64_hex_chars(generated):
    for line in _lines(generated["sha256"]):
        assert len(line) == 64
        int(line, 16)


def test_bcrypt_hashes_verify_at_cost_12(generated):
    bcrypt_lines = _lines(generated["bcrypt"])
    assert len(bcrypt_lines) == len(hash_comparison.TEST_PASSWORDS)
    for pw, stored in zip(hash_comparison.TEST_PASSWORDS, bcrypt_lines):
        # Encoded cost is the "$2b$12$" prefix.
        assert stored.split("$")[2] == "12"
        assert bcrypt.checkpw(pw.encode("utf-8"), stored.encode("ascii"))


def test_bcrypt_rejects_wrong_password(generated):
    bcrypt_lines = _lines(generated["bcrypt"])
    # The hash of "123456" must not verify against "password" and vice versa.
    assert not bcrypt.checkpw(b"not-the-password", bcrypt_lines[0].encode("ascii"))


def test_wordlist_size_about_1000(generated):
    words = _lines(generated["wordlist"])
    assert 950 <= len(words) <= 1050
    assert len(set(words)) == len(words)  # no duplicates


def test_wordlist_contains_first_four_passwords(generated):
    words = set(_lines(generated["wordlist"]))
    for pw in hash_comparison.TEST_PASSWORDS[:4]:
        assert pw in words


def test_last_two_passwords_not_in_wordlist(generated):
    words = set(_lines(generated["wordlist"]))
    for pw in hash_comparison.TEST_PASSWORDS[4:]:
        assert pw not in words
