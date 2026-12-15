"""Receipt schemas. Uploads are multipart (one UploadFile), so there is no
JSON Create model; only response models live here.

stored_filename (the on-disk name) is deliberately NOT exposed.
"""
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict


class ReceiptOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    purchase_id: int
    original_filename: str
    content_type: str
    size_bytes: int
    sha256: str
    uploaded_by: int
    uploaded_at: datetime


class ReceiptVerifyOut(BaseModel):
    receipt_id: int
    valid: bool
    stored_sha256: str
    # None when the file is missing.
    computed_sha256: str | None
    # None when valid; FILE_MISSING or HASH_MISMATCH otherwise.
    reason: Literal["FILE_MISSING", "HASH_MISMATCH"] | None = None


class ReceiptLastVerify(BaseModel):
    """The newest GET /receipts/{id}/verify result, read from the audit log (no extra
    columns: the receipts table stays append-only)."""

    verified_at: datetime
    valid: bool
    # None when valid; FILE_MISSING or HASH_MISMATCH otherwise.
    reason: Literal["FILE_MISSING", "HASH_MISMATCH"] | None = None


class ReceiptDetailOut(ReceiptOut):
    """A receipt as listed or fetched: the upload fields plus the last verify result
    (None if it has never been verified)."""

    last_verify: ReceiptLastVerify | None = None
