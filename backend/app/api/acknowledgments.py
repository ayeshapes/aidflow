"""Acknowledgment verification (ticket S-03).

POST /acknowledgments/{id}/verify (capability verify_distribution_signature: admin, auditor, and a
field officer for their own distributions; anyone else gets 404, D8). Returns 200 with the result
in both cases (D9) and writes an audit entry, outcome failure when anything does not check out.
The payload holds the beneficiary by id only, so no PII is involved.
"""
from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.core.permissions import require_capability
from app.db.session import get_db
from app.models import Acknowledgment, User
from app.schemas.acknowledgment import VerifyOut
from app.services import acknowledgments as ack_svc
from app.services import audit
from app.services import distributions as dist_svc

router = APIRouter(prefix="/acknowledgments", tags=["acknowledgments"])
can_verify = require_capability("verify_distribution_signature")


@router.post("/{acknowledgment_id}/verify", response_model=VerifyOut)
def verify(acknowledgment_id: int, db: Session = Depends(get_db), user: User = Depends(can_verify)):
    ack = db.get(Acknowledgment, acknowledgment_id)
    if ack is None:
        raise ack_svc.ack_not_found()
    try:
        dist_svc.get_visible_or_404(db, user, ack.distribution_id)  # field officer: own only
    except Exception:
        raise ack_svc.ack_not_found() from None
    result = ack_svc.verify(db, ack)
    ok = result.signature_valid and result.payload_hash_match and result.certificate_status == "valid" \
        and result.previous_version_linked
    audit.record(db, "acknowledgment_verify", actor_id=user.id, target=f"acknowledgment:{ack.id}",
                 outcome="success" if ok else "failure",
                 details={"distribution_id": ack.distribution_id, "version": ack.version,
                          "signature_valid": result.signature_valid,
                          "payload_hash_match": result.payload_hash_match,
                          "certificate_status": result.certificate_status,
                          "previous_version_linked": result.previous_version_linked})
    return result
