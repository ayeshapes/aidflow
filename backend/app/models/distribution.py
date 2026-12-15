"""Distributions to beneficiaries (owner: Beneficiaries & distributions stream).

Status moves draft -> completed -> signed, or draft -> cancelled; rows are
never deleted (migration 0004 added 'completed').

* draft:     lines can still change (PATCH) or it can be cancelled.
* completed: stock has left the warehouse. services/distributions.complete
             wrote one OUT movement per line and set completed_at, all in one
             commit (ticket S-02).
* signed:    the officer's acknowledgment is stored (ticket S-03, not built).
"""
from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, String, text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.models.user import _utcnow


class Distribution(Base):
    __tablename__ = "distributions"
    __table_args__ = (
        CheckConstraint(
            "status IN ('draft', 'completed', 'signed', 'cancelled')",
            name="ck_distributions_status",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    beneficiary_id: Mapped[int] = mapped_column(
        ForeignKey("beneficiaries.id", ondelete="RESTRICT"), index=True
    )
    # The creating field officer; can_sign_distribution compares against it.
    officer_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"), index=True
    )
    status: Mapped[str] = mapped_column(String(10), default="draft", server_default=text("'draft'"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    signed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    cancel_reason: Mapped[str | None] = mapped_column(String(255), default=None)
