"""Distributions (ticket S-02): create, list, read, update, cancel, complete.

Capability (core/permissions.py): sign_distribution (field officer, OWN ONLY).
Completing a distribution writes one OUT stock movement per line through
services/stock.apply_movement and changes status draft -> completed in one
transaction; over-distribution is 409 STOCK_TOO_LOW and leaves stock unchanged.

Reads: GET /distributions and GET /distributions/{id} need verify_distribution_signature (P1-06): a field
officer sees only their own; admin and auditor see all. The body holds no PII.

Signing (S-03): POST /{id}/signing-payload (preview), POST /{id}/sign (password only; the server
unlocks the officer's key and signs, plan D3; completed -> signed, NO stock movement) and
GET /{id}/acknowledgments (all versions). Verification lives in api/acknowledgments.py.
No DELETE route: distributions are cancelled, never removed.
"""
from typing import Literal

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.core.errors import AppError
from app.core.permissions import require_capability
from app.db.session import get_db
from app.models import User
from app.schemas.acknowledgment import (
    AcknowledgmentOut, CorrectionRequest, SignedDistributionOut, SignRequest, SigningPayloadOut,
)
from app.schemas.distribution import (
    DistributionCancel, DistributionCreate, DistributionOut, DistributionUpdate,
)
from app.schemas.pagination import Page
from app.services import acknowledgments as ack_svc
from app.services import audit
from app.services import distributions as svc
from app.services.pagination import PageParams, paginate

can_distribute = require_capability("sign_distribution")
can_verify = require_capability("verify_distribution_signature")

router = APIRouter(prefix="/distributions", tags=["distributions"])


def _target(distribution_id: int) -> str:
    return f"distribution:{distribution_id}"


def _lines(items) -> list[dict]:
    return [{"item_id": li.item_id, "quantity": li.quantity} for li in items]


@router.post("", response_model=DistributionOut, status_code=201)
def create(body: DistributionCreate, db: Session = Depends(get_db), actor: User = Depends(can_distribute)):
    row = svc.create(db, body, actor)
    # Ids and quantities only: never beneficiary PII in the audit log.
    audit.record(db, "distribution_create", actor_id=actor.id, target=_target(row.id),
                 details={"beneficiary_id": row.beneficiary_id,
                          "items": _lines(sorted(body.items, key=lambda li: li.item_id))})
    return svc.to_out(db, row)


@router.get("", response_model=Page[DistributionOut])
def list_distributions(
    params: PageParams = Depends(),
    beneficiary_id: int | None = Query(None, ge=1),
    status: Literal["draft", "completed", "signed", "cancelled"] | None = Query(None),
    db: Session = Depends(get_db),
    user: User = Depends(can_verify),
):
    result = paginate(db, svc.distributions_query(user, beneficiary_id, status), params.page, params.page_size)
    result["items"] = [svc.to_out(db, row) for row in result["items"]]
    return result


@router.get("/{distribution_id}", response_model=DistributionOut)
def get_one(distribution_id: int, db: Session = Depends(get_db), user: User = Depends(can_verify)):
    return svc.to_out(db, svc.get_visible_or_404(db, user, distribution_id))


@router.patch("/{distribution_id}", response_model=DistributionOut)
def update(
    distribution_id: int, body: DistributionUpdate,
    db: Session = Depends(get_db), actor: User = Depends(can_distribute),
):
    row = svc.update_items(db, distribution_id, body, actor)
    audit.record(db, "distribution_update", actor_id=actor.id, target=_target(row.id),
                 details={"items": _lines(sorted(body.items, key=lambda li: li.item_id))})
    return svc.to_out(db, row)


@router.post("/{distribution_id}/cancel", response_model=DistributionOut)
def cancel(
    distribution_id: int, body: DistributionCancel,
    db: Session = Depends(get_db), actor: User = Depends(can_distribute),
):
    row, old = svc.cancel(db, distribution_id, body, actor)
    # The reason is free text typed by an officer and could name a person, so it
    # stays on the row (cancel_reason) and is NOT copied into the audit log.
    audit.record(db, "distribution_cancel", actor_id=actor.id, target=_target(row.id),
                 details={"from": old, "to": row.status})
    return svc.to_out(db, row)


@router.post("/{distribution_id}/complete", response_model=DistributionOut)
def complete(distribution_id: int, db: Session = Depends(get_db), actor: User = Depends(can_distribute)):
    try:
        row, items = svc.complete(db, distribution_id, actor)
    except AppError as err:
        # A refused completion of the caller's own draft is security-relevant
        # (attempted over-distribution), so it is recorded. 404s are not: they
        # would let the audit log record probes for other officers' ids.
        if err.code in ("STOCK_TOO_LOW", "INVALID_STATE"):
            audit.record(db, "distribution_complete", actor_id=actor.id, target=_target(distribution_id),
                         outcome="failure", details={"code": err.code})
        raise
    audit.record(db, "distribution_complete", actor_id=actor.id, target=_target(row.id),
                 details={"from": "draft", "to": row.status, "beneficiary_id": row.beneficiary_id,
                          "items": _lines(items), "total_quantity": sum(li.quantity for li in items)})
    return svc.to_out(db, row)


# ---------------------------------------------------------------- signing (S-03)

@router.post("/{distribution_id}/signing-payload", response_model=SigningPayloadOut)
def signing_payload(distribution_id: int, db: Session = Depends(get_db), actor: User = Depends(can_distribute)):
    """Shows what signing would sign right now. Changes nothing, so it is not audited."""
    row = svc.get_own_or_404(db, actor, distribution_id)
    version, payload = ack_svc.preview(db, row)
    return SigningPayloadOut(version=version, payload=payload.decode("utf-8"))


@router.post("/{distribution_id}/sign", response_model=SignedDistributionOut)
def sign(
    distribution_id: int, body: SignRequest,
    db: Session = Depends(get_db), actor: User = Depends(can_distribute),
):
    try:
        row, ack = ack_svc.sign_distribution(db, distribution_id, body.password, actor)
    except AppError as err:
        # A refused signing of the caller's own distribution is security-relevant (wrong
        # password, revoked certificate); 404s are not recorded (they would log probes).
        if err.code in ("INVALID_STATE", "INVALID_CREDENTIALS", "CERTIFICATE_INVALID", "SIGNING_KEY_UNAVAILABLE"):
            audit.record(db, "distribution_sign", actor_id=actor.id, target=_target(distribution_id),
                         outcome="failure", details={"code": err.code})
        raise
    out = ack_svc.to_out(db, ack)
    # Ids, version and hashes only: never the password, the signature bytes or any PII.
    audit.record(db, "distribution_sign", actor_id=actor.id, target=_target(row.id),
                 details={"from": "completed", "to": row.status, "version": ack.version,
                          "certificate_serial": out.certificate_serial,
                          "payload_sha256": ack.payload_sha256})
    return SignedDistributionOut(distribution_id=row.id, status=row.status, signed_at=row.signed_at,
                                 acknowledgment=out)


@router.post("/{distribution_id}/corrections", response_model=AcknowledgmentOut, status_code=201)
def correct(
    distribution_id: int, body: CorrectionRequest,
    db: Session = Depends(get_db), actor: User = Depends(can_distribute),
):
    try:
        ack, before, after = ack_svc.correct_distribution(
            db, distribution_id, body.items, body.correction_reason, body.password, actor)
    except AppError as err:
        if err.code != "DISTRIBUTION_NOT_FOUND":
            audit.record(db, "acknowledgment_correct", actor_id=actor.id, target=_target(distribution_id),
                         outcome="failure", details={"code": err.code})
        raise
    # The reason is free text and could name a person: it stays on the row, not in the audit log.
    audit.record(db, "acknowledgment_correct", actor_id=actor.id, target=_target(distribution_id),
                 details={"version": ack.version, "from": before, "to": after,
                          "payload_sha256": ack.payload_sha256})
    return ack_svc.to_out(db, ack)


@router.get("/{distribution_id}/acknowledgments", response_model=list[AcknowledgmentOut])
def list_acknowledgments(distribution_id: int, db: Session = Depends(get_db), user: User = Depends(can_verify)):
    row = svc.get_visible_or_404(db, user, distribution_id)
    return [ack_svc.to_out(db, a) for a in ack_svc.acknowledgments_of(db, row.id)]
