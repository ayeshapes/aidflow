"""Donors: read needs view_donations, write needs edit_donations. No DELETE route:
donors are switched off with POST /{id}/deactivate (status column), never removed."""
from typing import Literal

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.core.permissions import require_capability
from app.db.session import get_db
from app.models import User
from app.schemas.donor import DonorCreate, DonorOut, DonorUpdate
from app.schemas.lifecycle import DeactivateRequest
from app.schemas.pagination import Page
from app.services import audit
from app.services import donations as svc
from app.services.pagination import PageParams, paginate

can_view = require_capability("view_donations")
can_edit = require_capability("edit_donations")

router = APIRouter(prefix="/donors", tags=["donors"])


@router.post("", response_model=DonorOut, status_code=201)
def create(body: DonorCreate, db: Session = Depends(get_db), actor: User = Depends(can_edit)):
    donor = svc.create_donor(db, body, actor)
    audit.record(
        db, "donor_create", actor_id=actor.id, target=f"donor:{donor.id}",
        details={"donor_type": donor.donor_type},  # no contact details in the log
    )
    return donor


@router.get("", response_model=Page[DonorOut])
def list_donors(
    params: PageParams = Depends(),
    status: Literal["active", "inactive"] | None = Query(None),
    q: str | None = Query(None, max_length=120),
    db: Session = Depends(get_db),
    _: User = Depends(can_view),
):
    return paginate(db, svc.donors_query(status, q), params.page, params.page_size)


@router.get("/{donor_id}", response_model=DonorOut)
def get_one(donor_id: int, db: Session = Depends(get_db), _: User = Depends(can_view)):
    return svc.get_donor_or_404(db, donor_id)


@router.patch("/{donor_id}", response_model=DonorOut)
def update(
    donor_id: int, body: DonorUpdate,
    db: Session = Depends(get_db), actor: User = Depends(can_edit),
):
    donor, fields = svc.update_donor(db, donor_id, body)
    audit.record(
        db, "donor_update", actor_id=actor.id, target=f"donor:{donor.id}",
        details={"fields": fields},  # names only, not the new values
    )
    return donor


@router.post("/{donor_id}/deactivate", response_model=DonorOut)
def deactivate(
    donor_id: int, body: DeactivateRequest,
    db: Session = Depends(get_db), actor: User = Depends(can_edit),
):
    donor = svc.deactivate_donor(db, donor_id)
    audit.record(
        db, "donor_deactivate", actor_id=actor.id, target=f"donor:{donor.id}",
        details={"reason": body.reason},  # the reason only, no contact details
    )
    return donor
