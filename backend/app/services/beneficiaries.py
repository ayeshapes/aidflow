"""Beneficiary business rules (ticket S-01; called by api/beneficiaries.py).

Confidentiality rules, all enforced here or in core/permissions.py:
  * PII (full_name, national_id, phone, address) is encrypted with
    crypto.encrypt_field before it is stored; the context is
    "beneficiaries.<column>", so a token cannot be moved to another column.
  * Reads go through to_out(): decrypt, then redact_beneficiary by role
    (admin masked, field full, auditor none). The auditor's rows are never
    decrypted at all.
  * A field officer sees only beneficiaries assigned to them. Someone else's
    row is answered exactly like a missing row: 404 BENEFICIARY_NOT_FOUND (D8).
  * Nothing here logs or audits a PII value.

Each write function does exactly one db.commit(); the router calls audit.record
after it returns. Beneficiaries are never deleted (status column).
"""
import logging

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.errors import AppError
from app.core.permissions import (
    BENEFICIARY_PII,
    BENEFICIARY_PII_FIELDS,
    FIELD,
    NONE,
    can_view_beneficiary,
    is_own_only,
    redact_beneficiary,
    scope_beneficiaries,
)
from app.models import Beneficiary, User
from app.schemas.beneficiary import (
    BeneficiaryAssign, BeneficiaryCreate, BeneficiaryOut, BeneficiaryUpdate,
)
from app.services import crypto

logger = logging.getLogger("aidflow.beneficiaries")

# PII field -> encrypted column. Sorted for a stable order.
ENCRYPTED_COLUMNS = {f: f"{f}_enc" for f in sorted(BENEFICIARY_PII_FIELDS)}
assert set(ENCRYPTED_COLUMNS.values()) <= set(Beneficiary.__table__.columns.keys()), \
    "BENEFICIARY_PII_FIELDS names a field with no *_enc column"


def context_for(field: str) -> str:
    """AAD for a PII field, e.g. "beneficiaries.full_name" (D3)."""
    return f"beneficiaries.{field}"


def beneficiary_not_found() -> AppError:
    # Same answer for "does not exist" and "not yours" (D8).
    return AppError(404, "BENEFICIARY_NOT_FOUND", "Beneficiary not found")


# ---------------------------------------------------------------- reading

def _decrypt_pii(row: Beneficiary) -> dict:
    out = {}
    for field, column in ENCRYPTED_COLUMNS.items():
        try:
            out[field] = crypto.decrypt_optional(getattr(row, column), context=context_for(field))
        except ValueError:
            # Tampered or foreign ciphertext in the database. Log the row id
            # only (never the token), and refuse rather than show bad data.
            logger.error("beneficiary %s: %s failed decryption (integrity check)", row.id, column)
            raise AppError(500, "DECRYPTION_FAILED", "Stored beneficiary data failed its integrity check") from None
    return out


def to_out(user: User, row: Beneficiary) -> BeneficiaryOut:
    """ORM row -> response body with PII shown, masked or removed for `user`."""
    data = {
        "id": row.id,
        "household_size": row.household_size,
        "region": row.region,
        "status": row.status,
        "assigned_officer_id": row.assigned_officer_id,
        "registered_by": row.registered_by,
        "created_at": row.created_at,
    }
    # Least privilege: a role that may see no PII never triggers a decryption.
    if BENEFICIARY_PII.get(user.role, NONE) != NONE:
        data.update(_decrypt_pii(row))
    return BeneficiaryOut(**redact_beneficiary(user, data))


def get_visible_or_404(db: Session, user: User, beneficiary_id: int, *, lock: bool = False) -> Beneficiary:
    stmt = select(Beneficiary).where(Beneficiary.id == beneficiary_id)
    if lock:
        stmt = stmt.with_for_update()
    row = db.scalar(stmt)
    if row is None or not can_view_beneficiary(user, row):
        raise beneficiary_not_found()
    return row


def beneficiaries_query(user: User, region: str | None = None, status: str | None = None,
                        assigned_officer_id: int | None = None):
    stmt = scope_beneficiaries(select(Beneficiary), user, Beneficiary)
    if region is not None:
        stmt = stmt.where(Beneficiary.region == region)
    if status is not None:
        stmt = stmt.where(Beneficiary.status == status)
    if assigned_officer_id is not None:
        stmt = stmt.where(Beneficiary.assigned_officer_id == assigned_officer_id)
    return stmt.order_by(Beneficiary.id)


# ---------------------------------------------------------------- writing

def _require_active_field_officer(db: Session, officer_id: int) -> None:
    officer = db.get(User, officer_id)
    if officer is None or not officer.is_active or officer.role != FIELD:
        raise AppError(422, "VALIDATION_ERROR", "assigned officer must be an active field officer")


def register(db: Session, data: BeneficiaryCreate, actor: User) -> Beneficiary:
    # A field officer always registers people to themselves (api_contracts.md):
    # whatever they sent as assigned_officer_id is replaced by their own id.
    if is_own_only(actor, "view_beneficiary"):
        officer_id = actor.id
    else:
        officer_id = data.assigned_officer_id
    if officer_id is not None:
        _require_active_field_officer(db, officer_id)

    values = data.model_dump()
    row = Beneficiary(
        household_size=values["household_size"],
        region=values["region"],
        status="active",
        assigned_officer_id=officer_id,
        registered_by=actor.id,
        **{column: crypto.encrypt_optional(values[field], context=context_for(field))
           for field, column in ENCRYPTED_COLUMNS.items()},
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def assign(db: Session, beneficiary_id: int, data: BeneficiaryAssign, actor: User) -> tuple[Beneficiary, int | None]:
    """Returns the row and the previous officer id (for the audit entry)."""
    row = get_visible_or_404(db, actor, beneficiary_id, lock=True)
    if row.status != "active":
        raise AppError(409, "INVALID_STATE", "An inactive beneficiary cannot be assigned")
    _require_active_field_officer(db, data.officer_id)
    previous = row.assigned_officer_id
    row.assigned_officer_id = data.officer_id
    db.commit()
    db.refresh(row)
    return row, previous




def update(db: Session, beneficiary_id: int, data: BeneficiaryUpdate, actor: User) -> tuple[Beneficiary, list[str]]:
    """Change the fields in the request. Only those are touched, and each changed PII field is
    encrypted again with a fresh nonce (the other columns keep their ciphertext). A field
    officer reaches only their own rows (someone else's is 404, D8). Returns the row and the
    sorted field NAMES that changed (never values) for the audit entry."""
    row = get_visible_or_404(db, actor, beneficiary_id, lock=True)
    if row.status != "active":
        raise AppError(409, "INVALID_STATE", "An inactive beneficiary cannot be edited")
    values = data.model_dump(exclude_unset=True)
    for field, value in values.items():
        if field in ENCRYPTED_COLUMNS:
            setattr(row, ENCRYPTED_COLUMNS[field], crypto.encrypt_optional(value, context=context_for(field)))
        else:
            setattr(row, field, value)
    db.commit()
    db.refresh(row)
    return row, sorted(values)


def deactivate(db: Session, beneficiary_id: int, actor: User) -> Beneficiary:
    """active -> inactive (admin only, by the route's capability). An inactive beneficiary
    can no longer be edited or assigned; the row and its history stay."""
    row = get_visible_or_404(db, actor, beneficiary_id, lock=True)
    if row.status != "active":
        raise AppError(409, "INVALID_STATE", "The beneficiary is already inactive")
    row.status = "inactive"
    db.commit()
    db.refresh(row)
    return row
