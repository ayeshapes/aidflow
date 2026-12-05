"""Hash-chained audit log (owner: Audit & backups stream). Append-only.

Written only by services/audit.record. entry_hash = SHA-256(prev_hash +
canonical entry); the first row's prev_hash is 64 zeros.
"""
from datetime import datetime
from typing import Any

from sqlalchemy import JSON, CheckConstraint, DateTime, ForeignKey, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.models.user import _utcnow


class AuditLog(Base):
    __tablename__ = "audit_logs"
    __table_args__ = (
        UniqueConstraint("entry_hash", name="uq_audit_logs_entry_hash"),
        CheckConstraint(
            "outcome IN ('success', 'failure', 'denied')", name="ck_audit_logs_outcome"
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)  # chain order
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
    # NULL when the user is unknown (for example a failed login with a bad username).
    actor_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"), index=True, default=None
    )
    action: Mapped[str] = mapped_column(String(50))
    target: Mapped[str] = mapped_column(String(100))
    outcome: Mapped[str] = mapped_column(String(10))
    # Never PII, passwords, tokens, keys or TOTP codes.
    details: Mapped[dict[str, Any] | None] = mapped_column(JSON, default=None)
    prev_hash: Mapped[str] = mapped_column(String(64))
    entry_hash: Mapped[str] = mapped_column(String(64))
