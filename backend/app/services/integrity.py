"""File integrity helper: SHA-256 digest of a file, read in chunks.

Receipts and the audit hash chain call this (AGENTS.md section 10), so keep the
signature exactly as it is.
"""
import hashlib
from pathlib import Path


def sha256_file(path: str | Path, chunk_size: int = 1 << 20) -> str:
    """Return the lowercase hex SHA-256 digest of the file at `path`.

    The file is read `chunk_size` bytes at a time, so large files never sit in
    memory whole. A missing path raises FileNotFoundError (from open()).
    """
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(chunk_size), b""):
            digest.update(chunk)
    return digest.hexdigest()
