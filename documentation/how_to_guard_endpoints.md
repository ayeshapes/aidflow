# How to guard an endpoint (one page)

Every rule below is already enforced somewhere in the code or tests. Copy `backend/app/api/users.py`.

## 1. Capability on the router, never a role name
Put the capability on the router so a route added later cannot forget it, and repeat it on a
route only when you need the user object. Capabilities live in `core/permissions.py`
(`PERMISSIONS`); a new one goes there, in `frontend/src/auth/permissions.js` and in the
expected matrix in `tests/test_permissions.py`, in the same change. A typo in a capability
name fails at startup. Never `if user.role == "admin"` and never `require_roles(...)` in an
endpoint (a test rejects it). Order is fixed: no or bad token gives 401, wrong role gives 403.

## 2. `audit.record` after every state change
Call `audit.record(db, action, *, actor_id, target, outcome="success", details=None)` after
the change is committed. `details` never holds passwords, tokens, hashes or keys. A failure
that must be logged is committed even if the request then errors. Denied (401/403) requests
are not audited yet (known limitation). No hard deletes: switch rows off with `status`.

## 3. `PUBLIC_ROUTES` is the only way to be public
`tests/test_security.py` (SEC-01) walks every route and fails any without an auth dependency.
Only the health check, login and the API docs are public. Adding a route to `PUBLIC_ROUTES`
needs a reason in the comment next to it and a reviewer's eye.

## 4. Own-only rows
For capabilities listed in `OWN_ONLY` (field officers: beneficiaries, distributions,
certificates) the capability is not enough. Filter lists with `restrict_to_own(stmt, user,
cap, Model.owner_column)` (or `scope_beneficiaries`) and check single rows with
`can_access_row(user, cap, row, "owner_attr")` (or `can_view_beneficiary`,
`can_sign_distribution`). Beneficiary PII goes through `redact_beneficiary(user, data)`.
(Open question: whether a row the user may not see answers 403 or 404 is to be fixed in
`api_contracts.md`; follow that document.)

## 5. Lists are paginated
`params: PageParams = Depends()`, `paginate(db, select(M).order_by(M.id), params.page,
params.page_size)`, `response_model=Page[Out]`. `order_by` is required; `page_size` is
capped at 100.

## 6. Error format
`raise AppError(status, "UPPER_SNAKE_CODE", "Human message")` gives
`{"error": {"code": ..., "message": ...}}`. Never return raw exceptions or echo submitted
values. Validation comes from Pydantic: Create models use `ConfigDict(extra="forbid")`.

## 7. Re-run the permission sweep
After adding or changing a route, update the sweep's expectations (they live in
`tests/test_permission_sweep.py`, shared with the script), then from the repo root run
`python scripts/permission_sweep.py` and keep the regenerated
`documentation/evidence/permission_sweep.md`. Then run the whole suite
(`./scripts/dev.sh test`).

## Minimal example
```python
# backend/app/api/suppliers.py  (mount it in api/__init__.py)
from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.errors import AppError
from app.core.permissions import require_capability
from app.db.session import get_db
from app.models import Supplier, User
from app.schemas.pagination import Page
from app.schemas.supplier import SupplierCreate, SupplierOut   # extra="forbid" / from_attributes
from app.services import audit
from app.services.pagination import PageParams, paginate

can_view = require_capability("view_purchases")
can_manage = require_capability("manage_procurement")
router = APIRouter(prefix="/suppliers", tags=["suppliers"], dependencies=[Depends(can_view)])


@router.get("", response_model=Page[SupplierOut])
def list_suppliers(params: PageParams = Depends(), db: Session = Depends(get_db)):
    return paginate(db, select(Supplier).order_by(Supplier.id), params.page, params.page_size)


@router.post("", response_model=SupplierOut, status_code=201)
def create_supplier(body: SupplierCreate, db: Session = Depends(get_db),
                    user: User = Depends(can_manage)):   # stricter capability for the write
    if db.scalar(select(Supplier.id).where(Supplier.name == body.name)):
        raise AppError(409, "SUPPLIER_EXISTS", "A supplier with that name already exists")
    supplier = Supplier(**body.model_dump(), created_by=user.id)
    db.add(supplier)
    db.commit()
    db.refresh(supplier)
    audit.record(db, "supplier_create", actor_id=user.id, target=str(supplier.id))
    return supplier
```
Note: the router-level `can_view` and the route-level `can_manage` both apply to the POST,
so the writer needs both capabilities (warehouse holds both). If a write capability is held by
a role that lacks the router's read capability, put the read capability on each GET instead.
