"""Signed distribution acknowledgments (owner: Beneficiaries & distributions stream).

Append-only: a correction inserts version n+1 pointing at version n
(supersedes_id); a signed row is never overwritten.
"""
from datetime import datetime

from sqlalchemy import (
    CheckConstraint, DateTime, ForeignKey, Integer, String, Text, UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.models.user import _utcnow


class Acknowledgment(Base):
    __tablename__ = "acknowledgments"
    __table_args__ = (
        UniqueConstraint(
            "distribution_id", "version", name="uq_acknowledgments_distribution_id_version"
        ),
        CheckConstraint("version >= 1", name="ck_acknowledgments_version"),
        # Version 1 supersedes nothing; every later version supersedes exactly one row.
        CheckConstraint(
            "(version = 1 AND supersedes_id IS NULL)"
            " OR (version > 1 AND supersedes_id IS NOT NULL)",
            name="ck_acknowledgments_supersedes",
        ),
        CheckConstraint(
            "version = 1 OR correction_reason IS NOT NULL",
            name="ck_acknowledgments_correction_reason",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    distribution_id: Mapped[int] = mapped_column(
        ForeignKey("distributions.id", ondelete="RESTRICT")
    )
    version: Mapped[int] = mapped_column(Integer)
    supersedes_id: Mapped[int | None] = mapped_column(
        ForeignKey("acknowledgments.id", ondelete="RESTRICT"), default=None
    )
    payload: Mapped[str] = mapped_column(Text)  # canonical JSON, no PII
    payload_sha256: Mapped[str] = mapped_column(String(64))
    signature: Mapped[str] = mapped_column(Text)  # base64 RSA-PSS (SHA-256)
    certificate_id: Mapped[int] = mapped_column(
        ForeignKey("certificates.id", ondelete="RESTRICT"), index=True
    )
    signed_by: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    correction_reason: Mapped[str | None] = mapped_column(String(255), default=None)
    signed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
