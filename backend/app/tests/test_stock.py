"""Stock ledger: services/stock.apply_movement, POST /inventory/adjustments and
GET /inventory/movements.

quantity_on_hand changes ONLY through apply_movement (AGENTS.md sections 9, 10):
IN adds; OUT is a conditional UPDATE (WHERE quantity_on_hand >= :q) that raises
409 STOCK_TOO_LOW when no row changed. apply_movement never commits.
Adjustments need record_stock_movements (warehouse only); reading movements
needs view_inventory. Movements are append-only: no PUT, PATCH or DELETE.
Fixtures follow tests/test_permissions.py.
"""
import inspect
import itertools

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.errors import AppError
from app.core.security import create_access_token
from app.db.base import Base
from app.db.session import get_db
from app.main import app
from app.models import InventoryItem, StockMovement, User
from app.services import audit, stock
from app.tests.matrix_report import ROLE_ORDER

PREFIX = "stk"
A, W, F, U = "admin", "warehouse", "field", "auditor"
RECORD = {W}            # record_stock_movements
VIEW = {A, W, F, U}     # view_inventory
CALLERS = [*ROLE_ORDER, "anonymous"]
_n = itertools.count(1)


# ---------- fixtures (copied from test_permissions.py) ----------

@pytest.fixture(scope="module")
def engine():
    eng = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    Base.metadata.create_all(eng)
    yield eng
    eng.dispose()


@pytest.fixture(scope="module")
def Session_(engine):
    return sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


@pytest.fixture(scope="module")
def users(Session_):
    """role -> {"id", "headers"}; "anonymous" has no headers."""
    out = {"anonymous": {"id": None, "headers": {}}}
    with Session_() as db:
        for role in ROLE_ORDER:
            user = User(username=f"{PREFIX}-{role}", password_hash="not-used", role=role, is_active=True)
            db.add(user)
            db.commit()
            token, _ = create_access_token(user.id, user.role)
            out[role] = {"id": user.id, "headers": {"Authorization": f"Bearer {token}"}}
    return out


@pytest.fixture
def client(engine):
    def override():
        with sessionmaker(bind=engine, autoflush=False)() as s:
            yield s

    app.dependency_overrides[get_db] = override
    yield TestClient(app)
    app.dependency_overrides.clear()


@pytest.fixture
def audit_spy(monkeypatch):
    calls = []

    def spy(db, action, **kwargs):
        calls.append({"action": action, **kwargs})

    monkeypatch.setattr(audit, "record", spy)
    return calls


def check_permission(r, caller, allowed, ok_status, method, audit_spy):
    if caller == "anonymous":
        expected = 401
    elif caller in allowed:
        expected = ok_status
    else:
        expected = 403
    assert r.status_code == expected, r.text
    if expected != ok_status or method == "GET":
        assert audit_spy == []  # denials and reads write no audit entry
    else:
        assert len(audit_spy) == 1


def make_item(Session_, qty=0, status="active") -> int:
    with Session_() as db:
        i = next(_n)
        item = InventoryItem(sku=f"{PREFIX.upper()}-SKU-{i}", name=f"{PREFIX} Item {i}", unit="pcs",
                             quantity_on_hand=qty, status=status)
        db.add(item)
        db.commit()
        return item.id


def stock_of(Session_, item_id) -> int:
    with Session_() as db:
        return db.get(InventoryItem, item_id).quantity_on_hand


def movements_for(Session_, **where) -> list[StockMovement]:
    with Session_() as db:
        stmt = select(StockMovement).order_by(StockMovement.id)
        for column, value in where.items():
            stmt = stmt.where(getattr(StockMovement, column) == value)
        return list(db.scalars(stmt))


def adjustment(item_id, direction="in", quantity=5, note="Stock count correction"):
    return {"item_id": item_id, "direction": direction, "quantity": quantity, "note": note}


# ---------- apply_movement (the only function that changes stock) ----------

def test_apply_movement_signature_matches_agents_section_10():
    sig = inspect.signature(stock.apply_movement)
    params = list(sig.parameters.values())
    assert [p.name for p in params[:4]] == ["db", "item_id", "movement_type", "quantity"]
    assert all(p.kind is p.POSITIONAL_OR_KEYWORD for p in params[:4])
    keyword_only = {p.name: p.default for p in params[4:]}
    assert all(p.kind is p.KEYWORD_ONLY for p in params[4:])
    assert keyword_only["reason"] is inspect.Parameter.empty
    assert keyword_only["user_id"] is inspect.Parameter.empty
    assert keyword_only["reference_id"] is None
    # `note` is the one optional addition (open question in api_contracts.md).
    assert set(keyword_only) == {"reason", "user_id", "reference_id", "note"}
    assert keyword_only["note"] is None


def test_in_adds_stock_and_writes_movement(Session_, users):
    item_id = make_item(Session_, qty=3)
    with Session_() as db:
        result = stock.apply_movement(db, item_id, "IN", 7, reason="donation_receipt",
                                      user_id=users[W]["id"], reference_id=42)
        assert result is None
        db.commit()
    assert stock_of(Session_, item_id) == 10
    [m] = movements_for(Session_, item_id=item_id)
    assert (m.movement_type, m.quantity, m.reason, m.reference_id, m.user_id, m.note) == (
        "IN", 7, "donation_receipt", 42, users[W]["id"], None)
    assert m.created_at is not None


def test_out_subtracts_stock_down_to_zero(Session_, users):
    item_id = make_item(Session_, qty=5)
    with Session_() as db:
        stock.apply_movement(db, item_id, "OUT", 2, reason="distribution",
                             user_id=users[W]["id"], reference_id=9)
        stock.apply_movement(db, item_id, "OUT", 3, reason="adjustment_damage",
                             user_id=users[W]["id"], note="Water damage")
        db.commit()
    assert stock_of(Session_, item_id) == 0
    assert [(m.movement_type, m.quantity) for m in movements_for(Session_, item_id=item_id)] == [
        ("OUT", 2), ("OUT", 3)]


def test_out_larger_than_stock_is_409_and_changes_nothing(Session_, users):
    item_id = make_item(Session_, qty=4)
    with Session_() as db:
        with pytest.raises(AppError) as exc:
            stock.apply_movement(db, item_id, "OUT", 5, reason="distribution",
                                 user_id=users[W]["id"])
        assert (exc.value.status_code, exc.value.code) == (409, "STOCK_TOO_LOW")
        # Nothing was changed, even inside the still-open transaction.
        db.commit()
    assert stock_of(Session_, item_id) == 4
    assert movements_for(Session_, item_id=item_id) == []


def test_out_uses_a_conditional_update(Session_, users, monkeypatch):
    """The guard is in the SQL itself, not a read-then-write check in Python."""
    item_id = make_item(Session_, qty=10)
    seen = []
    with Session_() as db:
        real_execute = db.execute

        def spy(stmt, *args, **kwargs):
            seen.append(str(stmt))
            return real_execute(stmt, *args, **kwargs)

        monkeypatch.setattr(db, "execute", spy)
        stock.apply_movement(db, item_id, "OUT", 1, reason="distribution", user_id=users[W]["id"])
        db.rollback()
    updates = [s for s in seen if s.startswith("UPDATE inventory_items")]
    assert len(updates) == 1
    assert "quantity_on_hand >=" in updates[0]


def test_apply_movement_never_commits(Session_, users):
    item_id = make_item(Session_, qty=1)
    with Session_() as db:
        stock.apply_movement(db, item_id, "IN", 5, reason="adjustment_count", user_id=users[W]["id"],
                             note="count")
        stock.apply_movement(db, item_id, "OUT", 2, reason="distribution", user_id=users[W]["id"])
        db.rollback()   # the caller decides; a rollback must undo everything
    assert stock_of(Session_, item_id) == 1
    assert movements_for(Session_, item_id=item_id) == []


def test_apply_movement_missing_item_is_404(Session_, users):
    with Session_() as db:
        for movement_type in ("IN", "OUT"):
            with pytest.raises(AppError) as exc:
                stock.apply_movement(db, 999999, movement_type, 1, reason="adjustment_count",
                                     user_id=users[W]["id"])
            assert (exc.value.status_code, exc.value.code) == (404, "ITEM_NOT_FOUND")
        db.rollback()


@pytest.mark.parametrize("movement_type, quantity, reason", [
    ("in", 1, "adjustment_count"),        # direction is upper-case IN/OUT
    ("SIDEWAYS", 1, "adjustment_count"),
    ("IN", 0, "adjustment_count"),
    ("IN", -3, "adjustment_count"),
    ("IN", 1.5, "adjustment_count"),
    ("IN", "2", "adjustment_count"),
    ("IN", True, "adjustment_count"),
    ("IN", 1, "adjustment"),              # not one of MOVEMENT_REASONS
    ("OUT", 1, ""),
])
def test_apply_movement_rejects_bad_arguments(Session_, users, movement_type, quantity, reason):
    item_id = make_item(Session_, qty=10)
    with Session_() as db:
        with pytest.raises(ValueError):
            stock.apply_movement(db, item_id, movement_type, quantity, reason=reason,
                                 user_id=users[W]["id"])
        db.rollback()
    assert stock_of(Session_, item_id) == 10
    assert movements_for(Session_, item_id=item_id) == []


# ---------- permissions: every endpoint x every role + no token ----------

ENDPOINTS = {
    "adjust": ("POST", "/api/inventory/adjustments", True, RECORD, 201),
    "movements": ("GET", "/api/inventory/movements", False, VIEW, 200),
}


@pytest.mark.parametrize("caller", CALLERS)
@pytest.mark.parametrize("name", list(ENDPOINTS))
def test_endpoint_permissions(client, Session_, users, audit_spy, name, caller):
    method, path, has_body, allowed, ok_status = ENDPOINTS[name]
    item_id = make_item(Session_, qty=10)
    kwargs = {"headers": users[caller]["headers"]}
    if has_body:
        kwargs["json"] = adjustment(item_id)
    r = client.request(method, path, **kwargs)
    check_permission(r, caller, allowed, ok_status, method, audit_spy)
    if has_body and r.status_code != ok_status:
        assert stock_of(Session_, item_id) == 10
        assert movements_for(Session_, item_id=item_id) == []


@pytest.mark.parametrize("caller", [U, F])
@pytest.mark.parametrize("direction", ["in", "out"])
def test_auditor_and_field_cannot_adjust(client, Session_, users, audit_spy, caller, direction):
    item_id = make_item(Session_, qty=10)
    r = client.post("/api/inventory/adjustments", headers=users[caller]["headers"],
                    json=adjustment(item_id, direction=direction))
    assert r.status_code == 403
    assert r.json()["error"]["code"] == "FORBIDDEN"
    assert stock_of(Session_, item_id) == 10
    assert movements_for(Session_, item_id=item_id) == []
    assert audit_spy == []


@pytest.mark.parametrize("method", ["PUT", "PATCH", "DELETE"])
def test_movements_cannot_be_changed_or_deleted(client, Session_, users, method):
    item_id = make_item(Session_, qty=10)
    r = client.post("/api/inventory/adjustments", headers=users[W]["headers"], json=adjustment(item_id))
    movement_id = r.json()["id"]
    for path in (f"/api/inventory/movements/{movement_id}", "/api/inventory/movements"):
        r = client.request(method, path, headers=users[W]["headers"], json={"quantity": 1})
        assert r.status_code in (404, 405), (method, path, r.status_code)
    assert [m.quantity for m in movements_for(Session_, item_id=item_id)] == [5]


def test_no_inventory_route_updates_or_deletes():
    for route in app.routes:
        if getattr(route, "path", "").startswith("/api/inventory"):
            assert not (route.methods & {"PUT", "PATCH", "DELETE"}), route.path


def test_no_endpoint_accepts_quantity_on_hand():
    """No request body anywhere has a quantity_on_hand field (only apply_movement
    changes it)."""
    schemas = app.openapi()["components"]["schemas"]
    request_schemas = set()
    for path_item in app.openapi()["paths"].values():
        for op in path_item.values():
            ref = (op.get("requestBody", {}).get("content", {})
                   .get("application/json", {}).get("schema", {}).get("$ref"))
            if ref:
                request_schemas.add(ref.rsplit("/", 1)[-1])
    assert "AdjustmentCreate" in request_schemas
    for name in request_schemas:
        assert "quantity_on_hand" not in schemas[name].get("properties", {}), name


# ---------- POST /inventory/adjustments ----------

def test_adjust_in_adds_stock_and_audits(client, Session_, users, audit_spy):
    item_id = make_item(Session_, qty=2)
    r = client.post("/api/inventory/adjustments", headers=users[W]["headers"],
                    json=adjustment(item_id, "in", 6, "  Found 6 more in the recount  "))
    assert r.status_code == 201, r.text
    body = r.json()
    assert set(body) == {"id", "item_id", "movement_type", "quantity", "reason", "reference_id",
                         "note", "user_id", "created_at"}
    assert (body["item_id"], body["movement_type"], body["quantity"], body["reason"]) == (
        item_id, "IN", 6, "adjustment_count")
    assert body["note"] == "Found 6 more in the recount"
    assert body["reference_id"] is None
    assert body["user_id"] == users[W]["id"]
    assert stock_of(Session_, item_id) == 8
    assert audit_spy == [{"action": "stock_movement_create", "actor_id": users[W]["id"],
                          "target": f"stock_movement:{body['id']}",
                          "details": {"item_id": item_id, "movement_type": "IN", "quantity": 6,
                                      "reason": "adjustment_count"}}]


def test_adjust_out_subtracts_stock(client, Session_, users, audit_spy):
    item_id = make_item(Session_, qty=9)
    r = client.post("/api/inventory/adjustments", headers=users[W]["headers"],
                    json=adjustment(item_id, "out", 9, "Count found none on the shelf"))
    assert r.status_code == 201, r.text
    assert (r.json()["movement_type"], r.json()["reason"]) == ("OUT", "adjustment_count")
    assert stock_of(Session_, item_id) == 0
    assert len(audit_spy) == 1


def test_adjust_out_larger_than_stock_is_409_and_unchanged(client, Session_, users, audit_spy):
    item_id = make_item(Session_, qty=3)
    r = client.post("/api/inventory/adjustments", headers=users[W]["headers"],
                    json=adjustment(item_id, "out", 4))
    assert r.status_code == 409
    assert r.json()["error"]["code"] == "STOCK_TOO_LOW"
    assert stock_of(Session_, item_id) == 3
    assert movements_for(Session_, item_id=item_id) == []
    assert audit_spy == []


def test_adjust_missing_item_is_404(client, users, audit_spy):
    r = client.post("/api/inventory/adjustments", headers=users[W]["headers"],
                    json=adjustment(999999))
    assert r.status_code == 404
    assert r.json()["error"]["code"] == "ITEM_NOT_FOUND"
    assert audit_spy == []


@pytest.mark.parametrize("direction", ["in", "out"])
def test_adjust_inactive_item_is_409(client, Session_, users, audit_spy, direction):
    item_id = make_item(Session_, qty=5, status="inactive")
    r = client.post("/api/inventory/adjustments", headers=users[W]["headers"],
                    json=adjustment(item_id, direction, 1))
    assert r.status_code == 409
    assert r.json()["error"]["code"] == "INVALID_STATE"
    assert stock_of(Session_, item_id) == 5
    assert movements_for(Session_, item_id=item_id) == []
    assert audit_spy == []


@pytest.mark.parametrize("change", [
    {"quantity": 0},
    {"quantity": -1},
    {"quantity": 1.5},
    {"quantity": "2"},
    {"quantity": 2_147_483_648},
    {"direction": "IN"},
    {"direction": "sideways"},
    {"direction": None},
    {"note": ""},
    {"note": "    "},
    {"note": None},
    {"note": "x" * 256},
    {"item_id": 0},
    {"item_id": "1"},
    {"quantity_on_hand": 100},          # stock is never set directly
    {"reason": "purchase_receipt"},     # reason is fixed by the server
    {"reference_id": 1},
    {"movement_type": "IN"},
])
def test_adjust_invalid_body_is_422(client, Session_, users, audit_spy, change):
    item_id = make_item(Session_, qty=10)
    body = adjustment(item_id)
    body.update(change)
    r = client.post("/api/inventory/adjustments", headers=users[W]["headers"], json=body)
    assert r.status_code == 422, r.text
    assert r.json()["error"]["code"] == "VALIDATION_ERROR"
    assert stock_of(Session_, item_id) == 10
    assert audit_spy == []


@pytest.mark.parametrize("missing", ["item_id", "direction", "quantity", "note"])
def test_adjust_missing_field_is_422(client, Session_, users, audit_spy, missing):
    body = adjustment(make_item(Session_))
    del body[missing]
    r = client.post("/api/inventory/adjustments", headers=users[W]["headers"], json=body)
    assert r.status_code == 422
    assert audit_spy == []


# ---------- GET /inventory/movements ----------

def _adjust(client, users, item_id, direction, quantity):
    r = client.post("/api/inventory/adjustments", headers=users[W]["headers"],
                    json=adjustment(item_id, direction, quantity))
    assert r.status_code == 201, r.text
    return r.json()["id"]


def test_movements_newest_first_and_paginated(client, Session_, users):
    item_id = make_item(Session_, qty=50)
    ids = [_adjust(client, users, item_id, d, q)
           for d, q in [("in", 1), ("out", 2), ("in", 3), ("out", 4), ("in", 5)]]
    r = client.get("/api/inventory/movements", headers=users[F]["headers"],
                   params={"item_id": item_id, "page_size": 2})
    assert r.status_code == 200, r.text
    body = r.json()
    assert (body["total"], body["page"], body["page_size"]) == (5, 1, 2)
    assert [m["id"] for m in body["items"]] == ids[::-1][:2]
    r = client.get("/api/inventory/movements", headers=users[U]["headers"],
                   params={"item_id": item_id, "page_size": 2, "page": 3})
    assert [m["id"] for m in r.json()["items"]] == [ids[0]]


def test_movements_newest_first_by_time_then_id(client, Session_, users):
    """created_at decides the order; id breaks ties."""
    from datetime import datetime, timezone
    item_id = make_item(Session_)
    with Session_() as db:
        rows = [StockMovement(item_id=item_id, movement_type="IN", quantity=q, reason="adjustment_count",
                              note="seeded", user_id=users[W]["id"],
                              created_at=datetime(2026, 12, day, tzinfo=timezone.utc))
                for q, day in [(1, 3), (2, 1), (3, 3), (4, 2)]]
        db.add_all(rows)
        db.commit()
        ids = [m.id for m in rows]
    r = client.get("/api/inventory/movements", headers=users[A]["headers"], params={"item_id": item_id})
    assert [m["id"] for m in r.json()["items"]] == [ids[2], ids[0], ids[3], ids[1]]


def test_movements_filters(client, Session_, users):
    item_id = make_item(Session_, qty=20)
    in_id = _adjust(client, users, item_id, "in", 2)
    out_id = _adjust(client, users, item_id, "out", 3)
    get = lambda **p: [m["id"] for m in client.get(  # noqa: E731
        "/api/inventory/movements", headers=users[W]["headers"], params={"item_id": item_id, **p}
    ).json()["items"]]
    assert get(movement_type="IN") == [in_id]
    assert get(movement_type="OUT") == [out_id]
    assert get(reason="adjustment_count") == [out_id, in_id]
    assert get(reason="purchase_receipt") == []
    assert get(**{"from": "2000-01-01", "to": "2999-12-31"}) == [out_id, in_id]
    assert get(**{"from": "2999-01-01"}) == []
    assert get(**{"to": "2000-01-01"}) == []


@pytest.mark.parametrize("params", [
    {"movement_type": "SIDEWAYS"},
    {"reason": "adjustment"},
    {"item_id": 0},
    {"from": "not-a-date"},
    {"page_size": 101},
    {"page": 0},
])
def test_movements_invalid_query_is_422(client, users, params):
    r = client.get("/api/inventory/movements", headers=users[W]["headers"], params=params)
    assert r.status_code == 422
