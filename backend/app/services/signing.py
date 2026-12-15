"""RSA-PSS signing primitives (frozen interface, AGENTS.md section 10; SEC-07).

Only the cryptography lives here. Nothing in this module reads the database,
stores a key or decides who may sign: that is ticket S-03 (acknowledgment
endpoints, officer key storage and unlocking), which waits on team decisions
D2/D3 and Q6. SEC-07 tests these primitives directly.

  * algorithm  RSA-PSS, SHA-256, MGF1(SHA-256), salt length 32 bytes (= digest
               length, the value `openssl ... -sigopt rsa_pss_saltlen:digest`
               uses, so a signature can be checked with openssl too)
  * keys       RSA only, at least 2048 bits; the private key is unencrypted
               PEM (PKCS#8 or PKCS#1) by the time it reaches sign()
  * payload    bytes; build them with canonical_json() so the same data always
               gives the same bytes (sorted keys, no spaces, UTF-8, no floats)

verify() never raises for bad input: a wrong signature, a changed payload, a
malformed or non-RSA certificate all return False. It checks the signature
only; whether the certificate is still trusted (chain, expiry, revocation) is
pki.is_valid's job and is combined with this in S-03 / I-02.
"""
import json
from decimal import Decimal

from cryptography import x509
from cryptography.exceptions import InvalidSignature, UnsupportedAlgorithm
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa

MIN_RSA_BITS = 2048
SALT_LENGTH = 32  # bytes, equal to the SHA-256 digest length


def _pss() -> padding.PSS:
    return padding.PSS(mgf=padding.MGF1(hashes.SHA256()), salt_length=SALT_LENGTH)


def _check_values(value) -> None:
    """Reject floats (rule 4: money is Decimal/string, quantities are int)."""
    if isinstance(value, float):
        raise TypeError("canonical_json does not accept floats; use int, str or Decimal")
    if isinstance(value, dict):
        for k, v in value.items():
            if not isinstance(k, str):
                raise TypeError("canonical_json keys must be strings")
            _check_values(v)
    elif isinstance(value, (list, tuple)):
        for v in value:
            _check_values(v)


def _default(value):
    if isinstance(value, Decimal):
        return str(value)
    raise TypeError(f"canonical_json cannot encode {type(value).__name__}")


def canonical_json(data) -> bytes:
    """The exact bytes that get signed: same data, same bytes, every time."""
    _check_values(data)
    return json.dumps(
        data, sort_keys=True, separators=(",", ":"), ensure_ascii=False,
        allow_nan=False, default=_default,
    ).encode("utf-8")


def sign(private_key_pem: bytes, payload: bytes) -> bytes:
    """RSA-PSS/SHA-256 signature over payload. ValueError for an unusable key."""
    if not isinstance(payload, bytes):
        raise TypeError("payload must be bytes (use canonical_json)")
    try:
        key = serialization.load_pem_private_key(private_key_pem, password=None)
    except TypeError:
        # Encrypted PEM: unlocking with the officer's password is S-03 (D3).
        raise ValueError("private key is encrypted; unlock it before signing") from None
    except (ValueError, UnsupportedAlgorithm):
        raise ValueError("not a usable PEM private key") from None
    if not isinstance(key, rsa.RSAPrivateKey):
        raise ValueError("signing key must be RSA")
    if key.key_size < MIN_RSA_BITS:
        raise ValueError(f"RSA key must be at least {MIN_RSA_BITS} bits")
    return key.sign(payload, _pss(), hashes.SHA256())


def verify(certificate_pem: bytes, payload: bytes, signature: bytes) -> bool:
    """True only if signature is a valid RSA-PSS/SHA-256 signature over payload
    by the key in certificate_pem. Never raises for bad input."""
    if not all(isinstance(v, bytes) for v in (certificate_pem, payload, signature)):
        return False
    try:
        public_key = x509.load_pem_x509_certificate(certificate_pem).public_key()
    except (ValueError, UnsupportedAlgorithm):
        return False
    if not isinstance(public_key, rsa.RSAPublicKey) or public_key.key_size < MIN_RSA_BITS:
        return False
    try:
        public_key.verify(signature, payload, _pss(), hashes.SHA256())
    except (InvalidSignature, ValueError):
        return False
    return True
