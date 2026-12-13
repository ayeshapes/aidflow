"""Suppliers: read needs view_purchases, write needs manage_procurement.

No DELETE route: suppliers are switched off with status, never removed.
POST /{id}/deactivate switches a supplier off.
"""
from typing import Literal

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.core.permissions import require_capability
from app.db.session import get_db
from app.models import User
from app.schemas.lifecycle import DeactivateRequest
from app.schemas.pagination import Page
from app.schemas.supplier import SupplierCreate, SupplierOut, SupplierUpdate
from app.services import audit
from app.services import suppliers as svc
from app.services.pagination import PageParams, paginate

can_view = require_capability("view_purchases")
can_manage = require_capability("manage_procurement")

router = APIRouter(prefix="/suppliers", tags=["suppliers"])


@router.post("", response_model=SupplierOut, status_code=201)
def create(body: SupplierCreate, db: Session = Depends(get_db), actor: User = Depends(can_manage)):
    supplier = svc.create_supplier(db, body, actor)
    audit.record(db, "supplier_create", actor_id=actor.id, target=f"supplier:{supplier.id}",
                 details=None)
    return supplier


@router.get("", response_model=Page[SupplierOut])
def list_suppliers(
    params: PageParams = Depends(),
    status: Literal["active", "inactive"] | None = Query(None),
    q: str | None = Query(None, max_length=120),
    db: Session = Depends(get_db),
    _: User = Depends(can_view),
):
    return paginate(db, svc.suppliers_query(status, q), params.page, params.page_size)


@router.get("/{supplier_id}", response_model=SupplierOut)
def get_one(supplier_id: int, db: Session = Depends(get_db), _: User = Depends(can_view)):
    return svc.get_supplier_or_404(db, supplier_id)


@router.patch("/{supplier_id}", response_model=SupplierOut)
def update(
    supplier_id: int, body: SupplierUpdate,
    db: Session = Depends(get_db), actor: User = Depends(can_manage),
):
    supplier, fields = svc.update_supplier(db, supplier_id, body)
    # Field names only, never the (contact) values.
    audit.record(db, "supplier_update", actor_id=actor.id, target=f"supplier:{supplier.id}",
                 details={"fields": fields})
    return supplier


@router.post("/{supplier_id}/deactivate", response_model=SupplierOut)
def deactivate(
    supplier_id: int, body: DeactivateRequest,
    db: Session = Depends(get_db), actor: User = Depends(can_manage),
):
    supplier = svc.deactivate_supplier(db, supplier_id)
    audit.record(db, "supplier_deactivate", actor_id=actor.id, target=f"supplier:{supplier.id}",
                 details={"reason": body.reason})
    return supplier
