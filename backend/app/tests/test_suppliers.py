"""Suppliers API (manage_procurement to write, view_purchases to read).

Fixtures follow tests/test_permissions.py. For every endpoint: the allowed role
succeeds, every other role gets 403, no token gets 401. Then validation (422),
missing rows (404), invalid state and duplicates (409) and the audit calls.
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
from app.models import Supplier, User
from app.services import audit
from app.tests.matrix_report import ROLE_ORDER

PREFIX = "sup"
A, W, F, U = "admin", "warehouse", "field", "auditor"
MANAGE = {W}          # manage_procurement
VIEW = {A, W, U}      # view_purchases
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


def make_supplier(Session_, users, status="active", name=None) -> int:
    with Session_() as db:
        s = Supplier(name=name or f"Synthetic Supplier {next(_n)}", status=status,
                     created_by=users[W]["id"])
        db.add(s)
        db.commit()
        return s.id


# ---------- permissions: every endpoint x every role + no token ----------

# name -> (method, path(supplier_id), body() or None, allowed roles, success status)
ENDPOINTS = {
    "create": ("POST", lambda s: "/api/suppliers",
               lambda: {"name": f"Perm Supplier {next(_n)}"}, MANAGE, 201),
    "list": ("GET", lambda s: "/api/suppliers", None, VIEW, 200),
    "get": ("GET", lambda s: f"/api/suppliers/{s}", None, VIEW, 200),
    "update": ("PATCH", lambda s: f"/api/suppliers/{s}",
               lambda: {"contact_name": "Synthetic Contact"}, MANAGE, 200),
}


@pytest.mark.parametrize("caller", CALLERS)
@pytest.mark.parametrize("name", list(ENDPOINTS))
def test_endpoint_permissions(client, Session_, users, audit_spy, name, caller):
    method, path, body, allowed, ok_status = ENDPOINTS[name]
    supplier_id = make_supplier(Session_, users)
    kwargs = {"headers": users[caller]["headers"]}
    if body:
        kwargs["json"] = body()
    r = client.request(method, path(supplier_id), **kwargs)
    check_permission(r, caller, allowed, ok_status, method, audit_spy)


def test_no_delete_route(client, Session_, users):
    supplier_id = make_supplier(Session_, users)
    r = client.delete(f"/api/suppliers/{supplier_id}", headers=users[W]["headers"])
    assert r.status_code == 405


# ---------- create ----------

def test_create_supplier_and_audit(client, users, audit_spy):
    r = client.post("/api/suppliers", headers=users[W]["headers"], json={
        "name": "  Alpha Traders ", "contact_name": "Test Contact",
        "contact_phone": "+92 300 0000000", "address": "Plot 1, Synthetic Road"})
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["name"] == "Alpha Traders"
    assert body["status"] == "active"
    assert body["created_by"] == users[W]["id"]
    assert set(body) == {"id", "name", "contact_name", "contact_phone", "address", "status",
                         "created_by", "created_at", "updated_at"}
    assert audit_spy == [{"action": "supplier_create", "actor_id": users[W]["id"],
                          "target": f"supplier:{body['id']}", "details": None}]


@pytest.mark.parametrize("bad", [
    {},
    {"name": "   "},
    {"name": "x" * 121},
    {"name": "X", "contact_phone": "call me"},
    {"name": "X", "address": "a" * 256},
    {"name": "X", "status": "inactive"},      # extra field
    {"name": "X", "created_by": 1},           # extra field
])
def test_create_supplier_invalid_body_is_422(client, users, audit_spy, bad):
    r = client.post("/api/suppliers", headers=users[W]["headers"], json=bad)
    assert r.status_code == 422
    assert r.json()["error"]["code"] == "VALIDATION_ERROR"
    assert audit_spy == []


def test_create_duplicate_name_is_409(client, Session_, users, audit_spy):
    make_supplier(Session_, users, name="Dup Supplier")
    r = client.post("/api/suppliers", headers=users[W]["headers"], json={"name": "Dup Supplier"})
    assert r.status_code == 409
    assert r.json()["error"]["code"] == "DUPLICATE"
    assert audit_spy == []


# ---------- read ----------

def test_get_missing_supplier_is_404(client, users):
    r = client.get("/api/suppliers/999999", headers=users[A]["headers"])
    assert r.status_code == 404
    assert r.json()["error"]["code"] == "SUPPLIER_NOT_FOUND"


def test_list_suppliers_is_paginated_ordered_and_filtered(client, Session_, users):
    ids = [make_supplier(Session_, users, name=f"ListKappa {i}") for i in range(3)]
    gone = make_supplier(Session_, users, status="inactive", name="ListKappa gone")
    r = client.get("/api/suppliers", headers=users[U]["headers"],
                   params={"q": "listkappa", "status": "active", "page_size": 2})
    assert r.status_code == 200
    body = r.json()
    assert body["total"] == 3 and body["page_size"] == 2
    assert [s["id"] for s in body["items"]] == ids[:2]
    page2 = client.get("/api/suppliers", headers=users[U]["headers"],
                       params={"q": "listkappa", "status": "active", "page_size": 2, "page": 2}).json()
    assert [s["id"] for s in page2["items"]] == ids[2:]
    inactive = client.get("/api/suppliers", headers=users[A]["headers"],
                          params={"q": "ListKappa", "status": "inactive"}).json()
    assert [s["id"] for s in inactive["items"]] == [gone]


def test_list_suppliers_q_treats_wildcards_literally(client, Session_, users):
    make_supplier(Session_, users)
    r = client.get("/api/suppliers", headers=users[A]["headers"], params={"q": "%"})
    assert r.json()["total"] == 0


def test_list_suppliers_bad_status_filter_is_422(client, users):
    r = client.get("/api/suppliers", headers=users[A]["headers"], params={"status": "deleted"})
    assert r.status_code == 422


# ---------- update ----------

def test_update_supplier_and_audit_lists_field_names(client, Session_, users, audit_spy):
    supplier_id = make_supplier(Session_, users)
    r = client.patch(f"/api/suppliers/{supplier_id}", headers=users[W]["headers"],
                     json={"contact_phone": "0300-1234567", "address": None})
    assert r.status_code == 200, r.text
    assert r.json()["contact_phone"] == "0300-1234567"
    assert r.json()["address"] is None
    assert audit_spy == [{"action": "supplier_update", "actor_id": users[W]["id"],
                          "target": f"supplier:{supplier_id}",
                          "details": {"fields": ["address", "contact_phone"]}}]


@pytest.mark.parametrize("bad", [{}, {"name": None}, {"name": " "}, {"status": "inactive"},
                                 {"contact_phone": "phone?"}])
def test_update_supplier_invalid_body_is_422(client, Session_, users, audit_spy, bad):
    supplier_id = make_supplier(Session_, users)
    r = client.patch(f"/api/suppliers/{supplier_id}", headers=users[W]["headers"], json=bad)
    assert r.status_code == 422
    assert audit_spy == []


def test_update_missing_supplier_is_404(client, users, audit_spy):
    r = client.patch("/api/suppliers/999999", headers=users[W]["headers"], json={"name": "Nope"})
    assert r.status_code == 404
    assert r.json()["error"]["code"] == "SUPPLIER_NOT_FOUND"
    assert audit_spy == []


def test_update_inactive_supplier_is_409(client, Session_, users, audit_spy):
    supplier_id = make_supplier(Session_, users, status="inactive")
    r = client.patch(f"/api/suppliers/{supplier_id}", headers=users[W]["headers"],
                     json={"contact_name": "Someone"})
    assert r.status_code == 409
    assert r.json()["error"]["code"] == "INVALID_STATE"
    assert audit_spy == []


def test_update_to_duplicate_name_is_409(client, Session_, users, audit_spy):
    make_supplier(Session_, users, name="Taken Supplier Name")
    supplier_id = make_supplier(Session_, users)
    r = client.patch(f"/api/suppliers/{supplier_id}", headers=users[W]["headers"],
                     json={"name": "Taken Supplier Name"})
    assert r.status_code == 409
    assert r.json()["error"]["code"] == "DUPLICATE"
    assert audit_spy == []


def test_update_keeping_own_name_is_not_duplicate(client, Session_, users):
    supplier_id = make_supplier(Session_, users, name="Same Name Supplier")
    r = client.patch(f"/api/suppliers/{supplier_id}", headers=users[W]["headers"],
                     json={"name": "Same Name Supplier"})
    assert r.status_code == 200
