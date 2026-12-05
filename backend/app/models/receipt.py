"""Supplier receipt files (owner: Procurement stream). Append-only.

The file itself lives under settings.receipt_dir; this row holds its
server-generated name and the SHA-256 taken at upload (SEC-06).
"""
from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.models.user import _utcnow

MAX_RECEIPT_BYTES = 5 * 1024 * 1024


class Receipt(Base):
    __tablename__ = "receipts"
    __table_args__ = (
        UniqueConstraint("stored_filename", name="uq_receipts_stored_filename"),
        CheckConstraint(
            "content_type IN ('application/pdf', 'image/png', 'image/jpeg')",
            name="ck_receipts_content_type",
        ),
        CheckConstraint(
            f"size_bytes > 0 AND size_bytes <= {MAX_RECEIPT_BYTES}", name="ck_receipts_size_bytes"
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    purchase_id: Mapped[int] = mapped_column(
        ForeignKey("purchases.id", ondelete="RESTRICT"), index=True
    )
    stored_filename: Mapped[str] = mapped_column(String(64))
    # Sanitised and shown only; never used to build a path.
    original_filename: Mapped[str] = mapped_column(String(255))
    content_type: Mapped[str] = mapped_column(String(30))
    size_bytes: Mapped[int] = mapped_column(Integer)
    sha256: Mapped[str] = mapped_column(String(64))
    uploaded_by: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    uploaded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
