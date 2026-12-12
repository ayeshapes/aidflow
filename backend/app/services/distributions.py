"""Distribution business rules (ticket S-02; called by api/distributions.py).

Lifecycle (Implementation Plan 3.4, migration 0004):

    draft --complete--> completed --sign (S-03)--> signed
      \\--cancel--> cancelled

Rules enforced here:
  * Only the field officer who created a distribution may see or change it
    (core.permissions.can_sign_distribution). Anything else is answered like a
    missing row: 404 DISTRIBUTION_NOT_FOUND (D8).
  * The beneficiary must be ACTIVE and ASSIGNED TO THE CALLER, when the draft is
    created and again when it is completed (it may have been reassigned or
    deactivated in between). Otherwise 404 BENEFICIARY_NOT_FOUND / 409.
  * Items must exist (404 ITEM_NOT_FOUND) and be active (409 INVALID_STATE).
  * Over-distribution: create and update refuse a line larger than the stock on
    hand right now (409 STOCK_TOO_LOW) so the officer hears early. That check
    is advisory, because a draft does not reserve stock. The binding check is
    in complete(): one stock.apply_movement(OUT) per line, each a conditional
    UPDATE ... WHERE quantity_on_hand >= :q. If ANY line is short the whole
    transaction is rolled back: no movement, no stock change, status stays
    draft. The CHECK quantity_on_hand >= 0 is the last line of defence.
  * Lines are processed in item_id order so two completions that share items
    lock the inventory rows in the same order (no deadlock).

Each write function does exactly one db.commit() (or rolls back); the router
calls audit.record after it returns. Distributions are never deleted.

HOOK FOR S-03 (signing). Signing needs a COMPLETED distribution and must not
move stock again; it only stores the acknowledgment and sets status 'signed'
and signed_at. `lines()` returns the items sorted by item_id, which is the
order the canonical payload (plan 5.2) uses. SIGNABLE_STATUS names the status
signing starts from.
"""
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.errors import AppError
from app.core.permissions import can_access_row, can_sign_distribution, restrict_to_own
from app.models import Beneficiary, Distribution, DistributionItem, InventoryItem, User
from app.schemas.distribution import (
    DistributionCancel, DistributionCreate, DistributionLineIn, DistributionOut, DistributionUpdate,
)
from app.services import stock
from app.services.beneficiaries import beneficiary_not_found
from app.services.items import item_not_found

CAPABILITY = "sign_distribution"
SIGNABLE_STATUS = "completed"  # S-03 signs from here
MOVEMENT_REASON = "distribution"


def distribution_not_found() -> AppError:
    # Same answer for "does not exist" and "not yours" (D8).
    return AppError(404, "DISTRIBUTION_NOT_FOUND", "Distribution not found")


def _not_draft(action: str, status: str) -> AppError:
    return AppError(409, "INVALID_STATE", f"A {status} distribution cannot be {action}; it must be draft")


# ---------------------------------------------------------------- reading

def get_own_or_404(db: Session, user: User, distribution_id: int, *, lock: bool = False) -> Distribution:
    stmt = select(Distribution).where(Distribution.id == distribution_id)
    if lock:
        stmt = stmt.with_for_update()
    row = db.scalar(stmt)
    if row is None or not can_sign_distribution(user, row):
        raise distribution_not_found()
    return row


def get_visible_or_404(db: Session, user: User, distribution_id: int) -> Distribution:
    """Read access for anyone who may VERIFY signatures: a field officer only for their own
    distribution (404 otherwise, D8); admin and auditor for any."""
    row = db.scalar(select(Distribution).where(Distribution.id == distribution_id))
    if row is None or not can_access_row(user, "verify_distribution_signature", row, "officer_id"):
        raise distribution_not_found()
    return row


def lines(db: Session, distribution_id: int) -> list[DistributionItem]:
    """The lines of one distribution, sorted by item_id (canonical order)."""
    return list(db.scalars(
        select(DistributionItem)
        .where(DistributionItem.distribution_id == distribution_id)
        .order_by(DistributionItem.item_id)
    ))


def to_out(db: Session, row: Distribution) -> DistributionOut:
    return DistributionOut(
        id=row.id, beneficiary_id=row.beneficiary_id, officer_id=row.officer_id, status=row.status,
        items=[{"item_id": li.item_id, "quantity": li.quantity} for li in lines(db, row.id)],
        created_at=row.created_at, completed_at=row.completed_at, signed_at=row.signed_at,
        cancelled_at=row.cancelled_at, cancel_reason=row.cancel_reason,
    )


def distributions_query(user: User, beneficiary_id: int | None = None, status: str | None = None):
    """Own rows only for a field officer; nothing for a role without the capability."""
    stmt = restrict_to_own(select(Distribution), user, "verify_distribution_signature", Distribution.officer_id)
    if beneficiary_id is not None:
        stmt = stmt.where(Distribution.beneficiary_id == beneficiary_id)
    if status is not None:
        stmt = stmt.where(Distribution.status == status)
    return stmt.order_by(Distribution.id.desc())


# ---------------------------------------------------------------- checks

def _own_active_beneficiary(db: Session, actor: User, beneficiary_id: int) -> Beneficiary:
    row = db.scalar(select(Beneficiary).where(Beneficiary.id == beneficiary_id).with_for_update())
    # Explicit and fail-closed: only the officer the person is assigned to.
    if row is None or row.assigned_officer_id is None or row.assigned_officer_id != actor.id:
        raise beneficiary_not_found()
    if row.status != "active":
        raise AppError(409, "INVALID_STATE", "Nothing can be distributed to an inactive beneficiary")
    return row


def _check_items(db: Session, wanted: dict[int, int], *, check_stock: bool) -> None:
    """wanted: item_id -> quantity. Items must exist and be active; with
    check_stock, each quantity must be on hand now (advisory, see module doc)."""
    found = {
        item.id: item
        for item in db.scalars(
            select(InventoryItem).where(InventoryItem.id.in_(sorted(wanted)))
            .order_by(InventoryItem.id).with_for_update()
        )
    }
    if any(i not in found for i in wanted):
        raise item_not_found()
    if any(found[i].status != "active" for i in wanted):
        raise AppError(409, "INVALID_STATE", "An inactive item cannot be distributed")
    if check_stock and any(found[i].quantity_on_hand < q for i, q in wanted.items()):
        raise AppError(409, "STOCK_TOO_LOW", "Not enough stock for this distribution")


def _wanted(items: list[DistributionLineIn]) -> dict[int, int]:
    return {line.item_id: line.quantity for line in items}


def _add_lines(db: Session, distribution_id: int, wanted: dict[int, int]) -> None:
    for item_id in sorted(wanted):
        db.add(DistributionItem(distribution_id=distribution_id, item_id=item_id, quantity=wanted[item_id]))


# ---------------------------------------------------------------- writing

def create(db: Session, data: DistributionCreate, actor: User) -> Distribution:
    try:
        beneficiary = _own_active_beneficiary(db, actor, data.beneficiary_id)
        wanted = _wanted(data.items)
        _check_items(db, wanted, check_stock=True)
        row = Distribution(beneficiary_id=beneficiary.id, officer_id=actor.id, status="draft")
        db.add(row)
        db.flush()
        _add_lines(db, row.id, wanted)
        db.commit()
    except Exception:
        db.rollback()
        raise
    db.refresh(row)
    return row


def update_items(db: Session, distribution_id: int, data: DistributionUpdate, actor: User) -> Distribution:
    try:
        row = get_own_or_404(db, actor, distribution_id, lock=True)
        if row.status != "draft":
            raise _not_draft("changed", row.status)
        _own_active_beneficiary(db, actor, row.beneficiary_id)
        wanted = _wanted(data.items)
        _check_items(db, wanted, check_stock=True)
        # Lines of a draft are not part of any ledger, so replacing them is
        # allowed (database_schema.md: "lines change only while draft").
        for line in lines(db, row.id):
            db.delete(line)
        db.flush()
        _add_lines(db, row.id, wanted)
        db.commit()
    except Exception:
        db.rollback()
        raise
    db.refresh(row)
    return row


def cancel(db: Session, distribution_id: int, data: DistributionCancel, actor: User) -> tuple[Distribution, str]:
    """draft -> cancelled. A completed distribution is NOT cancelled here: stock
    has moved, so undoing it is a correction (D13, ticket S-03)."""
    try:
        row = get_own_or_404(db, actor, distribution_id, lock=True)
        old = row.status
        if old != "draft":
            raise _not_draft("cancelled", old)
        row.status = "cancelled"
        row.cancelled_at = datetime.now(timezone.utc)
        row.cancel_reason = data.reason
        db.commit()
    except Exception:
        db.rollback()
        raise
    db.refresh(row)
    return row, old


def complete(db: Session, distribution_id: int, actor: User) -> tuple[Distribution, list[DistributionItem]]:
    """draft -> completed: one OUT movement per line and the status change in ONE
    commit. Any failure (STOCK_TOO_LOW on any line, item switched off,
    beneficiary reassigned) rolls everything back and stock is unchanged."""
    try:
        row = get_own_or_404(db, actor, distribution_id, lock=True)
        if row.status != "draft":
            raise _not_draft("completed", row.status)
        _own_active_beneficiary(db, actor, row.beneficiary_id)
        current = lines(db, row.id)
        if not current:  # cannot happen through the API (>= 1 line); fail closed
            raise AppError(409, "INVALID_STATE", "A distribution with no lines cannot be completed")
        _check_items(db, {li.item_id: li.quantity for li in current}, check_stock=False)
        for li in current:  # item_id order
            # Looked up at call time, so tests can inject a failure on one line.
            stock.apply_movement(db, li.item_id, "OUT", li.quantity, reason=MOVEMENT_REASON,
                                 user_id=actor.id, reference_id=row.id)
        row.status = "completed"
        row.completed_at = datetime.now(timezone.utc)
        db.commit()
    except Exception:
        db.rollback()
        raise
    db.refresh(row)
    return row, current
