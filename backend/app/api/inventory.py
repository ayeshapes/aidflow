"""Stock ledger: GET /inventory/movements (view_inventory) and
POST /inventory/adjustments, /inventory/donation-receipts and /inventory/damage
(record_stock_movements, warehouse only).

There is no route that sets quantity_on_hand directly and no PUT, PATCH or
DELETE: stock_movements is append-only. Goods receipt is
POST /purchases/{id}/receive (api/purchases.py).
"""
from datetime import date

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.core.permissions import require_capability
from app.db.session import get_db
from app.models import User
from app.schemas.pagination import Page
from app.schemas.stock import (
    AdjustmentCreate, DamageCreate, DonationReceiptCreate, MovementOut, MovementReason, MovementType,
)
from app.services import audit
from app.services import stock as svc
from app.services.pagination import PageParams, paginate

can_view = require_capability("view_inventory")
can_record = require_capability("record_stock_movements")

router = APIRouter(prefix="/inventory", tags=["inventory"])


@router.get("/movements", response_model=Page[MovementOut])
def list_movements(
    params: PageParams = Depends(),
    item_id: int | None = Query(None, gt=0),
    movement_type: MovementType | None = Query(None),
    reason: MovementReason | None = Query(None),
    created_from: date | None = Query(None, alias="from"),
    created_to: date | None = Query(None, alias="to"),
    db: Session = Depends(get_db),
    _: User = Depends(can_view),
):
    stmt = svc.movements_query(item_id, movement_type, reason, created_from, created_to)
    return paginate(db, stmt, params.page, params.page_size)


@router.post("/adjustments", response_model=MovementOut, status_code=201)
def create_adjustment(
    body: AdjustmentCreate, db: Session = Depends(get_db), actor: User = Depends(can_record),
):
    movement = svc.create_adjustment(db, body, actor)
    audit.record(
        db, "stock_movement_create", actor_id=actor.id, target=f"stock_movement:{movement.id}",
        details={"item_id": movement.item_id, "movement_type": movement.movement_type,
                 "quantity": movement.quantity, "reason": movement.reason},
    )
    return movement


@router.post("/donation-receipts", response_model=MovementOut, status_code=201)
def create_donation_receipt(
    body: DonationReceiptCreate, db: Session = Depends(get_db), actor: User = Depends(can_record),
):
    movement = svc.create_donation_receipt(db, body, actor)
    audit.record(
        db, "stock_movement_create", actor_id=actor.id, target=f"stock_movement:{movement.id}",
        details={"item_id": movement.item_id, "movement_type": movement.movement_type,
                 "quantity": movement.quantity, "reason": movement.reason,
                 "donation_id": movement.reference_id},
    )
    return movement


@router.post("/damage", response_model=MovementOut, status_code=201)
def create_damage_adjustment(
    body: DamageCreate, db: Session = Depends(get_db), actor: User = Depends(can_record),
):
    movement = svc.create_damage_adjustment(db, body, actor)
    audit.record(
        db, "stock_movement_create", actor_id=actor.id, target=f"stock_movement:{movement.id}",
        details={"item_id": movement.item_id, "movement_type": movement.movement_type,
                 "quantity": movement.quantity, "reason": movement.reason},
    )
    return movement
