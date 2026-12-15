"""Backups (api_contracts.md; ticket I-04). Admin only (manage_backups). Restore is a check into a
scratch database, never a restore of the live one. Audit entries are written by the services."""
from typing import Literal

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.permissions import require_capability
from app.db.session import get_db
from app.models import User
from app.models.backup import Backup
from app.schemas.backup import BackupOut, RestoreRequest
from app.schemas.pagination import Page
from app.services import backup_api, backups
from app.services.pagination import PageParams, paginate

can_manage = require_capability("manage_backups")

router = APIRouter(prefix="/backups", tags=["backups"])


@router.get("", response_model=Page[BackupOut])
def list_backups(
    params: PageParams = Depends(),
    status: Literal["running", "completed", "failed"] | None = Query(None),
    db: Session = Depends(get_db),
    user: User = Depends(can_manage),
):
    stmt = select(Backup).order_by(Backup.id.desc())
    if status:
        stmt = stmt.where(Backup.status == status)
    return paginate(db, stmt, params.page, params.page_size)


@router.post("", response_model=BackupOut, status_code=201)
def create_backup(db: Session = Depends(get_db), actor: User = Depends(can_manage)):
    return backup_api.create(db, actor.id)


@router.post("/{backup_id}/verify")
def verify(backup_id: int, db: Session = Depends(get_db), actor: User = Depends(can_manage)):
    row = backup_api.get_or_404(db, backup_id)
    return backups.verify_backup(db, row.filename, actor_id=actor.id)


@router.post("/{backup_id}/restore")
def restore(backup_id: int, body: RestoreRequest,
            db: Session = Depends(get_db), actor: User = Depends(can_manage)):
    return backup_api.restore_check(db, backup_id, body.confirm, actor.id)
