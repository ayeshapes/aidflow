"""Supplier receipts: upload with type checks and SHA-256, verify, locate file.

Rules (AGENTS.md sections 6.7 and 9, SEC-06):
  * PDF, PNG, JPEG only: the client Content-Type must be allowed (else 415) AND
    the first bytes must match that type's signature (else 400).
  * 5 MB limit enforced while copying the upload in chunks (413).
  * The stored name is uuid4().hex + extension. The client filename is only
    kept for display (basename, 120 characters) and never used in a path.
  * SHA-256 is computed while streaming and stored with the size and uploader.
  * Any failure deletes the partial file. One db.commit() per request.
"""
import hashlib
import os
import re
import uuid
from pathlib import Path
from typing import BinaryIO

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.errors import AppError
from app.models import AuditLog, Receipt, User
from app.models.receipt import MAX_RECEIPT_BYTES
from app.services import integrity
from app.services.purchases import get_purchase_or_404

CHUNK_SIZE = 64 * 1024
DISPLAY_NAME_MAX = 120

# content type -> (stored extension, magic-byte signatures)
ALLOWED_TYPES: dict[str, tuple[str, tuple[bytes, ...]]] = {
    "application/pdf": (".pdf", (b"%PDF-",)),
    "image/png": (".png", (b"\x89PNG\r\n\x1a\n",)),
    "image/jpeg": (".jpg", (b"\xff\xd8\xff",)),
}
_MAGIC_LEN = max(len(sig) for _, sigs in ALLOWED_TYPES.values() for sig in sigs)
_STORED_NAME = re.compile(r"^[0-9a-f]{32}\.(pdf|png|jpg)$")


def receipt_dir() -> Path:
    return Path(settings.receipt_dir)


def display_name(client_filename: str | None) -> str:
    """Name shown to users only. Never used to build a path."""
    name = (client_filename or "").replace("\\", "/")
    name = os.path.basename(name)
    name = "".join(ch for ch in name if ch.isprintable()).strip()
    return name[:DISPLAY_NAME_MAX] or "receipt"


def stored_path(receipt: Receipt) -> Path | None:
    """Path of a receipt's file, built from the server-generated name only.

    Defence in depth: a row whose stored_filename is not uuid-hex + extension
    (e.g. edited to "../x") gives None, so it is never opened.
    """
    if not _STORED_NAME.fullmatch(receipt.stored_filename or ""):
        return None
    return receipt_dir() / receipt.stored_filename


def get_receipt_or_404(db: Session, receipt_id: int) -> Receipt:
    receipt = db.get(Receipt, receipt_id)
    if receipt is None:
        raise AppError(404, "NOT_FOUND", "Receipt not found")
    return receipt


def _base_content_type(content_type: str | None) -> str:
    return (content_type or "").split(";", 1)[0].strip().lower()


def _stream_to_disk(src: BinaryIO, dest: Path, signatures: tuple[bytes, ...]) -> tuple[str, int]:
    """Copy src to dest in chunks; check magic bytes and size as we go.

    Returns (sha256 hex, size). The caller deletes dest on any exception.
    """
    digest = hashlib.sha256()
    size = 0
    head = b""
    with open(dest, "xb") as out:  # "x": never overwrite an existing file
        while True:
            chunk = src.read(CHUNK_SIZE)
            if not chunk:
                break
            size += len(chunk)
            if size > MAX_RECEIPT_BYTES:
                raise AppError(413, "FILE_TOO_LARGE", "Receipt files may be at most 5 MB")
            if len(head) < _MAGIC_LEN:
                head += chunk[: _MAGIC_LEN - len(head)]
                if len(head) >= _MAGIC_LEN and not head.startswith(signatures):
                    raise AppError(400, "FILE_CONTENT_MISMATCH",
                                   "File content does not match its declared type")
            digest.update(chunk)
            out.write(chunk)
    if size == 0:
        raise AppError(400, "EMPTY_FILE", "The uploaded file is empty")
    if not head.startswith(signatures):  # files shorter than _MAGIC_LEN
        raise AppError(400, "FILE_CONTENT_MISMATCH", "File content does not match its declared type")
    return digest.hexdigest(), size


def upload_receipt(
    db: Session, purchase_id: int, *, src: BinaryIO, content_type: str | None,
    client_filename: str | None, actor: User,
) -> Receipt:
    purchase = get_purchase_or_404(db, purchase_id, lock=True)
    if purchase.status == "cancelled":
        raise AppError(409, "INVALID_STATE", "A cancelled purchase cannot take receipts")

    ctype = _base_content_type(content_type)
    if ctype not in ALLOWED_TYPES:
        raise AppError(415, "FILE_TYPE_NOT_ALLOWED", "Only PDF, PNG and JPEG receipts are allowed")
    ext, signatures = ALLOWED_TYPES[ctype]

    folder = receipt_dir()
    folder.mkdir(parents=True, exist_ok=True)
    stored_filename = uuid.uuid4().hex + ext
    dest = folder / stored_filename
    try:
        sha256, size = _stream_to_disk(src, dest, signatures)
        receipt = Receipt(
            purchase_id=purchase.id, stored_filename=stored_filename,
            original_filename=display_name(client_filename), content_type=ctype,
            size_bytes=size, sha256=sha256, uploaded_by=actor.id,
        )
        db.add(receipt)
        db.commit()
    except BaseException:
        db.rollback()
        dest.unlink(missing_ok=True)
        raise
    db.refresh(receipt)
    return receipt


def check_receipt(receipt: Receipt) -> dict:
    """Recompute the file hash. Shared by the API and verify_receipts."""
    path = stored_path(receipt)
    try:
        if path is None:
            raise FileNotFoundError(receipt.stored_filename)
        computed = integrity.sha256_file(path)
    except FileNotFoundError:
        return {"receipt_id": receipt.id, "valid": False, "stored_sha256": receipt.sha256,
                "computed_sha256": None, "reason": "FILE_MISSING"}
    valid = computed == receipt.sha256
    return {"receipt_id": receipt.id, "valid": valid, "stored_sha256": receipt.sha256,
            "computed_sha256": computed, "reason": None if valid else "HASH_MISMATCH"}


def file_path_or_404(receipt: Receipt) -> Path:
    path = stored_path(receipt)
    if path is None or not path.is_file():
        raise AppError(404, "FILE_MISSING", "The receipt file is missing")
    return path


def last_verifications(db: Session, receipt_ids: list[int]) -> dict[int, dict]:
    """receipt id -> newest receipt_verify audit entry as {verified_at, valid, reason}.
    Receipts never verified are absent. The audit log is the only record of verifications."""
    if not receipt_ids:
        return {}
    targets = [f"receipt:{i}" for i in receipt_ids]
    newest = (
        select(func.max(AuditLog.id))
        .where(AuditLog.action == "receipt_verify", AuditLog.target.in_(targets))
        .group_by(AuditLog.target)
    )
    out: dict[int, dict] = {}
    for row in db.scalars(select(AuditLog).where(AuditLog.id.in_(newest))):
        reason = (row.details or {}).get("reason")
        out[int(row.target.split(":", 1)[1])] = {
            "verified_at": row.created_at,
            "valid": row.outcome == "success",
            "reason": reason if reason in ("FILE_MISSING", "HASH_MISMATCH") else None,
        }
    return out


def with_last_verify(db: Session, receipts: list[Receipt]) -> list[dict]:
    """Receipts as dicts for ReceiptDetailOut, each with its last verify result."""
    last = last_verifications(db, [r.id for r in receipts])
    return [
        {"id": r.id, "purchase_id": r.purchase_id, "original_filename": r.original_filename,
         "content_type": r.content_type, "size_bytes": r.size_bytes, "sha256": r.sha256,
         "uploaded_by": r.uploaded_by, "uploaded_at": r.uploaded_at,
         "last_verify": last.get(r.id)}
        for r in receipts
    ]


def receipts_of_purchase(db: Session, purchase_id: int) -> list[Receipt]:
    """Newest first. 404 PURCHASE_NOT_FOUND if there is no such purchase."""
    get_purchase_or_404(db, purchase_id)
    return list(db.scalars(
        select(Receipt).where(Receipt.purchase_id == purchase_id).order_by(Receipt.id.desc())
    ))


def all_receipts_query():
    return select(Receipt).order_by(Receipt.id)
