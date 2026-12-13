"""Inventory item catalogue: read needs view_inventory, write needs
manage_procurement (decision by Muhammad Saad Ansari, 2026-12-05).

quantity_on_hand is never set here (only services/stock.apply_movement may).
No DELETE route: POST /{id}/deactivate switches an item off.
"""
from typing import Literal

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.core.permissions import require_capability
from app.db.session import get_db
from app.models import User
from app.schemas.item import ItemCreate, ItemOut, ItemUpdate
from app.schemas.lifecycle import DeactivateRequest
from app.schemas.pagination import Page
from app.services import audit
from app.services import items as svc
from app.services.pagination import PageParams, paginate

can_view = require_capability("view_inventory")
can_manage = require_capability("manage_procurement")

router = APIRouter(prefix="/items", tags=["items"])


@router.post("", response_model=ItemOut, status_code=201)
def create(body: ItemCreate, db: Session = Depends(get_db), actor: User = Depends(can_manage)):
    item = svc.create_item(db, body)
    audit.record(db, "item_create", actor_id=actor.id, target=f"item:{item.id}",
                 details={"sku": item.sku})
    return item


@router.get("", response_model=Page[ItemOut])
def list_items(
    params: PageParams = Depends(),
    status: Literal["active", "inactive"] | None = Query(None),
    q: str | None = Query(None, max_length=120),
    low_stock: bool = Query(False),
    db: Session = Depends(get_db),
    _: User = Depends(can_view),
):
    return paginate(db, svc.items_query(status, q, low_stock), params.page, params.page_size)


@router.get("/{item_id}", response_model=ItemOut)
def get_one(item_id: int, db: Session = Depends(get_db), _: User = Depends(can_view)):
    return svc.get_item_or_404(db, item_id)


@router.patch("/{item_id}", response_model=ItemOut)
def update(
    item_id: int, body: ItemUpdate,
    db: Session = Depends(get_db), actor: User = Depends(can_manage),
):
    item, fields = svc.update_item(db, item_id, body)
    audit.record(db, "item_update", actor_id=actor.id, target=f"item:{item.id}",
                 details={"fields": fields})
    return item


@router.post("/{item_id}/deactivate", response_model=ItemOut)
def deactivate(
    item_id: int, body: DeactivateRequest,
    db: Session = Depends(get_db), actor: User = Depends(can_manage),
):
    item = svc.deactivate_item(db, item_id)
    audit.record(db, "item_deactivate", actor_id=actor.id, target=f"item:{item.id}",
                 details={"reason": body.reason})
    return item
