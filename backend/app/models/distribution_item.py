"""Distribution lines (owner: Beneficiaries & distributions stream). Change only while draft."""
from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Integer, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.models.user import _utcnow


class DistributionItem(Base):
    __tablename__ = "distribution_items"
    __table_args__ = (
        UniqueConstraint(
            "distribution_id", "item_id", name="uq_distribution_items_distribution_id_item_id"
        ),
        CheckConstraint("quantity > 0", name="ck_distribution_items_quantity"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    distribution_id: Mapped[int] = mapped_column(
        ForeignKey("distributions.id", ondelete="RESTRICT")
    )
    item_id: Mapped[int] = mapped_column(
        ForeignKey("inventory_items.id", ondelete="RESTRICT"), index=True
    )
    quantity: Mapped[int] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
