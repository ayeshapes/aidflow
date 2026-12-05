"""Donations: read needs view_donations, write needs edit_donations.

Lifecycle: recorded -> void (POST /{id}/cancel). PATCH edits the notes
(`description`) only. No DELETE route: donations are voided, never removed.
"""
from datetime import date
from typing import Literal

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.core.permissions import require_capability
from app.db.session import get_db
from app.models import User
from app.schemas.donation import DonationCancel, DonationCreate, DonationNotesUpdate, DonationOut
from app.schemas.pagination import Page
from app.services import audit
from app.services import donations as svc
from app.services.pagination import PageParams, paginate

can_view = require_capability("view_donations")
can_edit = require_capability("edit_donations")

router = APIRouter(prefix="/donations", tags=["donations"])


@router.post("", response_model=DonationOut, status_code=201)
def create(body: DonationCreate, db: Session = Depends(get_db), actor: User = Depends(can_edit)):
    donation = svc.create_donation(db, body, actor)
    audit.record(
        db, "donation_create", actor_id=actor.id, target=f"donation:{donation.id}",
        details={
            "donor_id": donation.donor_id,
            "donation_type": donation.donation_type,
            "amount": svc.amount_text(donation),
        },
    )
    return donation


@router.get("", response_model=Page[DonationOut])
def list_donations(
    params: PageParams = Depends(),
    donor_id: int | None = Query(None, gt=0),
    donation_type: Literal["cash", "in_kind"] | None = Query(None),
    status: Literal["recorded", "void"] | None = Query(None),
    received_from: date | None = Query(None, alias="from"),
    received_to: date | None = Query(None, alias="to"),
    db: Session = Depends(get_db),
    _: User = Depends(can_view),
):
    stmt = svc.donations_query(donor_id, donation_type, status, received_from, received_to)
    return paginate(db, stmt, params.page, params.page_size)


@router.get("/{donation_id}", response_model=DonationOut)
def get_one(donation_id: int, db: Session = Depends(get_db), _: User = Depends(can_view)):
    return svc.get_donation_or_404(db, donation_id)


@router.patch("/{donation_id}", response_model=DonationOut)
def update_notes(
    donation_id: int, body: DonationNotesUpdate,
    db: Session = Depends(get_db), actor: User = Depends(can_edit),
):
    donation = svc.update_donation_notes(db, donation_id, body)
    audit.record(
        db, "donation_update", actor_id=actor.id, target=f"donation:{donation.id}",
        details={"fields": ["description"]},
    )
    return donation


@router.post("/{donation_id}/cancel", response_model=DonationOut)
def cancel(
    donation_id: int, body: DonationCancel,
    db: Session = Depends(get_db), actor: User = Depends(can_edit),
):
    donation, old_status = svc.cancel_donation(db, donation_id, body)
    audit.record(
        db, "donation_cancel", actor_id=actor.id, target=f"donation:{donation.id}",
        details={"amount": svc.amount_text(donation), "from": old_status, "to": donation.status},
    )
    return donation
