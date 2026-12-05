"""Donors (owner: Donations stream). Switched off with status, never deleted."""
from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, String, text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.models.user import _utcnow


class Donor(Base):
    __tablename__ = "donors"
    __table_args__ = (
        CheckConstraint("donor_type IN ('individual', 'organization')", name="ck_donors_donor_type"),
        CheckConstraint("status IN ('active', 'inactive')", name="ck_donors_status"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    donor_type: Mapped[str] = mapped_column(String(20))
    # Synthetic values only (no real personal data anywhere in this project).
    display_name: Mapped[str] = mapped_column(String(120))
    email: Mapped[str | None] = mapped_column(String(254), default=None)
    phone: Mapped[str | None] = mapped_column(String(30), default=None)
    status: Mapped[str] = mapped_column(String(10), default="active", server_default=text("'active'"))
    created_by: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, onupdate=_utcnow
    )
