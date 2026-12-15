"""Supplier receipts (SEC-06).

POST /purchases/{id}/receipts  manage_procurement   multipart field "file"
GET  /purchases/{id}/receipts  view_purchases       list, newest first, with last verify result
GET  /receipts/{id}            view_purchases       one receipt, with last verify result
GET  /receipts/{id}/verify     verify_receipt_hash  recompute SHA-256, audit result
GET  /receipts/{id}/file       view_purchases       download as attachment, nosniff
No DELETE route: receipts are append-only.
"""
from fastapi import APIRouter, Depends, File, UploadFile
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session

from app.core.permissions import require_capability
from app.db.session import get_db
from app.models import User
from app.schemas.receipt import ReceiptDetailOut, ReceiptOut, ReceiptVerifyOut
from app.services import audit
from app.services import receipts as svc

can_manage = require_capability("manage_procurement")
can_view = require_capability("view_purchases")
can_verify = require_capability("verify_receipt_hash")

router = APIRouter(tags=["receipts"])


@router.post("/purchases/{purchase_id}/receipts", response_model=ReceiptOut, status_code=201)
def upload(
    purchase_id: int,
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    actor: User = Depends(can_manage),
):
    receipt = svc.upload_receipt(
        db, purchase_id, src=file.file, content_type=file.content_type,
        client_filename=file.filename, actor=actor,
    )
    audit.record(
        db, "receipt_upload", actor_id=actor.id, target=f"receipt:{receipt.id}",
        details={"purchase_id": receipt.purchase_id, "sha256": receipt.sha256,
                 "size_bytes": receipt.size_bytes, "content_type": receipt.content_type},
    )
    return receipt


@router.get("/purchases/{purchase_id}/receipts", response_model=list[ReceiptDetailOut])
def list_for_purchase(purchase_id: int, db: Session = Depends(get_db), _: User = Depends(can_view)):
    return svc.with_last_verify(db, svc.receipts_of_purchase(db, purchase_id))


@router.get("/receipts/{receipt_id}", response_model=ReceiptDetailOut)
def get_one(receipt_id: int, db: Session = Depends(get_db), _: User = Depends(can_view)):
    receipt = svc.get_receipt_or_404(db, receipt_id)
    return svc.with_last_verify(db, [receipt])[0]


@router.get("/receipts/{receipt_id}/verify", response_model=ReceiptVerifyOut)
def verify(receipt_id: int, db: Session = Depends(get_db), actor: User = Depends(can_verify)):
    receipt = svc.get_receipt_or_404(db, receipt_id)
    result = svc.check_receipt(receipt)
    audit.record(
        db, "receipt_verify", actor_id=actor.id, target=f"receipt:{receipt.id}",
        outcome="success" if result["valid"] else "failure",
        details={"stored_sha256": result["stored_sha256"],
                 "computed_sha256": result["computed_sha256"], "reason": result["reason"]},
    )
    return result


@router.get("/receipts/{receipt_id}/file")
def download(receipt_id: int, db: Session = Depends(get_db), _: User = Depends(can_view)):
    receipt = svc.get_receipt_or_404(db, receipt_id)
    path = svc.file_path_or_404(receipt)
    return FileResponse(
        path, media_type=receipt.content_type, filename=receipt.original_filename,
        content_disposition_type="attachment",
        headers={"X-Content-Type-Options": "nosniff"},
    )
