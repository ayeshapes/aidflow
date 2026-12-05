"""Stock items (owner: Inventory stream).

quantity_on_hand is changed ONLY by services/stock.apply_movement; the CHECK
below is the last line of defence that keeps it from going negative.
"""
from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, Integer, String, UniqueConstraint, text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.models.user import _utcnow


class InventoryItem(Base):
    __tablename__ = "inventory_items"
    __table_args__ = (
        UniqueConstraint("sku", name="uq_inventory_items_sku"),
        CheckConstraint("quantity_on_hand >= 0", name="ck_inventory_items_quantity_on_hand"),
        CheckConstraint("reorder_level >= 0", name="ck_inventory_items_reorder_level"),
        CheckConstraint("status IN ('active', 'inactive')", name="ck_inventory_items_status"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    sku: Mapped[str] = mapped_column(String(40))
    name: Mapped[str] = mapped_column(String(120))
    unit: Mapped[str] = mapped_column(String(20))
    quantity_on_hand: Mapped[int] = mapped_column(Integer, default=0, server_default=text("0"))
    reorder_level: Mapped[int] = mapped_column(Integer, default=0, server_default=text("0"))
    status: Mapped[str] = mapped_column(String(10), default="active", server_default=text("'active'"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, onupdate=_utcnow
    )
