"""Tests for services/integrity.sha256_file (AGENTS.md section 10)."""
import hashlib

import pytest

from app.services.integrity import sha256_file

ABC_SHA256 = "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"
EMPTY_SHA256 = "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"


def test_abc_known_vector(tmp_path):
    path = tmp_path / "abc.txt"
    path.write_bytes(b"abc")
    assert sha256_file(path) == ABC_SHA256


def test_accepts_str_path(tmp_path):
    path = tmp_path / "abc.txt"
    path.write_bytes(b"abc")
    assert sha256_file(str(path)) == ABC_SHA256


def test_empty_file(tmp_path):
    path = tmp_path / "empty.bin"
    path.write_bytes(b"")
    assert sha256_file(path) == EMPTY_SHA256


def test_returns_lowercase_hex_of_64_chars(tmp_path):
    path = tmp_path / "abc.txt"
    path.write_bytes(b"abc")
    digest = sha256_file(path)
    assert len(digest) == 64
    assert digest == digest.lower()
    int(digest, 16)  # raises if not hex


def test_changing_one_byte_changes_hash(tmp_path):
    data = bytearray(b"receipt payload for integrity check")
    path = tmp_path / "doc.bin"
    path.write_bytes(bytes(data))
    before = sha256_file(path)

    data[10] ^= 0x01
    path.write_bytes(bytes(data))
    after = sha256_file(path)

    assert before != after


def test_five_megabyte_file(tmp_path):
    data = bytes(range(256)) * (5 * 1024 * 1024 // 256)
    assert len(data) == 5 * 1024 * 1024
    path = tmp_path / "big.bin"
    path.write_bytes(data)
    assert sha256_file(path) == hashlib.sha256(data).hexdigest()


def test_small_chunk_size_gives_same_digest(tmp_path):
    data = b"x" * 10_000 + b"y"
    path = tmp_path / "chunks.bin"
    path.write_bytes(data)
    assert sha256_file(path, chunk_size=7) == hashlib.sha256(data).hexdigest()


def test_missing_path_raises_file_not_found(tmp_path):
    with pytest.raises(FileNotFoundError):
        sha256_file(tmp_path / "does_not_exist.bin")
