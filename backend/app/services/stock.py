"""Stock ledger (owner: Inventory stream). The ONLY code that changes
inventory_items.quantity_on_hand (AGENTS.md sections 9 and 10, decision D1).

    apply_movement(db, item_id, movement_type, quantity, *, reason, user_id,
                   reference_id=None, note=None) -> None

* IN adds `quantity`.
* OUT is one conditional UPDATE ... WHERE quantity_on_hand >= :q, so stock can
  never go negative, even with two requests at once. If no row changed the item
  is missing (404 ITEM_NOT_FOUND) or stock is too low (409 STOCK_TOO_LOW).
* It inserts the stock_movements row (append-only) and NEVER commits: the
  caller commits once, so a failure on any line rolls the whole request back.
* Wrong arguments are a programming error and raise ValueError.

Callers here: receive_purchase (POST /purchases/{id}/receive) and
create_adjustment (POST /inventory/adjustments). Distributions call
apply_movement(db, item_id, "OUT", qty, reason="distribution",
user_id=..., reference_id=distribution.id) and commit themselves.
"""
from datetime import date, datetime, time, timedelta, timezone

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.core.errors import AppError
from app.models import InventoryItem, Purchase, PurchaseItem, StockMovement, User
from app.models.stock_movement import MOVEMENT_REASONS
from app.schemas.stock import AdjustmentCreate, DamageCreate, DonationReceiptCreate
from app.services import donations as donations_svc
from app.services import purchases as purchases_svc
from app.services.items import get_item_or_404, item_not_found

MOVEMENT_TYPES = ("IN", "OUT")
ADJUSTMENT_REASON = "adjustment_count"


def _stock_too_low() -> AppError:
    return AppError(409, "STOCK_TOO_LOW", "Not enough stock for this movement")


def _check_args(movement_type, quantity, reason) -> None:
    if movement_type not in MOVEMENT_TYPES:
        raise ValueError(f"movement_type must be one of {MOVEMENT_TYPES}")
    # bool is a subclass of int; refuse it explicitly.
    if type(quantity) is not int or quantity <= 0:
        raise ValueError("quantity must be an integer greater than 0")
    if reason not in MOVEMENT_REASONS:
        raise ValueError(f"reason must be one of {MOVEMENT_REASONS}")


def _apply(
    db: Session, item_id: int, movement_type: str, quantity: int, *,
    reason: str, user_id: int, reference_id: int | None = None, note: str | None = None,
) -> StockMovement:
    _check_args(movement_type, quantity, reason)
    stmt = update(InventoryItem).where(InventoryItem.id == item_id)
    if movement_type == "IN":
        stmt = stmt.values(quantity_on_hand=InventoryItem.quantity_on_hand + quantity)
    else:
        stmt = stmt.where(InventoryItem.quantity_on_hand >= quantity).values(
            quantity_on_hand=InventoryItem.quantity_on_hand - quantity
        )
    result = db.execute(stmt.execution_options(synchronize_session="fetch"))
    if result.rowcount == 0:
        exists = db.scalar(select(InventoryItem.id).where(InventoryItem.id == item_id))
        raise item_not_found() if exists is None else _stock_too_low()
    movement = StockMovement(
        item_id=item_id, movement_type=movement_type, quantity=quantity, reason=reason,
        reference_id=reference_id, note=note, user_id=user_id,
    )
    db.add(movement)
    db.flush()
    return movement


def apply_movement(
    db: Session, item_id: int, movement_type: str, quantity: int, *,
    reason: str, user_id: int, reference_id: int | None = None, note: str | None = None,
) -> None:
    """Change stock by one movement and record it. The caller commits."""
    _apply(db, item_id, movement_type, quantity, reason=reason, user_id=user_id,
           reference_id=reference_id, note=note)


# ---------- goods receipt ----------

def receive_purchase(db: Session, purchase_id: int, actor: User) -> tuple[Purchase, str, list[PurchaseItem]]:
    """ordered -> received: one IN movement per line and the status change, in
    ONE commit. Returns the purchase, the old status and the lines."""
    try:
        purchase = purchases_svc.get_purchase_or_404(db, purchase_id, lock=True)
        old = purchase.status
        if old != "ordered":
            raise AppError(409, "PURCHASE_NOT_RECEIVABLE",
                           f"A {old} purchase cannot be received; it must be ordered")
        lines = list(db.scalars(
            select(PurchaseItem).where(PurchaseItem.purchase_id == purchase.id).order_by(PurchaseItem.id)
        ))
        for line in lines:
            # Looked up at call time, so tests can inject a failure on one line.
            apply_movement(db, line.item_id, "IN", line.quantity, reason="purchase_receipt",
                           user_id=actor.id, reference_id=purchase.id)
        purchase.status = "received"
        purchase.received_at = datetime.now(timezone.utc)
        purchase.received_by = actor.id
        db.commit()
    except Exception:
        db.rollback()
        raise
    db.refresh(purchase)
    return purchase, old, lines


# ---------- manual adjustments ----------

def create_adjustment(db: Session, data: AdjustmentCreate, actor: User) -> StockMovement:
    """A counted correction (reason adjustment_count, written note required).
    The item row is locked so it cannot be switched off before the commit."""
    try:
        item = get_item_or_404(db, data.item_id, lock=True)
        if item.status != "active":
            raise AppError(409, "INVALID_STATE", "Stock of an inactive item cannot be adjusted")
        movement = _apply(db, item.id, "IN" if data.direction == "in" else "OUT", data.quantity,
                          reason=ADJUSTMENT_REASON, user_id=actor.id, note=data.note)
        db.commit()
    except Exception:
        db.rollback()
        raise
    db.refresh(movement)
    return movement


def create_donation_receipt(db: Session, data: DonationReceiptCreate, actor: User) -> StockMovement:
    """IN movement for goods of a recorded in-kind donation (D11). The donation and the item
    rows are locked so neither can be voided or switched off before the commit. A donation
    can be received more than once (one call per item or delivery)."""
    try:
        donation = donations_svc.get_donation_or_404(db, data.donation_id, lock=True)
        if donation.donation_type != "in_kind":
            raise AppError(409, "INVALID_STATE", "Only an in-kind donation can be received into stock")
        if donation.status != "recorded":
            raise AppError(409, "INVALID_STATE", "A void donation cannot be received into stock")
        item = get_item_or_404(db, data.item_id, lock=True)
        if item.status != "active":
            raise AppError(409, "INVALID_STATE", "Stock of an inactive item cannot be changed")
        movement = _apply(db, item.id, "IN", data.quantity, reason="donation_receipt",
                          user_id=actor.id, reference_id=donation.id, note=data.note)
        db.commit()
    except Exception:
        db.rollback()
        raise
    db.refresh(movement)
    return movement


def create_damage_adjustment(db: Session, data: DamageCreate, actor: User) -> StockMovement:
    """OUT movement for damaged or spoiled stock (reason adjustment_damage, no reference).
    409 STOCK_TOO_LOW if there is less than that on hand."""
    try:
        item = get_item_or_404(db, data.item_id, lock=True)
        if item.status != "active":
            raise AppError(409, "INVALID_STATE", "Stock of an inactive item cannot be adjusted")
        movement = _apply(db, item.id, "OUT", data.quantity, reason="adjustment_damage",
                          user_id=actor.id, note=data.note)
        db.commit()
    except Exception:
        db.rollback()
        raise
    db.refresh(movement)
    return movement


# ---------- reads ----------

def movements_query(
    item_id: int | None = None,
    movement_type: str | None = None,
    reason: str | None = None,
    created_from: date | None = None,
    created_to: date | None = None,
):
    """Newest first (created_at, then id to break ties)."""
    stmt = select(StockMovement)
    if item_id is not None:
        stmt = stmt.where(StockMovement.item_id == item_id)
    if movement_type is not None:
        stmt = stmt.where(StockMovement.movement_type == movement_type)
    if reason is not None:
        stmt = stmt.where(StockMovement.reason == reason)
    if created_from is not None:
        start = datetime.combine(created_from, time.min, tzinfo=timezone.utc)
        stmt = stmt.where(StockMovement.created_at >= start)
    if created_to is not None:
        end = datetime.combine(created_to + timedelta(days=1), time.min, tzinfo=timezone.utc)
        stmt = stmt.where(StockMovement.created_at < end)
    return stmt.order_by(StockMovement.created_at.desc(), StockMovement.id.desc())
