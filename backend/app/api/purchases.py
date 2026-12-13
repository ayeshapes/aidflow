"""Purchases: read needs view_purchases, write needs manage_procurement.

Lifecycle here: draft -> ordered (/order), draft or ordered -> cancelled
(/cancel), ordered -> received (/receive, needs record_stock_movements; one IN
stock movement per line through services/stock.apply_movement, one commit).
Only drafts are editable.
No DELETE route: purchases are cancelled, never removed.
"""
from datetime import date
from typing import Literal

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.core.permissions import require_capability
from app.db.session import get_db
from app.models import User
from app.schemas.pagination import Page
from app.schemas.purchase import PurchaseCancel, PurchaseCreate, PurchaseOut, PurchaseUpdate
from app.services import audit
from app.services import purchases as svc
from app.services import stock as stock_svc
from app.services.pagination import PageParams, paginate

can_view = require_capability("view_purchases")
can_manage = require_capability("manage_procurement")
can_receive = require_capability("record_stock_movements")

router = APIRouter(prefix="/purchases", tags=["purchases"])


def _out(db: Session, purchase) -> dict:
    return svc.with_lines(db, [purchase])[0]


@router.post("", response_model=PurchaseOut, status_code=201)
def create(body: PurchaseCreate, db: Session = Depends(get_db), actor: User = Depends(can_manage)):
    purchase = svc.create_purchase(db, body, actor)
    details = {"supplier_id": purchase.supplier_id,
               "total_amount": svc.money_text(purchase.total_amount),
               "lines": len(body.items)}
    if purchase.donation_id is not None:
        details["donation_id"] = purchase.donation_id
    audit.record(db, "purchase_create", actor_id=actor.id, target=f"purchase:{purchase.id}",
                 details=details)
    return _out(db, purchase)


@router.get("", response_model=Page[PurchaseOut])
def list_purchases(
    params: PageParams = Depends(),
    supplier_id: int | None = Query(None, gt=0),
    status: Literal["draft", "ordered", "received", "cancelled"] | None = Query(None),
    ordered_from: date | None = Query(None, alias="from"),
    ordered_to: date | None = Query(None, alias="to"),
    db: Session = Depends(get_db),
    _: User = Depends(can_view),
):
    stmt = svc.purchases_query(supplier_id, status, ordered_from, ordered_to)
    page = paginate(db, stmt, params.page, params.page_size)
    page["items"] = svc.with_lines(db, page["items"])
    return page


@router.get("/{purchase_id}", response_model=PurchaseOut)
def get_one(purchase_id: int, db: Session = Depends(get_db), _: User = Depends(can_view)):
    return _out(db, svc.get_purchase_or_404(db, purchase_id))


@router.patch("/{purchase_id}", response_model=PurchaseOut)
def update(
    purchase_id: int, body: PurchaseUpdate,
    db: Session = Depends(get_db), actor: User = Depends(can_manage),
):
    purchase, fields = svc.update_purchase(db, purchase_id, body)
    audit.record(
        db, "purchase_update", actor_id=actor.id, target=f"purchase:{purchase.id}",
        details={"fields": fields, "total_amount": svc.money_text(purchase.total_amount)},
    )
    return _out(db, purchase)


@router.post("/{purchase_id}/order", response_model=PurchaseOut)
def order(purchase_id: int, db: Session = Depends(get_db), actor: User = Depends(can_manage)):
    purchase, old = svc.order_purchase(db, purchase_id)
    audit.record(
        db, "purchase_order", actor_id=actor.id, target=f"purchase:{purchase.id}",
        details={"from": old, "to": purchase.status,
                 "total_amount": svc.money_text(purchase.total_amount)},
    )
    return _out(db, purchase)


@router.post("/{purchase_id}/cancel", response_model=PurchaseOut)
def cancel(
    purchase_id: int, body: PurchaseCancel,
    db: Session = Depends(get_db), actor: User = Depends(can_manage),
):
    purchase, old = svc.cancel_purchase(db, purchase_id, body)
    audit.record(
        db, "purchase_cancel", actor_id=actor.id, target=f"purchase:{purchase.id}",
        details={"from": old, "to": purchase.status,
                 "total_amount": svc.money_text(purchase.total_amount), "reason": body.reason},
    )
    return _out(db, purchase)


@router.post("/{purchase_id}/receive", response_model=PurchaseOut)
def receive(purchase_id: int, db: Session = Depends(get_db), actor: User = Depends(can_receive)):
    purchase, old, lines = stock_svc.receive_purchase(db, purchase_id, actor)
    audit.record(
        db, "purchase_receive", actor_id=actor.id, target=f"purchase:{purchase.id}",
        details={"from": old, "to": purchase.status, "lines": len(lines),
                 "total_quantity": sum(line.quantity for line in lines)},
    )
    return _out(db, purchase)
