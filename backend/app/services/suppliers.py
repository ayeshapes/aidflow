"""Supplier business rules (called by api/suppliers.py).

Each write function does exactly one db.commit(); the router calls
audit.record after it returns. Rows a concurrent request could change are read
with with_for_update() (PostgreSQL row lock; SQLite in tests ignores it).
Suppliers are never deleted; an inactive supplier cannot be edited.
"""
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.errors import AppError
from app.models import Supplier, User
from app.schemas.supplier import SupplierCreate, SupplierUpdate


def supplier_not_found() -> AppError:
    return AppError(404, "SUPPLIER_NOT_FOUND", "Supplier not found")


def _duplicate() -> AppError:
    return AppError(409, "DUPLICATE", "A supplier with this name already exists")


def get_supplier_or_404(db: Session, supplier_id: int, *, lock: bool = False) -> Supplier:
    stmt = select(Supplier).where(Supplier.id == supplier_id)
    if lock:
        stmt = stmt.with_for_update()
    supplier = db.scalar(stmt)
    if supplier is None:
        raise supplier_not_found()
    return supplier


def _name_taken(db: Session, name: str, exclude_id: int | None = None) -> bool:
    stmt = select(Supplier.id).where(Supplier.name == name)
    if exclude_id is not None:
        stmt = stmt.where(Supplier.id != exclude_id)
    return db.scalar(stmt) is not None


def _commit_or_duplicate(db: Session) -> None:
    # The unique constraint is the real guard; the pre-check only gives a
    # friendlier path. A race between two requests still ends as 409.
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise _duplicate() from None


def create_supplier(db: Session, data: SupplierCreate, actor: User) -> Supplier:
    if _name_taken(db, data.name):
        raise _duplicate()
    supplier = Supplier(**data.model_dump(), status="active", created_by=actor.id)
    db.add(supplier)
    _commit_or_duplicate(db)
    db.refresh(supplier)
    return supplier


def update_supplier(db: Session, supplier_id: int, data: SupplierUpdate) -> tuple[Supplier, list[str]]:
    supplier = get_supplier_or_404(db, supplier_id, lock=True)
    if supplier.status != "active":
        raise AppError(409, "INVALID_STATE", "An inactive supplier cannot be edited")
    changes = data.model_dump(exclude_unset=True)
    if "name" in changes and _name_taken(db, changes["name"], exclude_id=supplier.id):
        raise _duplicate()
    for field, value in changes.items():
        setattr(supplier, field, value)
    _commit_or_duplicate(db)
    db.refresh(supplier)
    return supplier, sorted(changes)


def deactivate_supplier(db: Session, supplier_id: int) -> Supplier:
    """active -> inactive. An inactive supplier cannot be edited or receive new purchases."""
    supplier = get_supplier_or_404(db, supplier_id, lock=True)
    if supplier.status != "active":
        raise AppError(409, "INVALID_STATE", "The supplier is already inactive")
    supplier.status = "inactive"
    db.commit()
    db.refresh(supplier)
    return supplier


def suppliers_query(status: str | None = None, q: str | None = None):
    stmt = select(Supplier)
    if status is not None:
        stmt = stmt.where(Supplier.status == status)
    if q:
        # Case-insensitive "contains"; autoescape makes % and _ literal characters.
        stmt = stmt.where(func.lower(Supplier.name).contains(q.lower(), autoescape=True))
    return stmt.order_by(Supplier.id)
