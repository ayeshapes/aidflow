"""Inventory item catalogue API (manage_procurement to write, view_inventory to read).

No stock movement here: quantity_on_hand can never be set through these
endpoints (extra="forbid" gives 422). Fixtures follow tests/test_permissions.py.
"""
import itertools

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.security import create_access_token
from app.db.base import Base
from app.db.session import get_db
from app.main import app
from app.models import InventoryItem, User
from app.services import audit
from app.tests.matrix_report import ROLE_ORDER

PREFIX = "itm"
A, W, F, U = "admin", "warehouse", "field", "auditor"
MANAGE = {W}            # manage_procurement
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


def make_item(Session_, status="active", sku=None, name=None, qty=0, reorder=0) -> int:
    with Session_() as db:
        i = next(_n)
        item = InventoryItem(sku=sku or f"SKU-T{i}", name=name or f"Synthetic Item {i}", unit="pcs",
                             quantity_on_hand=qty, reorder_level=reorder, status=status)
        db.add(item)
        db.commit()
        return item.id


# ---------- permissions: every endpoint x every role + no token ----------

ENDPOINTS = {
    "create": ("POST", lambda i: "/api/items",
               lambda: {"sku": f"PERM-{next(_n)}", "name": "Rice 5kg", "unit": "bag"}, MANAGE, 201),
    "list": ("GET", lambda i: "/api/items", None, VIEW, 200),
    "get": ("GET", lambda i: f"/api/items/{i}", None, VIEW, 200),
    "update": ("PATCH", lambda i: f"/api/items/{i}", lambda: {"reorder_level": 5}, MANAGE, 200),
}


@pytest.mark.parametrize("caller", CALLERS)
@pytest.mark.parametrize("name", list(ENDPOINTS))
def test_endpoint_permissions(client, Session_, users, audit_spy, name, caller):
    method, path, body, allowed, ok_status = ENDPOINTS[name]
    item_id = make_item(Session_)
    kwargs = {"headers": users[caller]["headers"]}
    if body:
        kwargs["json"] = body()
    r = client.request(method, path(item_id), **kwargs)
    check_permission(r, caller, allowed, ok_status, method, audit_spy)


def test_no_delete_route(client, Session_, users):
    item_id = make_item(Session_)
    r = client.delete(f"/api/items/{item_id}", headers=users[W]["headers"])
    assert r.status_code == 405


# ---------- create ----------

def test_create_item_starts_at_zero_stock_and_audits(client, users, audit_spy):
    r = client.post("/api/items", headers=users[W]["headers"], json={
        "sku": " flour-10kg ", "name": " Flour 10kg ", "unit": "bag", "reorder_level": 20})
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["sku"] == "FLOUR-10KG"
    assert body["name"] == "Flour 10kg"
    assert body["quantity_on_hand"] == 0
    assert body["reorder_level"] == 20
    assert body["status"] == "active"
    assert set(body) == {"id", "sku", "name", "unit", "quantity_on_hand", "reorder_level",
                         "status", "created_at", "updated_at"}
    assert audit_spy == [{"action": "item_create", "actor_id": users[W]["id"],
                          "target": f"item:{body['id']}", "details": {"sku": "FLOUR-10KG"}}]


@pytest.mark.parametrize("bad", [
    {},
    {"sku": "OK-1", "name": "X", "unit": "pcs", "quantity_on_hand": 50},   # never settable
    {"sku": "OK-1", "name": "X", "unit": "pcs", "status": "inactive"},
    {"sku": "bad sku", "name": "X", "unit": "pcs"},
    {"sku": "OK-1", "name": "  ", "unit": "pcs"},
    {"sku": "OK-1", "name": "X", "unit": "x" * 21},
    {"sku": "OK-1", "name": "X", "unit": "pcs", "reorder_level": -1},
    {"sku": "OK-1", "name": "X", "unit": "pcs", "reorder_level": "5"},     # strict integer
    {"sku": "OK-1", "name": "X", "unit": "pcs", "reorder_level": 2.5},
])
def test_create_item_invalid_body_is_422(client, users, audit_spy, bad):
    r = client.post("/api/items", headers=users[W]["headers"], json=bad)
    assert r.status_code == 422
    assert r.json()["error"]["code"] == "VALIDATION_ERROR"
    assert audit_spy == []


def test_create_duplicate_sku_is_409(client, Session_, users, audit_spy):
    make_item(Session_, sku="DUP-SKU")
    r = client.post("/api/items", headers=users[W]["headers"],
                    json={"sku": "dup-sku", "name": "Other", "unit": "pcs"})
    assert r.status_code == 409
    assert r.json()["error"]["code"] == "DUPLICATE"
    assert audit_spy == []


# ---------- read ----------

def test_get_missing_item_is_404(client, users):
    r = client.get("/api/items/999999", headers=users[F]["headers"])
    assert r.status_code == 404
    assert r.json()["error"]["code"] == "ITEM_NOT_FOUND"


def test_list_items_paginated_ordered_and_filtered(client, Session_, users):
    ids = [make_item(Session_, name=f"ListOmega {i}") for i in range(3)]
    gone = make_item(Session_, status="inactive", name="ListOmega gone")
    r = client.get("/api/items", headers=users[F]["headers"],
                   params={"q": "listomega", "status": "active", "page_size": 2})
    body = r.json()
    assert r.status_code == 200
    assert body["total"] == 3
    assert [i["id"] for i in body["items"]] == ids[:2]
    inactive = client.get("/api/items", headers=users[U]["headers"],
                          params={"q": "ListOmega", "status": "inactive"}).json()
    assert [i["id"] for i in inactive["items"]] == [gone]


def test_list_items_q_matches_sku(client, Session_, users):
    item_id = make_item(Session_, sku="ZZ-SKU-MATCH")
    r = client.get("/api/items", headers=users[A]["headers"], params={"q": "zz-sku-m"})
    assert [i["id"] for i in r.json()["items"]] == [item_id]


def test_list_items_low_stock(client, Session_, users):
    low = make_item(Session_, name="LowStockCheck low", qty=2, reorder=5)
    edge = make_item(Session_, name="LowStockCheck edge", qty=5, reorder=5)
    make_item(Session_, name="LowStockCheck fine", qty=9, reorder=5)
    r = client.get("/api/items", headers=users[W]["headers"],
                   params={"q": "LowStockCheck", "low_stock": "true"})
    assert [i["id"] for i in r.json()["items"]] == [low, edge]
    r = client.get("/api/items", headers=users[W]["headers"],
                   params={"q": "LowStockCheck", "low_stock": "false"})
    assert r.json()["total"] == 3  # false means "no filter"


def test_list_items_bad_status_filter_is_422(client, users):
    r = client.get("/api/items", headers=users[A]["headers"], params={"status": "gone"})
    assert r.status_code == 422


# ---------- update ----------

def test_update_item_and_audit(client, Session_, users, audit_spy):
    item_id = make_item(Session_, qty=7)
    r = client.patch(f"/api/items/{item_id}", headers=users[W]["headers"],
                     json={"name": "Renamed Item", "reorder_level": 3})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["name"] == "Renamed Item" and body["reorder_level"] == 3
    assert body["quantity_on_hand"] == 7
    assert audit_spy == [{"action": "item_update", "actor_id": users[W]["id"],
                          "target": f"item:{item_id}",
                          "details": {"fields": ["name", "reorder_level"]}}]


@pytest.mark.parametrize("bad", [
    {}, {"quantity_on_hand": 100}, {"sku": "NEW-SKU"}, {"status": "inactive"},
    {"name": None}, {"reorder_level": None}, {"reorder_level": -3}, {"unit": " "},
])
def test_update_item_invalid_body_is_422(client, Session_, users, audit_spy, bad):
    item_id = make_item(Session_, qty=4)
    r = client.patch(f"/api/items/{item_id}", headers=users[W]["headers"], json=bad)
    assert r.status_code == 422
    assert audit_spy == []
    got = client.get(f"/api/items/{item_id}", headers=users[W]["headers"]).json()
    assert got["quantity_on_hand"] == 4


def test_update_missing_item_is_404(client, users, audit_spy):
    r = client.patch("/api/items/999999", headers=users[W]["headers"], json={"name": "Nope"})
    assert r.status_code == 404
    assert r.json()["error"]["code"] == "ITEM_NOT_FOUND"
    assert audit_spy == []


def test_update_inactive_item_is_409(client, Session_, users, audit_spy):
    item_id = make_item(Session_, status="inactive")
    r = client.patch(f"/api/items/{item_id}", headers=users[W]["headers"], json={"name": "Again"})
    assert r.status_code == 409
    assert r.json()["error"]["code"] == "INVALID_STATE"
    assert audit_spy == []
