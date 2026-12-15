"""Inventory item catalogue rules (called by api/items.py).

This module never changes quantity_on_hand: only services/stock.apply_movement
may (AGENTS.md section 9, decision D1). New items start at 0. Each write does
exactly one db.commit(); the router calls audit.record after it returns.
"""
from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.errors import AppError
from app.models import InventoryItem
from app.schemas.item import ItemCreate, ItemUpdate


def item_not_found() -> AppError:
    return AppError(404, "ITEM_NOT_FOUND", "Item not found")


def _duplicate() -> AppError:
    return AppError(409, "DUPLICATE", "An item with this SKU already exists")


def get_item_or_404(db: Session, item_id: int, *, lock: bool = False) -> InventoryItem:
    stmt = select(InventoryItem).where(InventoryItem.id == item_id)
    if lock:
        stmt = stmt.with_for_update()
    item = db.scalar(stmt)
    if item is None:
        raise item_not_found()
    return item


def create_item(db: Session, data: ItemCreate) -> InventoryItem:
    if db.scalar(select(InventoryItem.id).where(InventoryItem.sku == data.sku)) is not None:
        raise _duplicate()
    item = InventoryItem(**data.model_dump(), quantity_on_hand=0, status="active")
    db.add(item)
    try:
        db.commit()
    except IntegrityError:  # a concurrent insert of the same SKU
        db.rollback()
        raise _duplicate() from None
    db.refresh(item)
    return item


def update_item(db: Session, item_id: int, data: ItemUpdate) -> tuple[InventoryItem, list[str]]:
    item = get_item_or_404(db, item_id, lock=True)
    if item.status != "active":
        raise AppError(409, "INVALID_STATE", "An inactive item cannot be edited")
    changes = data.model_dump(exclude_unset=True)
    for field, value in changes.items():
        setattr(item, field, value)
    db.commit()
    db.refresh(item)
    return item, sorted(changes)


def deactivate_item(db: Session, item_id: int) -> InventoryItem:
    """active -> inactive. Stock on hand is untouched; an inactive item cannot be edited,
    purchased, distributed or adjusted."""
    item = get_item_or_404(db, item_id, lock=True)
    if item.status != "active":
        raise AppError(409, "INVALID_STATE", "The item is already inactive")
    item.status = "inactive"
    db.commit()
    db.refresh(item)
    return item


def items_query(status: str | None = None, q: str | None = None, low_stock: bool = False):
    stmt = select(InventoryItem)
    if status is not None:
        stmt = stmt.where(InventoryItem.status == status)
    if q:
        needle = q.lower()
        stmt = stmt.where(or_(
            func.lower(InventoryItem.name).contains(needle, autoescape=True),
            func.lower(InventoryItem.sku).contains(needle, autoescape=True),
        ))
    if low_stock:
        # "Low" means at or below the reorder level.
        stmt = stmt.where(InventoryItem.quantity_on_hand <= InventoryItem.reorder_level)
    return stmt.order_by(InventoryItem.id)
