"""Donations (owner: Donations stream). Voided with status, never deleted."""
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import CheckConstraint, Date, DateTime, ForeignKey, Numeric, String, text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.models.user import _utcnow


class Donation(Base):
    __tablename__ = "donations"
    __table_args__ = (
        CheckConstraint("donation_type IN ('cash', 'in_kind')", name="ck_donations_donation_type"),
        # Cash has a positive amount; in-kind goods have none (they enter stock
        # through a stock movement). "IS NOT NULL" matters: a NULL would
        # otherwise make the CHECK unknown, which the database treats as a pass.
        CheckConstraint(
            "(donation_type = 'cash' AND amount IS NOT NULL AND amount > 0)"
            " OR (donation_type = 'in_kind' AND amount IS NULL)",
            name="ck_donations_amount",
        ),
        CheckConstraint("status IN ('recorded', 'void')", name="ck_donations_status"),
        CheckConstraint(
            "status <> 'void' OR void_reason IS NOT NULL", name="ck_donations_void_reason"
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    donor_id: Mapped[int] = mapped_column(ForeignKey("donors.id", ondelete="RESTRICT"), index=True)
    donation_type: Mapped[str] = mapped_column(String(10))
    amount: Mapped[Decimal | None] = mapped_column(Numeric(12, 2), default=None)
    currency: Mapped[str] = mapped_column(String(3), default="PKR", server_default=text("'PKR'"))
    description: Mapped[str | None] = mapped_column(String(500), default=None)
    received_on: Mapped[date] = mapped_column(Date)
    status: Mapped[str] = mapped_column(
        String(10), default="recorded", server_default=text("'recorded'")
    )
    void_reason: Mapped[str | None] = mapped_column(String(255), default=None)
    created_by: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, onupdate=_utcnow
    )
