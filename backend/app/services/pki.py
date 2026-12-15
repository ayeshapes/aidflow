"""PKI service: certificate validity, revocation and the CRL (tickets W-03, D14).

Frozen entry point (AGENTS.md section 10), called by distribution signing (D7)
and later by cert-login (I-03):

    is_valid(db, serial: str) -> bool     # active, not expired, not in the CRL

Design
  * The certificates table is the source of truth for revocation. The CRL file is
    regenerated from it on every revocation (and by `python -m app.pki_admin
    refresh-crl`), signed by the INTERMEDIATE CA. The root CA key never reaches
    the backend; scripts/generate_certificates.sh keeps it on the host.
  * CRL files live in settings.pki_crl_dir:
        root.crl.pem          signed by the root CA (made by the script; lists
                              revoked intermediates, normally empty)
        intermediate.crl.pem  signed by the intermediate CA (made here)
        crl_bundle.pem        intermediate + root CRL in one file, for nginx
                              `ssl_crl` once mTLS is switched on (I-03). nginx
                              checks every level of the chain, so it needs both.
  * Files are replaced atomically (write a temp file, then os.replace), so a
    reader never sees half a CRL.
  * Fail closed: an unreadable, wrongly signed or expired CRL makes is_valid
    return False for every serial.

Serials are stored as lowercase hex without leading zeros (format(n, "x")).
"""
from __future__ import annotations

import logging
import os
import re
import tempfile
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, rsa
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models import Certificate

logger = logging.getLogger("aidflow.pki")

ROOT_CRL = "root.crl.pem"
INTERMEDIATE_CRL = "intermediate.crl.pem"
CRL_BUNDLE = "crl_bundle.pem"

# Revocation reasons a client may send (RFC 5280 names, snake_case), mapped to
# the reasonCode written into the CRL entry. An allow-list (AGENTS.md rule 7).
REVOCATION_REASONS: dict[str, x509.ReasonFlags] = {
    "unspecified": x509.ReasonFlags.unspecified,
    "key_compromise": x509.ReasonFlags.key_compromise,
    "affiliation_changed": x509.ReasonFlags.affiliation_changed,
    "superseded": x509.ReasonFlags.superseded,
    "cessation_of_operation": x509.ReasonFlags.cessation_of_operation,
}

_SERIAL_RE = re.compile(r"^[0-9a-fA-F]{1,64}$")


class PkiNotConfigured(Exception):
    """The intermediate CA certificate or key is not available to the backend."""


# --------------------------------------------------------------------------- helpers
def normalize_serial(serial: str) -> str | None:
    """'00:1A:2b' / '001A2B' / '1a2b' -> '1a2b'. None if it is not a hex serial."""
    if not isinstance(serial, str):
        return None
    s = serial.strip().replace(":", "")
    if not _SERIAL_RE.match(s):
        return None
    return format(int(s, 16), "x")


def serial_hex(number: int) -> str:
    return format(number, "x")


def _aware(dt: datetime) -> datetime:
    """SQLite returns naive datetimes; every stored time is UTC."""
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def crl_dir() -> Path:
    return Path(settings.pki_crl_dir)


def load_issuer() -> tuple[x509.Certificate, object]:
    """The intermediate (issuing) CA certificate and private key."""
    cert_path, key_path = Path(settings.pki_issuer_cert_path), Path(settings.pki_issuer_key_path)
    if not cert_path.is_file() or not key_path.is_file():
        raise PkiNotConfigured("issuing CA certificate or key not found")
    cert = x509.load_pem_x509_certificate(cert_path.read_bytes())
    key = serialization.load_pem_private_key(key_path.read_bytes(), password=None)
    return cert, key


def load_issuer_certificate() -> x509.Certificate | None:
    path = Path(settings.pki_issuer_cert_path)
    if not path.is_file():
        return None
    return x509.load_pem_x509_certificate(path.read_bytes())


# --------------------------------------------------------------------------- is_valid
def _crl_allows(serial_int: int, now: datetime) -> bool:
    """False if the current intermediate CRL lists the serial or cannot be trusted.

    No CRL file at all (PKI not set up, e.g. in unit tests) is not a failure:
    the database check in is_valid still applies.
    """
    path = crl_dir() / INTERMEDIATE_CRL
    if not path.is_file():
        return True
    try:
        crl = x509.load_pem_x509_crl(path.read_bytes())
        issuer = load_issuer_certificate()
        if issuer is None:
            logger.warning("CRL present but issuing CA certificate missing; failing closed")
            return False
        if crl.issuer != issuer.subject or not crl.is_signature_valid(issuer.public_key()):
            logger.warning("CRL signature or issuer does not match the issuing CA; failing closed")
            return False
        next_update = crl.next_update_utc
        if next_update is None or next_update <= now:
            logger.warning("CRL has expired; run: python -m app.pki_admin refresh-crl")
            return False
        return crl.get_revoked_certificate_by_serial_number(serial_int) is None
    except Exception:  # malformed file, unsupported key: never let it pass
        logger.warning("CRL could not be read; failing closed")
        return False


def is_valid(db, serial: str) -> bool:
    """True only if the certificate with this serial is known, active, inside
    its validity period, and not listed in the current CRL. Never raises for bad
    input: an unknown or malformed serial is simply not valid."""
    norm = normalize_serial(serial)
    if norm is None:
        return False
    cert = db.scalar(select(Certificate).where(Certificate.serial == norm))
    if cert is None or cert.status != "active":
        return False
    now = _now()
    if not (_aware(cert.not_before) <= now < _aware(cert.not_after)):
        return False
    return _crl_allows(int(norm, 16), now)


# --------------------------------------------------------------------------- CRL
def _next_crl_number(path: Path) -> int:
    try:
        crl = x509.load_pem_x509_crl(path.read_bytes())
        ext = crl.extensions.get_extension_for_class(x509.CRLNumber)
        return ext.value.crl_number + 1
    except Exception:
        return 1


def build_intermediate_crl(db: Session) -> bytes:
    """A CRL listing every revoked certificate in the database, signed by the
    intermediate CA. Call after flushing a pending revocation so it is included."""
    issuer_cert, issuer_key = load_issuer()
    now = _now()
    builder = (
        x509.CertificateRevocationListBuilder()
        .issuer_name(issuer_cert.subject)
        .last_update(now - timedelta(minutes=1))  # small clock-skew allowance
        .next_update(now + timedelta(days=settings.pki_crl_days))
        .add_extension(x509.CRLNumber(_next_crl_number(crl_dir() / INTERMEDIATE_CRL)), critical=False)
        .add_extension(
            x509.AuthorityKeyIdentifier.from_issuer_public_key(issuer_cert.public_key()),
            critical=False,
        )
    )
    revoked = db.scalars(
        select(Certificate).where(Certificate.status == "revoked").order_by(Certificate.id)
    ).all()
    for row in revoked:
        entry = (
            x509.RevokedCertificateBuilder()
            .serial_number(int(row.serial, 16))
            .revocation_date(_aware(row.revoked_at or now))
        )
        reason = REVOCATION_REASONS.get(row.revocation_reason or "")
        if reason is not None and reason != x509.ReasonFlags.unspecified:
            # RFC 5280: "unspecified" SHOULD be expressed by omitting the extension.
            entry = entry.add_extension(x509.CRLReason(reason), critical=False)
        builder = builder.add_revoked_certificate(entry.build())
    if not isinstance(issuer_key, (rsa.RSAPrivateKey, ec.EllipticCurvePrivateKey)):
        raise PkiNotConfigured("issuing CA key must be RSA or EC")
    crl = builder.sign(private_key=issuer_key, algorithm=hashes.SHA256())
    return crl.public_bytes(serialization.Encoding.PEM)


@dataclass
class PendingCrl:
    """CRL files written to temp names, waiting to be swapped in by commit()."""

    moves: list[tuple[Path, Path]]

    def commit(self) -> None:
        for tmp, final in self.moves:
            os.replace(tmp, final)

    def discard(self) -> None:
        for tmp, _ in self.moves:
            try:
                tmp.unlink()
            except FileNotFoundError:
                pass


def _write_temp(directory: Path, data: bytes, final_name: str) -> tuple[Path, Path]:
    fd, tmp = tempfile.mkstemp(prefix=f".{final_name}.", suffix=".tmp", dir=directory)
    with os.fdopen(fd, "wb") as fh:
        fh.write(data)
    os.chmod(tmp, 0o644)  # a CRL is public; nginx must be able to read it
    return Path(tmp), directory / final_name


def prepare_crl(db: Session) -> PendingCrl:
    """Build the intermediate CRL and the nginx bundle into temp files.

    Raises PkiNotConfigured if the issuing CA or the CRL folder is missing, before
    anything is written, so the caller can refuse the revocation cleanly.
    """
    directory = crl_dir()
    if not directory.is_dir():
        raise PkiNotConfigured("CRL folder not found")
    pem = build_intermediate_crl(db)
    root_path = directory / ROOT_CRL
    bundle = pem + (root_path.read_bytes() if root_path.is_file() else b"")
    moves: list[tuple[Path, Path]] = []
    try:
        moves.append(_write_temp(directory, pem, INTERMEDIATE_CRL))
        moves.append(_write_temp(directory, bundle, CRL_BUNDLE))
    except Exception:
        PendingCrl(moves).discard()
        raise
    return PendingCrl(moves)


def regenerate_crl(db: Session) -> None:
    """Rebuild the CRL from the database and swap it in (refresh-crl command)."""
    prepare_crl(db).commit()


# --------------------------------------------------------------------------- registration
@dataclass
class ParsedCertificate:
    serial: str
    subject_cn: str
    fingerprint_sha256: str
    not_before: datetime
    not_after: datetime
    certificate_pem: str


class CertificateRejected(ValueError):
    """The PEM cannot be registered; the message is safe to show."""


def parse_client_certificate(pem: bytes, *, now: datetime | None = None) -> ParsedCertificate:
    """Check that a PEM is a single officer/client certificate issued by our
    intermediate CA, and extract the columns the certificates table stores."""
    if b"PRIVATE KEY" in pem:
        raise CertificateRejected("input contains a private key; give the public certificate only")
    try:
        cert = x509.load_pem_x509_certificate(pem)
    except ValueError:
        raise CertificateRejected("input is not a PEM certificate") from None
    issuer = load_issuer_certificate()
    if issuer is None:
        raise PkiNotConfigured("issuing CA certificate not found")
    try:
        cert.verify_directly_issued_by(issuer)
    except Exception:
        raise CertificateRejected("certificate was not issued by the AidFlow intermediate CA") from None
    try:
        if cert.extensions.get_extension_for_class(x509.BasicConstraints).value.ca:
            raise CertificateRejected("a CA certificate cannot be registered to a user")
    except x509.ExtensionNotFound:
        pass
    try:
        eku = cert.extensions.get_extension_for_class(x509.ExtendedKeyUsage).value
    except x509.ExtensionNotFound:
        raise CertificateRejected("certificate has no extendedKeyUsage (clientAuth required)") from None
    if ExtendedKeyUsageOID.CLIENT_AUTH not in eku:
        raise CertificateRejected("certificate is not a client certificate (no clientAuth)")
    # D4: acknowledgments are signed with RSA-PSS using this certificate's key.
    key = cert.public_key()
    if not isinstance(key, rsa.RSAPublicKey) or key.key_size < 2048:
        raise CertificateRejected("officer certificates must carry an RSA key of 2048 bits or more")
    now = now or _now()
    if cert.not_valid_after_utc <= now:
        raise CertificateRejected("certificate has already expired")
    cns = cert.subject.get_attributes_for_oid(NameOID.COMMON_NAME)
    if not cns:
        raise CertificateRejected("certificate subject has no CN")
    return ParsedCertificate(
        serial=serial_hex(cert.serial_number),
        subject_cn=str(cns[0].value)[:120],
        fingerprint_sha256=cert.fingerprint(hashes.SHA256()).hex(),
        not_before=cert.not_valid_before_utc,
        not_after=cert.not_valid_after_utc,
        certificate_pem=cert.public_bytes(serialization.Encoding.PEM).decode("ascii"),
    )
