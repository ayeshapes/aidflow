"""Beneficiaries (owner: Beneficiaries & distributions stream).

The *_enc columns hold AES-256-GCM tokens from services/crypto.encrypt_field
("v1:" + base64), never plaintext. Deactivated with status, never deleted.
"""
from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Integer, String, Text, text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.models.user import _utcnow


class Beneficiary(Base):
    __tablename__ = "beneficiaries"
    __table_args__ = (
        CheckConstraint("household_size >= 1", name="ck_beneficiaries_household_size"),
        CheckConstraint("status IN ('active', 'inactive')", name="ck_beneficiaries_status"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    full_name_enc: Mapped[str] = mapped_column(Text)
    national_id_enc: Mapped[str | None] = mapped_column(Text, default=None)
    phone_enc: Mapped[str | None] = mapped_column(Text, default=None)
    address_enc: Mapped[str | None] = mapped_column(Text, default=None)
    household_size: Mapped[int] = mapped_column(Integer, default=1, server_default=text("1"))
    region: Mapped[str] = mapped_column(String(60))  # not PII; used for filtering
    status: Mapped[str] = mapped_column(String(10), default="active", server_default=text("'active'"))
    assigned_officer_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"), index=True, default=None
    )
    registered_by: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, onupdate=_utcnow
    )
