"""Officer signing keys (ticket S-03, plan D3: server-held key, unlocked by the officer's password).

Each field officer has an RSA private key issued by scripts/generate_certificates.sh. Before the
backend can use it, it is re-encrypted (PKCS#8 with the library's best available password encryption)
under the officer's own login password by `python -m app.officer_keys protect`. The encrypted file
is mounted read-only; the plaintext key from the script never has to reach the backend.

Signing flow (services/acknowledgments.sign_distribution):
    password -> unlock() -> unencrypted PEM in memory -> signing.sign() -> discard

Rules:
  * Wrong password, missing file, corrupt file and "key does not match the certificate" all raise
    the same OfficerKeyError, so the caller can answer identically for every one of them.
  * The key, the password and the PEM are never logged and never put in an exception message.
  * unlock() returns bytes; the caller must not store them.
"""
from __future__ import annotations

import re
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from app.core.config import settings
from app.services import signing

_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{2,49}$")  # same rule as usernames (schemas/user.py)
MAX_KEY_BYTES = 16 * 1024


class OfficerKeyError(Exception):
    """The key could not be unlocked. Deliberately carries no detail."""


def key_path(username: str) -> Path:
    if not isinstance(username, str) or not _NAME_RE.match(username):
        raise OfficerKeyError()
    base = Path(settings.officer_key_dir).resolve()
    path = (base / username / f"{username}.enc.key").resolve()
    if base not in path.parents:  # belt and braces: never leave the key folder
        raise OfficerKeyError()
    return path


def protect(private_key_pem: bytes, password: str) -> bytes:
    """Encrypt an unencrypted RSA private key (PEM) under `password` (PKCS#8, AES-256)."""
    try:
        key = serialization.load_pem_private_key(private_key_pem, password=None)
    except (TypeError, ValueError):
        raise OfficerKeyError() from None
    if not isinstance(key, rsa.RSAPrivateKey) or key.key_size < signing.MIN_RSA_BITS:
        raise OfficerKeyError()
    return key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.BestAvailableEncryption(password.encode("utf-8")),
    )


def unlock(username: str, password: str, certificate_pem: bytes) -> bytes:
    """The officer's key as unencrypted PEM bytes, only if the password is right AND the key
    belongs to `certificate_pem`. Raises OfficerKeyError otherwise."""
    path = key_path(username)
    try:
        if not path.is_file() or path.stat().st_size > MAX_KEY_BYTES:
            raise OfficerKeyError()
        key = serialization.load_pem_private_key(path.read_bytes(), password=password.encode("utf-8"))
        cert = x509.load_pem_x509_certificate(certificate_pem)
    except OfficerKeyError:
        raise
    except Exception:  # wrong password, corrupt file, bad certificate: all look the same
        raise OfficerKeyError() from None
    if not isinstance(key, rsa.RSAPrivateKey):
        raise OfficerKeyError()
    # The key must be the one the certificate vouches for, or the signature could never verify.
    if key.public_key().public_numbers() != cert.public_key().public_numbers():
        raise OfficerKeyError()
    return key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    )
