"""Stock ledger (owner: Inventory stream). Append-only: INSERT only, never UPDATE or DELETE.

Written only by services/stock.apply_movement, in the caller's transaction.
"""
from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.models.user import _utcnow

MOVEMENT_REASONS = (
    "purchase_receipt",
    "donation_receipt",
    "distribution",
    "distribution_correction",
    "adjustment_count",
    "adjustment_damage",
)


class StockMovement(Base):
    __tablename__ = "stock_movements"
    __table_args__ = (
        CheckConstraint("movement_type IN ('IN', 'OUT')", name="ck_stock_movements_movement_type"),
        # Direction is in movement_type, so quantity is always positive.
        CheckConstraint("quantity > 0", name="ck_stock_movements_quantity"),
        CheckConstraint(
            "reason IN (" + ", ".join(f"'{r}'" for r in MOVEMENT_REASONS) + ")",
            name="ck_stock_movements_reason",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    item_id: Mapped[int] = mapped_column(
        ForeignKey("inventory_items.id", ondelete="RESTRICT"), index=True
    )
    movement_type: Mapped[str] = mapped_column(String(3))
    quantity: Mapped[int] = mapped_column(Integer)
    reason: Mapped[str] = mapped_column(String(30))
    # Which table this points to is fixed by `reason` (see database_schema.md),
    # so it cannot be a single foreign key.
    reference_id: Mapped[int | None] = mapped_column(Integer, default=None)
    note: Mapped[str | None] = mapped_column(String(255), default=None)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, index=True
    )
