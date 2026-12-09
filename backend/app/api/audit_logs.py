"""Audit log read and chain verification (api_contracts.md, Audit log; W-02, SEC-08).

Both routes need view_audit_log (admin, auditor). There is no write, update or
delete route: rows are written only by services/audit.record.
The verify route writes an audit_chain_verify entry with outcome success
(chain intact) or failure (tampering found) and returns 200 either way (D9).
"""
from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Body, Depends, Query
from sqlalchemy.orm import Session

from app.core.permissions import require_capability
from app.db.session import get_db
from app.models import User
from app.schemas.audit_log import AuditEntryOut, AuditVerifyOut, AuditVerifyRequest
from app.schemas.pagination import Page
from app.services import audit
from app.services.pagination import PageParams, paginate

can_view = require_capability("view_audit_log")

router = APIRouter(prefix="/audit-logs", tags=["audit"])


@router.get("", response_model=Page[AuditEntryOut])
def list_audit_logs(
    params: PageParams = Depends(),
    action: str | None = Query(None, max_length=50),
    actor_id: int | None = Query(None, ge=1),
    target: str | None = Query(None, max_length=100),
    outcome: Literal["success", "failure", "denied"] | None = Query(None),
    date_from: datetime | None = Query(None, alias="from"),
    date_to: datetime | None = Query(None, alias="to"),
    db: Session = Depends(get_db),
    user: User = Depends(can_view),
):
    stmt = audit.audit_logs_query(action=action, actor_id=actor_id, target=target, outcome=outcome,
                                  date_from=date_from, date_to=date_to)
    return paginate(db, stmt, params.page, params.page_size)


@router.post("/verify", response_model=AuditVerifyOut)
def verify(
    body: AuditVerifyRequest | None = Body(None),
    db: Session = Depends(get_db),
    actor: User = Depends(can_view),
):
    body = body or AuditVerifyRequest()
    result = audit.verify_chain(db, body.from_id, body.to_id)
    audit.record(
        db, "audit_chain_verify", actor_id=actor.id, target="audit_log:chain",
        outcome="success" if result["valid"] else "failure",
        details={"from_id": body.from_id, "to_id": body.to_id, **result},
    )
    return result
