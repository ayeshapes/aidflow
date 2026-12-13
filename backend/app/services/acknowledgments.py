"""Signing and verifying distribution acknowledgments (ticket S-03; plan 5.2, D3, D4).

Sign (distributions: completed -> signed, NO stock movement):
    own distribution -> status completed -> password checked like a login (same lockout counter)
    -> officer's newest valid certificate (P2-01) -> key unlocked with the password (officer_keys)
    -> canonical payload REBUILT from the database -> RSA-PSS signature -> acknowledgment row
    + status change in ONE commit.

The payload (plan 5.2) is canonical JSON of: distribution_id, version, beneficiary_id (an id, never
PII), items [{item_id, quantity}] sorted by item_id, officer_id, signed_at (UTC, whole seconds).

Verify (P2-05), in this order: signature present -> certificate chains to the project CA -> not
revoked / expired -> signature valid over the payload. For the CURRENT (latest) version that
payload is recomputed from today's database values, so a quantity changed behind the API's back
makes payload_hash_match and signature_valid False (SEC-07). A superseded version cannot be
recomputed from today's rows (a correction changed them), so it is checked against its own stored
payload: it proves that the old record itself was not altered.

Serial / certificate rules are the same as pki.is_valid. Nothing here logs a key or a password.
"""
from __future__ import annotations

import base64
import binascii
import hashlib
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.errors import AppError
from app.models import Acknowledgment, Certificate, Distribution, DistributionItem, User
from app.schemas.acknowledgment import AcknowledgmentOut, VerifyOut
from app.services import auth as auth_svc
from app.services import distributions as dist_svc
from app.services import officer_keys, pki, signing, stock

CORRECTION_REASON = "distribution_correction"  # stock movement reason (D13)


# ---------------------------------------------------------------- helpers
def _aware(dt: datetime) -> datetime:
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)


def _now_seconds() -> datetime:
    return datetime.now(timezone.utc).replace(microsecond=0)


def _iso(dt: datetime) -> str:
    return _aware(dt).astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def acknowledgments_of(db: Session, distribution_id: int) -> list[Acknowledgment]:
    return list(db.scalars(
        select(Acknowledgment).where(Acknowledgment.distribution_id == distribution_id)
        .order_by(Acknowledgment.version)
    ))


def to_out(db: Session, ack: Acknowledgment) -> AcknowledgmentOut:
    cert = db.get(Certificate, ack.certificate_id)
    return AcknowledgmentOut(
        id=ack.id, distribution_id=ack.distribution_id, version=ack.version,
        supersedes_id=ack.supersedes_id, payload=ack.payload, payload_sha256=ack.payload_sha256,
        signature=ack.signature, certificate_serial=cert.serial if cert else "",
        signed_by=ack.signed_by, correction_reason=ack.correction_reason, signed_at=ack.signed_at,
    )


def ack_not_found() -> AppError:
    return AppError(404, "ACKNOWLEDGMENT_NOT_FOUND", "Acknowledgment not found")


# ---------------------------------------------------------------- P2-03 payload
def build_payload(db: Session, distribution: Distribution, version: int, signed_at: datetime) -> bytes:
    """The exact bytes that are signed. Rebuilt from the database every time."""
    data = {
        "distribution_id": distribution.id,
        "version": version,
        "beneficiary_id": distribution.beneficiary_id,
        "items": [{"item_id": li.item_id, "quantity": li.quantity}
                  for li in dist_svc.lines(db, distribution.id)],  # sorted by item_id
        "officer_id": distribution.officer_id,
        "signed_at": _iso(signed_at),
    }
    return signing.canonical_json(data)


def preview(db: Session, distribution: Distribution) -> tuple[int, bytes]:
    """What signing would sign right now (changes nothing)."""
    if distribution.status != dist_svc.SIGNABLE_STATUS:
        raise _not_signable(distribution.status)
    version = len(acknowledgments_of(db, distribution.id)) + 1
    return version, build_payload(db, distribution, version, _now_seconds())


def _not_signable(status: str) -> AppError:
    if status == "signed":
        return AppError(409, "INVALID_STATE", "This distribution is already signed")
    return AppError(409, "INVALID_STATE", f"A {status} distribution cannot be signed; it must be completed")


# ---------------------------------------------------------------- P2-01 certificate
def signing_certificate(db: Session, user: User) -> Certificate:
    """The officer's newest certificate that passes pki.is_valid (exists, active, inside its
    validity dates, not revoked). CERTIFICATE_INVALID (422) if there is none."""
    candidates = db.scalars(
        select(Certificate).where(Certificate.user_id == user.id, Certificate.status == "active")
        .order_by(Certificate.id.desc())
    )
    for cert in candidates:
        if pki.is_valid(db, cert.serial):
            return cert
    raise AppError(422, "CERTIFICATE_INVALID", "No valid certificate is available for signing")


# ---------------------------------------------------------------- sign
def sign_distribution(db: Session, distribution_id: int, password: str, actor: User
                      ) -> tuple[Distribution, Acknowledgment]:
    row = dist_svc.get_own_or_404(db, actor, distribution_id)
    if row.status != dist_svc.SIGNABLE_STATUS:
        raise _not_signable(row.status)

    # Same check and same lockout counter as login: guessing the password here costs attempts.
    result = auth_svc.authenticate(db, actor.username, password)
    if result.user is None or result.user.id != actor.id:
        raise AppError(403, "INVALID_CREDENTIALS", "The password is incorrect")

    try:
        row = dist_svc.get_own_or_404(db, actor, distribution_id, lock=True)
        if row.status != dist_svc.SIGNABLE_STATUS:  # someone else signed while we checked
            raise _not_signable(row.status)
        cert = signing_certificate(db, actor)
        try:
            key_pem = officer_keys.unlock(actor.username, password, cert.certificate_pem.encode())
        except officer_keys.OfficerKeyError:
            raise AppError(422, "SIGNING_KEY_UNAVAILABLE",
                           "Your signing key could not be unlocked. Ask an administrator to protect it again.") from None
        version = len(acknowledgments_of(db, row.id)) + 1
        signed_at = _now_seconds()
        payload = build_payload(db, row, version, signed_at)
        try:
            signature = signing.sign(key_pem, payload)
        finally:
            del key_pem  # drop our reference; the key is never stored or logged
        ack = Acknowledgment(
            distribution_id=row.id, version=version, supersedes_id=None,
            payload=payload.decode("utf-8"), payload_sha256=sha256_hex(payload),
            signature=base64.b64encode(signature).decode("ascii"),
            certificate_id=cert.id, signed_by=actor.id, signed_at=signed_at,
        )
        db.add(ack)
        row.status = "signed"
        row.signed_at = signed_at
        db.commit()
    except Exception:
        db.rollback()
        raise
    db.refresh(row)
    db.refresh(ack)
    return row, ack


# ---------------------------------------------------------------- P2-05 verify
def _chains_to_ca(cert_pem: bytes) -> bool:
    """True if the project's issuing CA signed this certificate. If the CA certificate is not
    available to the backend (PKI not set up, e.g. unit tests) the check is skipped, as
    pki.is_valid does for a missing CRL; in the Docker stack the CA is always mounted."""
    from cryptography import x509

    issuer = pki.load_issuer_certificate()
    if issuer is None:
        return True
    try:
        x509.load_pem_x509_certificate(cert_pem).verify_directly_issued_by(issuer)
    except Exception:
        return False
    return True


def certificate_status(db: Session, cert: Certificate | None) -> str:
    if cert is None:
        return "invalid"
    if cert.status == "revoked":
        return "revoked"
    now = datetime.now(timezone.utc)
    if not (_aware(cert.not_before) <= now < _aware(cert.not_after)):
        return "expired"
    if not _chains_to_ca(cert.certificate_pem.encode()):
        return "untrusted"
    return "valid" if pki.is_valid(db, cert.serial) else "revoked"


def verify(db: Session, ack: Acknowledgment) -> VerifyOut:
    dist = db.get(Distribution, ack.distribution_id)
    cert = db.get(Certificate, ack.certificate_id)
    versions = acknowledgments_of(db, ack.distribution_id)
    is_latest = bool(versions) and versions[-1].id == ack.id

    stored = ack.payload.encode("utf-8")
    stored_ok = sha256_hex(stored) == ack.payload_sha256
    current = build_payload(db, dist, ack.version, ack.signed_at) if is_latest else stored
    payload_hash_match = stored_ok and sha256_hex(current) == ack.payload_sha256

    signature_valid = False
    if ack.signature and cert is not None:  # "signature present" comes first
        try:
            raw = base64.b64decode(ack.signature.encode("ascii"), validate=True)
            signature_valid = signing.verify(cert.certificate_pem.encode(), current, raw)
        except (binascii.Error, ValueError, UnicodeError):
            signature_valid = False

    if ack.version == 1:
        linked = ack.supersedes_id is None
    else:
        prev = next((v for v in versions if v.id == ack.supersedes_id), None)
        linked = prev is not None and prev.version == ack.version - 1

    return VerifyOut(
        acknowledgment_id=ack.id, signature_valid=signature_valid,
        payload_hash_match=payload_hash_match, certificate_status=certificate_status(db, cert),
        previous_version_linked=linked,
    )


# ---------------------------------------------------------------- P2-06 correction
def correct_distribution(db: Session, distribution_id: int, items, reason: str, password: str, actor: User
                         ) -> tuple[Acknowledgment, list[dict], list[dict]]:
    """Signed distribution -> a NEW acknowledgment version n+1 that supersedes version n. The lines
    change to `items` and only the DIFFERENCE moves in stock (D13), all in ONE commit. Earlier
    versions are never touched. Returns (new version, lines before, lines after)."""
    row = dist_svc.get_own_or_404(db, actor, distribution_id)
    if row.status != "signed":
        raise _not_correctable(row.status)

    result = auth_svc.authenticate(db, actor.username, password)  # same lockout counter as signing
    if result.user is None or result.user.id != actor.id:
        raise AppError(403, "INVALID_CREDENTIALS", "The password is incorrect")

    try:
        row = dist_svc.get_own_or_404(db, actor, distribution_id, lock=True)
        if row.status != "signed":
            raise _not_correctable(row.status)
        previous = acknowledgments_of(db, row.id)[-1]
        # Never sign over data that was changed behind the API's back: that would legitimise it.
        if not verify(db, previous).payload_hash_match:
            raise AppError(409, "INTEGRITY_FAILED",
                           "The record no longer matches its signature, so it cannot be corrected")

        old = {li.item_id: li for li in dist_svc.lines(db, row.id)}
        before = [{"item_id": i, "quantity": old[i].quantity} for i in sorted(old)]
        new = {li.item_id: li.quantity for li in items}
        changes = {i: new.get(i, 0) - (old[i].quantity if i in old else 0) for i in sorted(set(old) | set(new))}
        if not any(changes.values()):
            raise AppError(409, "INVALID_STATE", "The correction does not change any quantity")
        more = {i: d for i, d in changes.items() if d > 0}
        if more:  # handing out more follows the same rules as a new distribution
            dist_svc._own_active_beneficiary(db, actor, row.beneficiary_id)
            dist_svc._check_items(db, more, check_stock=False)

        cert = signing_certificate(db, actor)
        try:
            key_pem = officer_keys.unlock(actor.username, password, cert.certificate_pem.encode())
        except officer_keys.OfficerKeyError:
            raise AppError(422, "SIGNING_KEY_UNAVAILABLE",
                           "Your signing key could not be unlocked. Ask an administrator to protect it again.") from None

        for item_id, change in changes.items():  # item_id order, like complete()
            if change == 0:
                continue
            stock.apply_movement(db, item_id, "OUT" if change > 0 else "IN", abs(change),
                                 reason=CORRECTION_REASON, user_id=actor.id, reference_id=row.id)
            if item_id not in new:
                db.delete(old[item_id])
            elif item_id in old:
                old[item_id].quantity = new[item_id]
            else:
                db.add(DistributionItem(distribution_id=row.id, item_id=item_id, quantity=new[item_id]))
        db.flush()  # the payload is rebuilt from these rows

        version = previous.version + 1
        signed_at = _now_seconds()
        payload = build_payload(db, row, version, signed_at)
        try:
            signature = signing.sign(key_pem, payload)
        finally:
            del key_pem
        ack = Acknowledgment(
            distribution_id=row.id, version=version, supersedes_id=previous.id,
            payload=payload.decode("utf-8"), payload_sha256=sha256_hex(payload),
            signature=base64.b64encode(signature).decode("ascii"),
            certificate_id=cert.id, signed_by=actor.id, signed_at=signed_at, correction_reason=reason,
        )
        db.add(ack)
        db.commit()
    except Exception:
        db.rollback()
        raise
    db.refresh(ack)
    return ack, before, [{"item_id": i, "quantity": new[i]} for i in sorted(new)]


def _not_correctable(status: str) -> AppError:
    return AppError(409, "INVALID_STATE", f"A {status} distribution cannot be corrected; it must be signed")
