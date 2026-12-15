"""Donor and donation business rules (called by api/donors.py and api/donations.py).

Each write function does exactly one db.commit(); the router calls
audit.record after it returns. Rows that a concurrent request could change are
read with with_for_update() (PostgreSQL row lock; SQLite in tests ignores it).

Donation lifecycle (model CHECK ck_donations_status): a donation is stored as
`recorded` when it is received, and the only transition is recorded -> void
(POST /donations/{id}/cancel). Nothing is ever deleted.
"""
from datetime import date

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.errors import AppError
from app.models import Donation, Donor, User
from app.schemas.donation import DonationCancel, DonationCreate, DonationNotesUpdate
from app.schemas.donor import DonorCreate, DonorUpdate

# Allowed status changes. Anything not listed is 409 INVALID_TRANSITION.
DONATION_TRANSITIONS = {("recorded", "void")}


def _donor_not_found() -> AppError:
    return AppError(404, "DONOR_NOT_FOUND", "Donor not found")


def _donation_not_found() -> AppError:
    return AppError(404, "DONATION_NOT_FOUND", "Donation not found")


# ---------- donors ----------

def get_donor_or_404(db: Session, donor_id: int, *, lock: bool = False) -> Donor:
    stmt = select(Donor).where(Donor.id == donor_id)
    if lock:
        stmt = stmt.with_for_update()
    donor = db.scalar(stmt)
    if donor is None:
        raise _donor_not_found()
    return donor


def create_donor(db: Session, data: DonorCreate, actor: User) -> Donor:
    donor = Donor(**data.model_dump(), status="active", created_by=actor.id)
    db.add(donor)
    db.commit()
    db.refresh(donor)
    return donor


def update_donor(db: Session, donor_id: int, data: DonorUpdate) -> tuple[Donor, list[str]]:
    donor = get_donor_or_404(db, donor_id, lock=True)
    if donor.status != "active":
        raise AppError(409, "INVALID_STATE", "An inactive donor cannot be edited")
    changes = data.model_dump(exclude_unset=True)
    for field, value in changes.items():
        setattr(donor, field, value)
    db.commit()
    db.refresh(donor)
    return donor, sorted(changes)


def deactivate_donor(db: Session, donor_id: int) -> Donor:
    """active -> inactive. An inactive donor cannot be edited or receive new donations."""
    donor = get_donor_or_404(db, donor_id, lock=True)
    if donor.status != "active":
        raise AppError(409, "INVALID_STATE", "The donor is already inactive")
    donor.status = "inactive"
    db.commit()
    db.refresh(donor)
    return donor


def donors_query(status: str | None = None, q: str | None = None):
    stmt = select(Donor)
    if status is not None:
        stmt = stmt.where(Donor.status == status)
    if q:
        # Case-insensitive "contains"; autoescape makes % and _ literal characters.
        stmt = stmt.where(func.lower(Donor.display_name).contains(q.lower(), autoescape=True))
    return stmt.order_by(Donor.id)


# ---------- donations ----------

def get_donation_or_404(db: Session, donation_id: int, *, lock: bool = False) -> Donation:
    stmt = select(Donation).where(Donation.id == donation_id)
    if lock:
        stmt = stmt.with_for_update()
    donation = db.scalar(stmt)
    if donation is None:
        raise _donation_not_found()
    return donation


def create_donation(db: Session, data: DonationCreate, actor: User) -> Donation:
    # Lock the donor so it cannot be switched off between this check and the insert.
    # A missing and an inactive donor give the same 404 (task requirement).
    donor = db.scalar(select(Donor).where(Donor.id == data.donor_id).with_for_update())
    if donor is None or donor.status != "active":
        raise _donor_not_found()
    donation = Donation(
        donor_id=donor.id,
        donation_type=data.donation_type,
        amount=data.amount,
        description=data.description,
        received_on=data.received_on,
        status="recorded",
        created_by=actor.id,
    )
    db.add(donation)
    db.commit()
    db.refresh(donation)
    return donation


def update_donation_notes(db: Session, donation_id: int, data: DonationNotesUpdate) -> Donation:
    donation = get_donation_or_404(db, donation_id, lock=True)
    if donation.status != "recorded":
        raise AppError(409, "INVALID_STATE", "A void donation cannot be edited")
    donation.description = data.description
    db.commit()
    db.refresh(donation)
    return donation


def cancel_donation(db: Session, donation_id: int, data: DonationCancel) -> tuple[Donation, str]:
    """recorded -> void. Returns the donation and the status it came from."""
    donation = get_donation_or_404(db, donation_id, lock=True)
    old = donation.status
    if (old, "void") not in DONATION_TRANSITIONS:
        raise AppError(409, "INVALID_TRANSITION", f"A {old} donation cannot be cancelled")
    donation.status = "void"
    donation.void_reason = data.reason
    db.commit()
    db.refresh(donation)
    return donation, old


def donations_query(
    donor_id: int | None = None,
    donation_type: str | None = None,
    status: str | None = None,
    received_from: date | None = None,
    received_to: date | None = None,
):
    stmt = select(Donation)
    if donor_id is not None:
        stmt = stmt.where(Donation.donor_id == donor_id)
    if donation_type is not None:
        stmt = stmt.where(Donation.donation_type == donation_type)
    if status is not None:
        stmt = stmt.where(Donation.status == status)
    if received_from is not None:
        stmt = stmt.where(Donation.received_on >= received_from)
    if received_to is not None:
        stmt = stmt.where(Donation.received_on <= received_to)
    return stmt.order_by(Donation.id)


def amount_text(donation: Donation) -> str | None:
    """Amount for audit details: a two-place string, never a float."""
    return None if donation.amount is None else f"{donation.amount:.2f}"
