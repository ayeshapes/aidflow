"""F-07: services/crypto.py, AES-256-GCM field encryption (AGENTS.md sections 9-10).

Format: "v1:" + base64(12-byte nonce + ciphertext + 16-byte tag); the context
is bound as AAD; decrypt_field raises ValueError on anything that is not a
valid token for this key and context.
"""
import base64
import inspect

import pytest

from app.core import config
from app.core.config import Settings, decode_field_key
from app.services import crypto
from app.services.crypto import decrypt_field, encrypt_field

CTX = "beneficiaries.full_name"
OTHER_KEY = base64.b64encode(b"\x07" * 32).decode()


def _blob(token: str) -> bytes:
    return base64.b64decode(token[3:])


def _token(blob: bytes) -> str:
    return "v1:" + base64.b64encode(blob).decode()


# ---------------- frozen signatures ----------------

def test_signatures_are_frozen():
    enc = inspect.signature(encrypt_field)
    dec = inspect.signature(decrypt_field)
    assert list(enc.parameters) == ["plaintext", "context"]
    assert list(dec.parameters) == ["token", "context"]
    for sig in (enc, dec):
        assert sig.parameters["context"].kind is inspect.Parameter.KEYWORD_ONLY
        assert sig.parameters["context"].default == ""


# ---------------- round trip and format ----------------

@pytest.mark.parametrize("text", ["Test Person One", "", "طب ٹیسٹ ☃", "x" * 5000])
def test_round_trip(text):
    assert decrypt_field(encrypt_field(text, context=CTX), context=CTX) == text


def test_round_trip_without_context():
    assert decrypt_field(encrypt_field("abc")) == "abc"


def test_token_format():
    token = encrypt_field("Test Person One", context=CTX)
    assert token.startswith("v1:")
    blob = _blob(token)
    # nonce (12) + ciphertext (same length as the UTF-8 plaintext) + tag (16)
    assert len(blob) == 12 + len("Test Person One") + 16
    assert "Test Person One" not in token
    assert b"Test Person One" not in blob


def test_random_nonce_same_input_gives_different_tokens():
    tokens = {encrypt_field("same", context=CTX) for _ in range(50)}
    assert len(tokens) == 50
    assert len({_blob(t)[:12] for t in tokens}) == 50


def test_encrypt_rejects_non_string():
    with pytest.raises(TypeError):
        encrypt_field(b"bytes")  # type: ignore[arg-type]


def test_optional_helpers_keep_none():
    assert crypto.encrypt_optional(None, context=CTX) is None
    assert crypto.decrypt_optional(None, context=CTX) is None
    assert crypto.decrypt_optional(crypto.encrypt_optional("a", context=CTX), context=CTX) == "a"


# ---------------- tampering and misuse: always ValueError ----------------

@pytest.mark.parametrize("position", [0, 5, 11, 12, 20, -16, -1])
def test_any_flipped_byte_is_rejected(position):
    blob = bytearray(_blob(encrypt_field("Test Person One", context=CTX)))
    blob[position] ^= 0x01
    with pytest.raises(ValueError):
        decrypt_field(_token(bytes(blob)), context=CTX)


def test_wrong_context_is_rejected():
    """AAD: a full_name token pasted into the phone column does not decrypt."""
    token = encrypt_field("Test Person One", context="beneficiaries.full_name")
    with pytest.raises(ValueError):
        decrypt_field(token, context="beneficiaries.phone")
    with pytest.raises(ValueError):
        decrypt_field(token)  # no context at all


def test_wrong_key_is_rejected(monkeypatch):
    token = encrypt_field("Test Person One", context=CTX)
    monkeypatch.setattr(config.settings, "field_encryption_key", OTHER_KEY)
    with pytest.raises(ValueError):
        decrypt_field(token, context=CTX)


def test_truncated_and_extended_tokens_are_rejected():
    blob = _blob(encrypt_field("Test Person One", context=CTX))
    for bad in (blob[:-1], blob[:27], blob[:12], b"", blob + b"\x00"):
        with pytest.raises(ValueError):
            decrypt_field(_token(bad), context=CTX)


@pytest.mark.parametrize("bad", [
    "plaintext name",
    "v2:" + base64.b64encode(b"\x00" * 40).decode(),
    "v1:not base64!!",
    "v1:",
    "",
    None,
    123,
])
def test_malformed_tokens_are_rejected(bad):
    with pytest.raises(ValueError):
        decrypt_field(bad, context=CTX)  # type: ignore[arg-type]


def test_error_message_never_contains_token_or_plaintext():
    token = encrypt_field("Secret Test Name", context=CTX)
    tampered = token[:-4] + ("AAAA" if not token.endswith("AAAA") else "BBBB")
    with pytest.raises(ValueError) as exc:
        decrypt_field(tampered, context=CTX)
    assert tampered[3:] not in str(exc.value)
    assert "Secret Test Name" not in str(exc.value)


# ---------------- key format (FIELD_ENCRYPTION_KEY) ----------------

def test_key_must_be_base64_of_32_bytes():
    good = base64.b64encode(b"\x01" * 32).decode()
    assert decode_field_key(good) == b"\x01" * 32
    assert decode_field_key(f"  {good}\n") == b"\x01" * 32  # stray whitespace from .env
    for bad in [
        "test-only-key",                               # passphrase
        "00" * 32,                                     # hex string (64 chars, decodes to 48 bytes)
        base64.b64encode(b"\x01" * 16).decode(),       # AES-128 sized
        base64.b64encode(b"\x01" * 33).decode(),
        "",
    ]:
        with pytest.raises(ValueError):
            decode_field_key(bad)


def test_settings_refuse_a_bad_key_at_startup(monkeypatch):
    monkeypatch.setenv("FIELD_ENCRYPTION_KEY", "CHANGE_ME")
    with pytest.raises(Exception) as exc:
        Settings()
    assert "openssl rand -base64 32" in str(exc.value)
