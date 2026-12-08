"""Certificate business rules (called by api/certificates.py and app.pki_admin).

Certificates are never deleted; revocation is a status change. Revoking also
regenerates the CRL file (D14). Order of operations in revoke_certificate:

  1. lock the row, check it is active (409 INVALID_STATE otherwise)
  2. update the row and flush (not yet committed)
  3. build the new CRL into temp files  -> 503 if the CA is not mounted; the
     transaction is rolled back and nothing has changed
  4. commit, then swap the CRL files in (atomic rename)

so the database and the CRL file cannot drift apart in the normal case.
"""
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.errors import AppError
from app.core.permissions import can_access_row, restrict_to_own
from app.models import Certificate, User
from app.services import pki

CAPABILITY = "view_certificates"


def certificate_not_found() -> AppError:
    return AppError(404, "CERTIFICATE_NOT_FOUND", "Certificate not found")


def _find(db: Session, serial: str, *, lock: bool = False) -> Certificate:
    norm = pki.normalize_serial(serial)
    if norm is None:
        raise certificate_not_found()
    stmt = select(Certificate).where(Certificate.serial == norm)
    if lock:
        stmt = stmt.with_for_update()
    cert = db.scalar(stmt)
    if cert is None:
        raise certificate_not_found()
    return cert


def get_visible_or_404(db: Session, serial: str, user: User) -> Certificate:
    """A field officer asking for someone else's certificate gets 404 (D8)."""
    cert = _find(db, serial)
    if not can_access_row(user, CAPABILITY, cert, "user_id"):
        raise certificate_not_found()
    return cert


def certificates_query(user: User, user_id: int | None = None, status: str | None = None):
    stmt = select(Certificate)
    if user_id is not None:
        stmt = stmt.where(Certificate.user_id == user_id)
    if status is not None:
        stmt = stmt.where(Certificate.status == status)
    stmt = restrict_to_own(stmt, user, CAPABILITY, Certificate.user_id)
    return stmt.order_by(Certificate.id)


def revoke_certificate(db: Session, serial: str, reason: str, actor: User) -> Certificate:
    cert = _find(db, serial, lock=True)
    if cert.status != "active":
        raise AppError(409, "INVALID_STATE", "Certificate is already revoked")
    cert.status = "revoked"
    cert.revoked_at = pki._now()
    cert.revoked_by = actor.id
    cert.revocation_reason = reason
    db.flush()
    try:
        pending = pki.prepare_crl(db)
    except pki.PkiNotConfigured:
        db.rollback()
        raise AppError(503, "PKI_NOT_CONFIGURED",
                       "The CA is not available to the server, so the CRL cannot be updated") from None
    except Exception:
        db.rollback()
        raise
    try:
        db.commit()
    except Exception:
        pending.discard()
        db.rollback()
        raise
    pending.commit()
    db.refresh(cert)
    return cert


def register_certificate(db: Session, parsed: pki.ParsedCertificate, user: User) -> Certificate:
    """Store an issued officer certificate (used by app.pki_admin register)."""
    if db.scalar(select(Certificate.id).where(
            (Certificate.serial == parsed.serial)
            | (Certificate.fingerprint_sha256 == parsed.fingerprint_sha256))):
        raise AppError(409, "DUPLICATE", "This certificate is already registered")
    cert = Certificate(
        serial=parsed.serial,
        user_id=user.id,
        subject_cn=parsed.subject_cn,
        certificate_pem=parsed.certificate_pem,
        fingerprint_sha256=parsed.fingerprint_sha256,
        status="active",
        not_before=parsed.not_before,
        not_after=parsed.not_after,
    )
    db.add(cert)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise AppError(409, "DUPLICATE", "This certificate is already registered") from None
    db.refresh(cert)
    return cert
