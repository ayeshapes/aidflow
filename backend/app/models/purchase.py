"""Purchase orders (owner: Procurement stream). Cancelled with status, never deleted."""
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (
    CheckConstraint, Date, DateTime, ForeignKey, Numeric, String, UniqueConstraint, text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.models.user import _utcnow


class Purchase(Base):
    __tablename__ = "purchases"
    __table_args__ = (
        UniqueConstraint("reference_no", name="uq_purchases_reference_no"),
        CheckConstraint(
            "status IN ('draft', 'ordered', 'received', 'cancelled')", name="ck_purchases_status"
        ),
        CheckConstraint("total_amount >= 0", name="ck_purchases_total_amount"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    supplier_id: Mapped[int] = mapped_column(
        ForeignKey("suppliers.id", ondelete="RESTRICT"), index=True
    )
    # Optional: the donation that paid for this purchase (migration 0005). Never a void one.
    donation_id: Mapped[int | None] = mapped_column(
        ForeignKey("donations.id", ondelete="RESTRICT"), index=True, default=None
    )
    reference_no: Mapped[str] = mapped_column(String(40))
    status: Mapped[str] = mapped_column(String(10), default="draft", server_default=text("'draft'"))
    # Computed by the server from the lines (quantity x unit_price), never sent by a client.
    total_amount: Mapped[Decimal] = mapped_column(
        Numeric(12, 2), default=Decimal("0.00"), server_default=text("0")
    )
    ordered_on: Mapped[date | None] = mapped_column(Date, default=None)
    received_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    received_by: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"), default=None
    )
    created_by: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, onupdate=_utcnow
    )
