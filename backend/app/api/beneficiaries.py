"""Beneficiaries (ticket S-01): register, list, read one, assign, edit, deactivate.

Capabilities (core/permissions.py): register_beneficiary (admin, field),
assign_beneficiary (admin), view_beneficiary (admin, auditor; field own only).
Every response passes through services.beneficiaries.to_out, which redacts PII
by role. No DELETE route. PATCH needs register_beneficiary (a field officer reaches
only their own rows); POST /{id}/deactivate needs assign_beneficiary (admin only).
"""
from typing import Literal

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.core.errors import AppError
from app.core.permissions import require_capability
from app.db.session import get_db
from app.models import User
from app.schemas.beneficiary import (
    BeneficiaryAssign, BeneficiaryCreate, BeneficiaryOut, BeneficiaryUpdate,
)
from app.schemas.pagination import Page
from app.services import audit
from app.services import beneficiaries as svc
from app.services.pagination import PageParams, paginate

can_view = require_capability("view_beneficiary")
can_register = require_capability("register_beneficiary")
can_assign = require_capability("assign_beneficiary")

router = APIRouter(prefix="/beneficiaries", tags=["beneficiaries"])


@router.post("", response_model=BeneficiaryOut, status_code=201)
def register(body: BeneficiaryCreate, db: Session = Depends(get_db), actor: User = Depends(can_register)):
    row = svc.register(db, body, actor)
    # Ids only: never a name, id number, phone or address in the audit log.
    audit.record(db, "beneficiary_register", actor_id=actor.id, target=f"beneficiary:{row.id}",
                 details={"assigned_officer_id": row.assigned_officer_id})
    return svc.to_out(actor, row)


@router.get("", response_model=Page[BeneficiaryOut])
def list_beneficiaries(
    params: PageParams = Depends(),
    region: str | None = Query(None, min_length=1, max_length=60),
    status: Literal["active", "inactive"] | None = Query(None),
    assigned_officer_id: int | None = Query(None, ge=1),
    db: Session = Depends(get_db),
    user: User = Depends(can_view),
):
    # Lists are not audited (D10); they are scoped (field: own) and redacted.
    result = paginate(db, svc.beneficiaries_query(user, region, status, assigned_officer_id),
                      params.page, params.page_size)
    result["items"] = [svc.to_out(user, row) for row in result["items"]]
    return result


@router.get("/{beneficiary_id}", response_model=BeneficiaryOut)
def get_one(beneficiary_id: int, db: Session = Depends(get_db), user: User = Depends(can_view)):
    row = svc.get_visible_or_404(db, user, beneficiary_id)
    try:
        out = svc.to_out(user, row)
    except AppError as exc:
        # SEC-05: stored ciphertext failed its integrity check. Record it (ids
        # and the error code only) so tampering leaves a trace, then refuse.
        if exc.code == "DECRYPTION_FAILED":
            audit.record(db, "beneficiary_view", actor_id=user.id, target=f"beneficiary:{row.id}",
                         outcome="failure", details={"error": exc.code})
        raise
    # Reading one beneficiary can return PII, so it is audited (D10).
    audit.record(db, "beneficiary_view", actor_id=user.id, target=f"beneficiary:{row.id}")
    return out


@router.post("/{beneficiary_id}/assign", response_model=BeneficiaryOut)
def assign(
    beneficiary_id: int, body: BeneficiaryAssign,
    db: Session = Depends(get_db), actor: User = Depends(can_assign),
):
    row, previous = svc.assign(db, beneficiary_id, body, actor)
    audit.record(db, "beneficiary_assign", actor_id=actor.id, target=f"beneficiary:{row.id}",
                 details={"officer_id": row.assigned_officer_id, "previous_officer_id": previous})
    return svc.to_out(actor, row)


@router.patch("/{beneficiary_id}", response_model=BeneficiaryOut)
def update(
    beneficiary_id: int, body: BeneficiaryUpdate,
    db: Session = Depends(get_db), actor: User = Depends(can_register),
):
    row, fields = svc.update(db, beneficiary_id, body, actor)
    # Field names only: never a value.
    audit.record(db, "beneficiary_update", actor_id=actor.id, target=f"beneficiary:{row.id}",
                 details={"fields": fields})
    return svc.to_out(actor, row)


@router.post("/{beneficiary_id}/deactivate", response_model=BeneficiaryOut)
def deactivate(beneficiary_id: int, db: Session = Depends(get_db), actor: User = Depends(can_assign)):
    row = svc.deactivate(db, beneficiary_id, actor)
    audit.record(db, "beneficiary_deactivate", actor_id=actor.id, target=f"beneficiary:{row.id}",
                 details={"assigned_officer_id": row.assigned_officer_id})
    return svc.to_out(actor, row)
