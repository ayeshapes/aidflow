"""Field-level encryption for PII at rest (ticket F-07, SEC-04).

AES-256-GCM, as fixed in AGENTS.md section 9 and api_contracts.md D3:

  * key      FIELD_ENCRYPTION_KEY = base64 of exactly 32 random bytes
             (`openssl rand -base64 32`); checked at startup by core/config.py
  * nonce    12 random bytes from os.urandom, new for every call
  * AAD      the optional `context` (convention: "table.column", e.g.
             "beneficiaries.full_name"), so a token copied into another column
             no longer decrypts
  * token    "v1:" + base64(nonce + ciphertext + 16-byte tag)

The signatures below are frozen (AGENTS.md section 10): TOTP (D15) and backups
(D16) call them too. decrypt_field raises ValueError for anything that is not a
valid token for this key and context: wrong prefix, bad base64, too short,
changed bytes, wrong context or wrong key. The error message never contains
the token or the plaintext.
"""
import base64
import binascii
import os

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from app.core.config import decode_field_key, settings

VERSION_PREFIX = "v1:"
NONCE_BYTES = 12
TAG_BYTES = 16


def _aead() -> AESGCM:
    # Read on every call (cheap) so a test or key rotation never sees a stale key.
    return AESGCM(decode_field_key(settings.field_encryption_key))


def encrypt_field(plaintext: str, *, context: str = "") -> str:
    """Encrypt one text value. Same input twice gives two different tokens."""
    if not isinstance(plaintext, str):
        raise TypeError("encrypt_field takes a str")
    nonce = os.urandom(NONCE_BYTES)
    sealed = _aead().encrypt(nonce, plaintext.encode("utf-8"), context.encode("utf-8"))
    return VERSION_PREFIX + base64.b64encode(nonce + sealed).decode("ascii")


def decrypt_field(token: str, *, context: str = "") -> str:
    """Decrypt a token from encrypt_field with the same context.

    Raises ValueError on tampered, truncated, malformed or foreign tokens."""
    if not isinstance(token, str) or not token.startswith(VERSION_PREFIX):
        raise ValueError("not a v1 encrypted field")
    try:
        blob = base64.b64decode(token[len(VERSION_PREFIX):], validate=True)
    except (binascii.Error, ValueError):
        raise ValueError("encrypted field is not valid base64") from None
    if len(blob) < NONCE_BYTES + TAG_BYTES:
        raise ValueError("encrypted field is too short")
    nonce, sealed = blob[:NONCE_BYTES], blob[NONCE_BYTES:]
    try:
        plain = _aead().decrypt(nonce, sealed, context.encode("utf-8"))
    except InvalidTag:
        raise ValueError("encrypted field failed authentication (tampered, wrong key or wrong context)") from None
    return plain.decode("utf-8")


def encrypt_optional(plaintext: str | None, *, context: str = "") -> str | None:
    """None stays None (optional columns); anything else is encrypted."""
    return None if plaintext is None else encrypt_field(plaintext, context=context)


def decrypt_optional(token: str | None, *, context: str = "") -> str | None:
    return None if token is None else decrypt_field(token, context=context)
