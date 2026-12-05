"""Encrypted backup records (owner: Audit & backups stream).

Status moves running -> completed or running -> failed; rows are never deleted.
Restores are audit_logs entries, not rows here.
"""
from datetime import datetime

from sqlalchemy import (
    BigInteger, CheckConstraint, DateTime, ForeignKey, String, UniqueConstraint, text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.models.user import _utcnow


class Backup(Base):
    __tablename__ = "backups"
    __table_args__ = (
        UniqueConstraint("filename", name="uq_backups_filename"),
        CheckConstraint(
            "status IN ('running', 'completed', 'failed')", name="ck_backups_status"
        ),
        # A completed backup must say what was written, so a restore can check it.
        CheckConstraint(
            "status <> 'completed' OR (sha256 IS NOT NULL AND size_bytes IS NOT NULL)",
            name="ck_backups_completed_fields",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    filename: Mapped[str] = mapped_column(String(100))
    sha256: Mapped[str | None] = mapped_column(String(64), default=None)  # of the encrypted file
    size_bytes: Mapped[int | None] = mapped_column(BigInteger, default=None)
    key_version: Mapped[str] = mapped_column(String(10))
    status: Mapped[str] = mapped_column(
        String(10), default="running", server_default=text("'running'")
    )
    error: Mapped[str | None] = mapped_column(String(255), default=None)
    created_by: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
