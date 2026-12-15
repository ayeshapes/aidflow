"""Purchase order rules (called by api/purchases.py).

Lifecycle (model CHECK ck_purchases_status): draft -> ordered (/order);
draft or ordered -> cancelled (/cancel). ordered -> received is task R4 and is
not built here. Only a draft can be edited. Any other change is 409 INVALID_STATE.
Nothing is ever deleted; the only rows removed are lines of a DRAFT purchase
when PATCH replaces its line list.

total_amount is computed here from the lines (sum of quantity x unit_price) and
is never taken from a client. Each write does exactly one db.commit(); the
router calls audit.record after it returns.
"""
from datetime import date, datetime, timezone
from decimal import Decimal

from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.errors import AppError
from app.models import Donation, InventoryItem, Purchase, PurchaseItem, Supplier, User
from app.schemas.purchase import PurchaseCancel, PurchaseCreate, PurchaseLineIn, PurchaseUpdate
from app.services.items import item_not_found
from app.services.suppliers import supplier_not_found

# Allowed status changes from this module. Anything not listed is 409 INVALID_STATE.
PURCHASE_TRANSITIONS = {
    ("draft", "ordered"),
    ("draft", "cancelled"),
    ("ordered", "cancelled"),
}
MAX_TOTAL = Decimal("9999999999.99")  # NUMERIC(12,2)
CENT = Decimal("0.01")


def _purchase_not_found() -> AppError:
    return AppError(404, "PURCHASE_NOT_FOUND", "Purchase not found")


def get_purchase_or_404(db: Session, purchase_id: int, *, lock: bool = False) -> Purchase:
    stmt = select(Purchase).where(Purchase.id == purchase_id)
    if lock:
        stmt = stmt.with_for_update()
    purchase = db.scalar(stmt)
    if purchase is None:
        raise _purchase_not_found()
    return purchase


def compute_total(lines: list[PurchaseLineIn]) -> Decimal:
    total = sum((line.unit_price * line.quantity for line in lines), Decimal("0"))
    total = total.quantize(CENT)
    if total > MAX_TOTAL:
        raise AppError(422, "VALIDATION_ERROR", "Validation failed: total_amount is too large")
    return total


def _check_items(db: Session, lines: list[PurchaseLineIn]) -> None:
    """Every line's item must exist (404) and be active (409). Rows are locked so
    an item cannot be switched off between this check and the commit."""
    ids = [line.item_id for line in lines]
    found = {
        item.id: item
        for item in db.scalars(
            select(InventoryItem).where(InventoryItem.id.in_(ids)).with_for_update()
        )
    }
    if any(i not in found for i in ids):
        raise item_not_found()
    if any(found[i].status != "active" for i in ids):
        raise AppError(409, "INVALID_STATE", "An inactive item cannot be purchased")


def _add_lines(db: Session, purchase_id: int, lines: list[PurchaseLineIn]) -> None:
    for line in lines:
        db.add(PurchaseItem(purchase_id=purchase_id, item_id=line.item_id,
                            quantity=line.quantity, unit_price=line.unit_price))


def _check_donation(db: Session, donation_id: int | None) -> None:
    """The linked donation must exist and must not be void (open question Q13): 422."""
    if donation_id is None:
        return
    donation = db.scalar(select(Donation).where(Donation.id == donation_id).with_for_update())
    if donation is None:
        raise AppError(422, "VALIDATION_ERROR", "Validation failed: donation_id does not exist")
    if donation.status == "void":
        raise AppError(422, "VALIDATION_ERROR",
                       "Validation failed: a void donation cannot be linked to a purchase")


def create_purchase(db: Session, data: PurchaseCreate, actor: User) -> Purchase:
    supplier = db.scalar(select(Supplier).where(Supplier.id == data.supplier_id).with_for_update())
    if supplier is None:
        raise supplier_not_found()
    if supplier.status != "active":
        raise AppError(409, "INVALID_STATE", "An inactive supplier cannot receive purchases")
    _check_items(db, data.items)
    _check_donation(db, data.donation_id)
    total = compute_total(data.items)
    if db.scalar(select(Purchase.id).where(Purchase.reference_no == data.reference_no)) is not None:
        raise AppError(409, "DUPLICATE", "A purchase with this reference_no already exists")
    purchase = Purchase(
        supplier_id=supplier.id,
        donation_id=data.donation_id,
        reference_no=data.reference_no,
        status="draft",
        total_amount=total,
        ordered_on=data.ordered_on,
        created_by=actor.id,
    )
    db.add(purchase)
    try:
        db.flush()
        _add_lines(db, purchase.id, data.items)
        db.commit()
    except IntegrityError:  # a concurrent insert of the same reference_no
        db.rollback()
        raise AppError(409, "DUPLICATE", "A purchase with this reference_no already exists") from None
    db.refresh(purchase)
    return purchase


def update_purchase(db: Session, purchase_id: int, data: PurchaseUpdate) -> tuple[Purchase, list[str]]:
    purchase = get_purchase_or_404(db, purchase_id, lock=True)
    if purchase.status != "draft":
        raise AppError(409, "INVALID_STATE", f"A {purchase.status} purchase cannot be edited")
    fields = sorted(data.model_fields_set)
    if "ordered_on" in data.model_fields_set:
        purchase.ordered_on = data.ordered_on
    if data.items is not None:
        _check_items(db, data.items)
        purchase.total_amount = compute_total(data.items)
        # Draft lines are working data, not a record: replace them all.
        db.execute(delete(PurchaseItem).where(PurchaseItem.purchase_id == purchase.id))
        db.flush()
        _add_lines(db, purchase.id, data.items)
    db.commit()
    db.refresh(purchase)
    return purchase, fields


def _transition(db: Session, purchase_id: int, new: str, verb: str) -> tuple[Purchase, str]:
    purchase = get_purchase_or_404(db, purchase_id, lock=True)
    old = purchase.status
    if (old, new) not in PURCHASE_TRANSITIONS:
        raise AppError(409, "INVALID_STATE", f"A {old} purchase cannot be {verb}")
    purchase.status = new
    return purchase, old


def order_purchase(db: Session, purchase_id: int) -> tuple[Purchase, str]:
    """draft -> ordered. ordered_on defaults to today (UTC) if it was not set."""
    purchase, old = _transition(db, purchase_id, "ordered", "ordered")
    if purchase.ordered_on is None:
        purchase.ordered_on = datetime.now(timezone.utc).date()
    db.commit()
    db.refresh(purchase)
    return purchase, old


def cancel_purchase(db: Session, purchase_id: int, data: PurchaseCancel) -> tuple[Purchase, str]:
    """draft or ordered -> cancelled. The model has no reason column, so the
    reason is kept in the audit entry only (see api_contracts.md)."""
    purchase, old = _transition(db, purchase_id, "cancelled", "cancelled")
    db.commit()
    db.refresh(purchase)
    return purchase, old


def purchases_query(
    supplier_id: int | None = None,
    status: str | None = None,
    ordered_from: date | None = None,
    ordered_to: date | None = None,
):
    stmt = select(Purchase)
    if supplier_id is not None:
        stmt = stmt.where(Purchase.supplier_id == supplier_id)
    if status is not None:
        stmt = stmt.where(Purchase.status == status)
    if ordered_from is not None:
        stmt = stmt.where(Purchase.ordered_on >= ordered_from)
    if ordered_to is not None:
        stmt = stmt.where(Purchase.ordered_on <= ordered_to)
    return stmt.order_by(Purchase.id)


def with_lines(db: Session, purchases: list[Purchase]) -> list[dict]:
    """Purchase rows plus their lines (one query for the whole page), shaped for
    PurchaseOut. The model has no relationship(), so lines are loaded here."""
    ids = [p.id for p in purchases]
    lines: dict[int, list[PurchaseItem]] = {i: [] for i in ids}
    if ids:
        for line in db.scalars(
            select(PurchaseItem).where(PurchaseItem.purchase_id.in_(ids)).order_by(PurchaseItem.id)
        ):
            lines[line.purchase_id].append(line)
    out = []
    for p in purchases:
        row = {c.name: getattr(p, c.name) for c in Purchase.__table__.columns}
        row["items"] = lines[p.id]
        out.append(row)
    return out


def money_text(value: Decimal) -> str:
    """Money for audit details: a two-place string, never a float."""
    return f"{value:.2f}"
