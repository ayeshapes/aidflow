"""Purchases API (manage_procurement to write, view_purchases to read).

Lifecycle built here: draft -> ordered (/order), draft or ordered -> cancelled
(/cancel). Only drafts are editable. Receiving goods (/receive) is tested in
test_goods_receipt.py.
total_amount is always computed on the server; a client value is refused.
Fixtures follow tests/test_permissions.py.
"""
import itertools
from datetime import date
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.security import create_access_token
from app.db.base import Base
from app.db.session import get_db
from app.main import app
from app.models import Donation, Donor, InventoryItem, Purchase, PurchaseItem, Supplier, User
from app.services import audit
from app.tests.matrix_report import ROLE_ORDER

PREFIX = "pur"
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


def make_supplier(Session_, users, status="active") -> int:
    with Session_() as db:
        s = Supplier(name=f"P Supplier {next(_n)}", status=status, created_by=users[W]["id"])
        db.add(s)
        db.commit()
        return s.id


def make_item(Session_, status="active") -> int:
    with Session_() as db:
        i = next(_n)
        item = InventoryItem(sku=f"P-SKU-{i}", name=f"P Item {i}", unit="pcs", status=status)
        db.add(item)
        db.commit()
        return item.id


def make_purchase(Session_, users, status="draft", supplier_id=None, lines=None) -> int:
    supplier_id = supplier_id or make_supplier(Session_, users)
    lines = lines or [(make_item(Session_), 2, "10.00")]
    with Session_() as db:
        total = sum(Decimal(p) * q for _, q, p in lines)
        p = Purchase(supplier_id=supplier_id, reference_no=f"PO-T{next(_n)}", status=status,
                     total_amount=total, created_by=users[W]["id"])
        db.add(p)
        db.flush()
        for item_id, q, price in lines:
            db.add(PurchaseItem(purchase_id=p.id, item_id=item_id, quantity=q,
                                unit_price=Decimal(price)))
        db.commit()
        return p.id


def new_body(Session_, users, **over):
    body = {"supplier_id": make_supplier(Session_, users), "reference_no": f"PO-{next(_n)}",
            "items": [{"item_id": make_item(Session_), "quantity": 3, "unit_price": "12.50"}]}
    body.update(over)
    return body


# ---------- permissions: every endpoint x every role + no token ----------

# name -> (method, path(purchase_id), body(Session_, users) or None, allowed, success status)
ENDPOINTS = {
    "create": ("POST", lambda p: "/api/purchases", new_body, MANAGE, 201),
    "list": ("GET", lambda p: "/api/purchases", None, VIEW, 200),
    "get": ("GET", lambda p: f"/api/purchases/{p}", None, VIEW, 200),
    "update": ("PATCH", lambda p: f"/api/purchases/{p}",
               lambda s, u: {"ordered_on": "2026-12-01"}, MANAGE, 200),
    "order": ("POST", lambda p: f"/api/purchases/{p}/order", None, MANAGE, 200),
    "cancel": ("POST", lambda p: f"/api/purchases/{p}/cancel",
               lambda s, u: {"reason": "No longer needed"}, MANAGE, 200),
}


@pytest.mark.parametrize("caller", CALLERS)
@pytest.mark.parametrize("name", list(ENDPOINTS))
def test_endpoint_permissions(client, Session_, users, audit_spy, name, caller):
    method, path, body, allowed, ok_status = ENDPOINTS[name]
    purchase_id = make_purchase(Session_, users)
    kwargs = {"headers": users[caller]["headers"]}
    if body:
        kwargs["json"] = body(Session_, users)
    r = client.request(method, path(purchase_id), **kwargs)
    check_permission(r, caller, allowed, ok_status, method, audit_spy)


def test_no_delete_route(client, Session_, users):
    purchase_id = make_purchase(Session_, users)
    r = client.delete(f"/api/purchases/{purchase_id}", headers=users[W]["headers"])
    assert r.status_code == 405


# /receive is tested in tests/test_goods_receipt.py.


# ---------- create ----------

def test_create_purchase_computes_total_and_audits(client, Session_, users, audit_spy):
    supplier_id = make_supplier(Session_, users)
    i1, i2 = make_item(Session_), make_item(Session_)
    r = client.post("/api/purchases", headers=users[W]["headers"], json={
        "supplier_id": supplier_id, "reference_no": " PO-2026/001 ", "ordered_on": "2026-12-02",
        "items": [{"item_id": i1, "quantity": 3, "unit_price": "12.5"},
                  {"item_id": i2, "quantity": 7, "unit_price": "0"}]})
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["status"] == "draft"
    assert body["reference_no"] == "PO-2026/001"
    assert body["total_amount"] == "37.50"
    assert body["created_by"] == users[W]["id"]
    assert body["received_at"] is None and body["received_by"] is None
    assert body["items"] == [{"item_id": i1, "quantity": 3, "unit_price": "12.50"},
                             {"item_id": i2, "quantity": 7, "unit_price": "0.00"}]
    assert audit_spy == [{"action": "purchase_create", "actor_id": users[W]["id"],
                          "target": f"purchase:{body['id']}",
                          "details": {"supplier_id": supplier_id, "total_amount": "37.50",
                                      "lines": 2}}]
    with Session_() as db:
        assert db.get(Purchase, body["id"]).total_amount == Decimal("37.50")


def test_client_supplied_total_is_never_stored(client, Session_, users, audit_spy):
    """A client total is refused (extra="forbid"), so it can never be stored; the
    same body without it gets the server-computed total."""
    body = new_body(Session_, users, total_amount="1.00")
    r = client.post("/api/purchases", headers=users[W]["headers"], json=body)
    assert r.status_code == 422
    assert audit_spy == []
    with Session_() as db:
        assert db.scalar(select(Purchase).where(Purchase.reference_no == body["reference_no"])) is None
    del body["total_amount"]
    r = client.post("/api/purchases", headers=users[W]["headers"], json=body)
    assert r.status_code == 201
    assert r.json()["total_amount"] == "37.50"


def test_line_level_total_or_status_is_refused(client, Session_, users):
    body = new_body(Session_, users)
    body["items"][0]["line_total"] = "999.00"
    assert client.post("/api/purchases", headers=users[W]["headers"], json=body).status_code == 422
    body = new_body(Session_, users, status="ordered")
    assert client.post("/api/purchases", headers=users[W]["headers"], json=body).status_code == 422


def _line(item_id=1, quantity=1, unit_price="1.00"):
    return {"item_id": item_id, "quantity": quantity, "unit_price": unit_price}


@pytest.mark.parametrize("change", [
    {"items": []},
    {"items": None},
    {"items": [_line(quantity=0)]},
    {"items": [_line(quantity=-2)]},
    {"items": [_line(quantity=1.5)]},
    {"items": [_line(quantity="2")]},
    {"items": [_line(unit_price="-1.00")]},
    {"items": [_line(unit_price=12.5)]},          # JSON number, not a decimal string
    {"items": [_line(unit_price="1.999")]},
    {"items": [_line(unit_price="12345678901.00")]},
    {"items": [_line(item_id=0)]},
    {"items": [_line(item_id=5), _line(item_id=5)]},   # duplicate item
    {"items": [_line(i) for i in range(1, 102)]},      # more than 100 lines
    {"reference_no": ""},
    {"reference_no": "has space"},
    {"supplier_id": 0},
    {"ordered_on": "not-a-date"},
    {"donation_id": 0},
    {"donation_id": -1},
    {"donation_id": "1"},
    {"donation_id": True},
])
def test_create_purchase_invalid_body_is_422(client, Session_, users, audit_spy, change):
    body = {"supplier_id": 1, "reference_no": "PO-BAD", "items": [_line()]}
    body.update(change)
    r = client.post("/api/purchases", headers=users[W]["headers"], json=body)
    assert r.status_code == 422, r.text
    assert r.json()["error"]["code"] == "VALIDATION_ERROR"
    assert audit_spy == []


def test_create_with_missing_supplier_is_404(client, Session_, users, audit_spy):
    r = client.post("/api/purchases", headers=users[W]["headers"],
                    json=new_body(Session_, users, supplier_id=999999))
    assert r.status_code == 404
    assert r.json()["error"]["code"] == "SUPPLIER_NOT_FOUND"
    assert audit_spy == []


def test_create_with_inactive_supplier_is_409(client, Session_, users, audit_spy):
    r = client.post("/api/purchases", headers=users[W]["headers"],
                    json=new_body(Session_, users, supplier_id=make_supplier(Session_, users, "inactive")))
    assert r.status_code == 409
    assert r.json()["error"]["code"] == "INVALID_STATE"
    assert audit_spy == []


def test_create_with_missing_item_is_404(client, Session_, users, audit_spy):
    body = new_body(Session_, users)
    body["items"].append(_line(item_id=999999))
    r = client.post("/api/purchases", headers=users[W]["headers"], json=body)
    assert r.status_code == 404
    assert r.json()["error"]["code"] == "ITEM_NOT_FOUND"
    assert audit_spy == []


def test_create_with_inactive_item_is_409(client, Session_, users, audit_spy):
    body = new_body(Session_, users)
    body["items"].append(_line(item_id=make_item(Session_, status="inactive")))
    r = client.post("/api/purchases", headers=users[W]["headers"], json=body)
    assert r.status_code == 409
    assert r.json()["error"]["code"] == "INVALID_STATE"
    assert audit_spy == []


def test_create_duplicate_reference_is_409(client, Session_, users, audit_spy):
    body = new_body(Session_, users)
    assert client.post("/api/purchases", headers=users[W]["headers"], json=body).status_code == 201
    audit_spy.clear()
    r = client.post("/api/purchases", headers=users[W]["headers"], json=body)
    assert r.status_code == 409
    assert r.json()["error"]["code"] == "DUPLICATE"
    assert audit_spy == []


def test_create_total_too_large_is_422(client, Session_, users, audit_spy):
    body = new_body(Session_, users)
    body["items"] = [_line(item_id=make_item(Session_), quantity=1000, unit_price="9999999999.99")]
    r = client.post("/api/purchases", headers=users[W]["headers"], json=body)
    assert r.status_code == 422
    assert audit_spy == []


# ---------- read ----------

def test_get_purchase_has_lines(client, Session_, users):
    item_id = make_item(Session_)
    purchase_id = make_purchase(Session_, users, lines=[(item_id, 4, "2.25")])
    r = client.get(f"/api/purchases/{purchase_id}", headers=users[U]["headers"])
    assert r.status_code == 200
    body = r.json()
    assert body["items"] == [{"item_id": item_id, "quantity": 4, "unit_price": "2.25"}]
    assert body["total_amount"] == "9.00"


def test_get_missing_purchase_is_404(client, users):
    r = client.get("/api/purchases/999999", headers=users[A]["headers"])
    assert r.status_code == 404
    assert r.json()["error"]["code"] == "PURCHASE_NOT_FOUND"


def test_list_purchases_paginated_and_filtered(client, Session_, users):
    supplier_id = make_supplier(Session_, users)
    ids = [make_purchase(Session_, users, supplier_id=supplier_id) for _ in range(3)]
    cancelled = make_purchase(Session_, users, supplier_id=supplier_id, status="cancelled")
    r = client.get("/api/purchases", headers=users[A]["headers"],
                   params={"supplier_id": supplier_id, "status": "draft", "page_size": 2})
    body = r.json()
    assert r.status_code == 200
    assert body["total"] == 3
    assert [p["id"] for p in body["items"]] == ids[:2]
    assert all(len(p["items"]) == 1 for p in body["items"])
    r = client.get("/api/purchases", headers=users[A]["headers"],
                   params={"supplier_id": supplier_id, "status": "cancelled"})
    assert [p["id"] for p in r.json()["items"]] == [cancelled]


def test_list_purchases_date_filter(client, Session_, users):
    supplier_id = make_supplier(Session_, users)
    early = make_purchase(Session_, users, supplier_id=supplier_id)
    late = make_purchase(Session_, users, supplier_id=supplier_id)
    with Session_() as db:
        db.get(Purchase, early).ordered_on = date(2026, 1, 10)
        db.get(Purchase, late).ordered_on = date(2026, 6, 10)
        db.commit()
    r = client.get("/api/purchases", headers=users[W]["headers"],
                   params={"supplier_id": supplier_id, "from": "2026-03-01", "to": "2026-12-31"})
    assert [p["id"] for p in r.json()["items"]] == [late]


def test_list_purchases_bad_status_filter_is_422(client, users):
    r = client.get("/api/purchases", headers=users[A]["headers"], params={"status": "deleted"})
    assert r.status_code == 422


# ---------- update (draft only) ----------

def test_update_replaces_lines_and_recomputes_total(client, Session_, users, audit_spy):
    keep, drop, new = make_item(Session_), make_item(Session_), make_item(Session_)
    purchase_id = make_purchase(Session_, users, lines=[(keep, 1, "5.00"), (drop, 1, "5.00")])
    r = client.patch(f"/api/purchases/{purchase_id}", headers=users[W]["headers"], json={
        "items": [{"item_id": keep, "quantity": 10, "unit_price": "1.10"},
                  {"item_id": new, "quantity": 1, "unit_price": "0.90"}]})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["total_amount"] == "11.90"
    assert sorted(l["item_id"] for l in body["items"]) == sorted([keep, new])
    assert audit_spy == [{"action": "purchase_update", "actor_id": users[W]["id"],
                          "target": f"purchase:{purchase_id}",
                          "details": {"fields": ["items"], "total_amount": "11.90"}}]


def test_update_ordered_on_only_keeps_lines(client, Session_, users, audit_spy):
    purchase_id = make_purchase(Session_, users)
    r = client.patch(f"/api/purchases/{purchase_id}", headers=users[W]["headers"],
                     json={"ordered_on": "2026-12-03"})
    assert r.status_code == 200
    assert r.json()["ordered_on"] == "2026-12-03"
    assert r.json()["total_amount"] == "20.00" and len(r.json()["items"]) == 1
    assert audit_spy[0]["details"] == {"fields": ["ordered_on"], "total_amount": "20.00"}


@pytest.mark.parametrize("bad", [
    {}, {"items": []}, {"items": None}, {"total_amount": "1.00"}, {"status": "ordered"},
    {"supplier_id": 1}, {"reference_no": "PO-NEW"},
])
def test_update_invalid_body_is_422(client, Session_, users, audit_spy, bad):
    purchase_id = make_purchase(Session_, users)
    r = client.patch(f"/api/purchases/{purchase_id}", headers=users[W]["headers"], json=bad)
    assert r.status_code == 422
    assert audit_spy == []


@pytest.mark.parametrize("status", ["ordered", "received", "cancelled"])
def test_update_non_draft_is_409(client, Session_, users, audit_spy, status):
    purchase_id = make_purchase(Session_, users, status=status)
    r = client.patch(f"/api/purchases/{purchase_id}", headers=users[W]["headers"],
                     json={"ordered_on": "2026-12-03"})
    assert r.status_code == 409
    assert r.json()["error"]["code"] == "INVALID_STATE"
    assert audit_spy == []


def test_update_with_inactive_item_is_409_and_keeps_old_lines(client, Session_, users, audit_spy):
    purchase_id = make_purchase(Session_, users)
    r = client.patch(f"/api/purchases/{purchase_id}", headers=users[W]["headers"], json={
        "items": [_line(item_id=make_item(Session_, status="inactive"))]})
    assert r.status_code == 409
    got = client.get(f"/api/purchases/{purchase_id}", headers=users[W]["headers"]).json()
    assert got["total_amount"] == "20.00" and len(got["items"]) == 1


def test_update_missing_purchase_is_404(client, users, audit_spy):
    r = client.patch("/api/purchases/999999", headers=users[W]["headers"],
                     json={"ordered_on": "2026-12-03"})
    assert r.status_code == 404
    assert r.json()["error"]["code"] == "PURCHASE_NOT_FOUND"


# ---------- order ----------

def test_order_draft_sets_ordered_and_date(client, Session_, users, audit_spy):
    purchase_id = make_purchase(Session_, users)
    r = client.post(f"/api/purchases/{purchase_id}/order", headers=users[W]["headers"])
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "ordered"
    assert r.json()["ordered_on"] is not None
    assert audit_spy == [{"action": "purchase_order", "actor_id": users[W]["id"],
                          "target": f"purchase:{purchase_id}",
                          "details": {"from": "draft", "to": "ordered", "total_amount": "20.00"}}]


def test_order_keeps_given_ordered_on(client, Session_, users):
    purchase_id = make_purchase(Session_, users)
    client.patch(f"/api/purchases/{purchase_id}", headers=users[W]["headers"],
                 json={"ordered_on": "2026-11-30"})
    r = client.post(f"/api/purchases/{purchase_id}/order", headers=users[W]["headers"])
    assert r.json()["ordered_on"] == "2026-11-30"


@pytest.mark.parametrize("status", ["ordered", "received", "cancelled"])
def test_order_wrong_state_is_409(client, Session_, users, audit_spy, status):
    purchase_id = make_purchase(Session_, users, status=status)
    r = client.post(f"/api/purchases/{purchase_id}/order", headers=users[W]["headers"])
    assert r.status_code == 409
    assert r.json()["error"]["code"] == "INVALID_STATE"
    assert audit_spy == []


def test_order_missing_purchase_is_404(client, users):
    r = client.post("/api/purchases/999999/order", headers=users[W]["headers"])
    assert r.status_code == 404


# ---------- cancel ----------

@pytest.mark.parametrize("start", ["draft", "ordered"])
def test_cancel_draft_or_ordered(client, Session_, users, audit_spy, start):
    purchase_id = make_purchase(Session_, users, status=start)
    r = client.post(f"/api/purchases/{purchase_id}/cancel", headers=users[W]["headers"],
                    json={"reason": "  Supplier out of stock "})
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "cancelled"
    assert audit_spy == [{"action": "purchase_cancel", "actor_id": users[W]["id"],
                          "target": f"purchase:{purchase_id}",
                          "details": {"from": start, "to": "cancelled", "total_amount": "20.00",
                                      "reason": "Supplier out of stock"}}]
    with Session_() as db:  # never deleted
        assert db.get(Purchase, purchase_id) is not None


@pytest.mark.parametrize("status", ["received", "cancelled"])
def test_cancel_wrong_state_is_409(client, Session_, users, audit_spy, status):
    purchase_id = make_purchase(Session_, users, status=status)
    r = client.post(f"/api/purchases/{purchase_id}/cancel", headers=users[W]["headers"],
                    json={"reason": "Too late"})
    assert r.status_code == 409
    assert r.json()["error"]["code"] == "INVALID_STATE"
    assert audit_spy == []


@pytest.mark.parametrize("bad", [None, {}, {"reason": "  "}, {"reason": "x" * 256},
                                 {"reason": "ok", "status": "draft"}])
def test_cancel_invalid_body_is_422(client, Session_, users, audit_spy, bad):
    purchase_id = make_purchase(Session_, users)
    kwargs = {} if bad is None else {"json": bad}
    r = client.post(f"/api/purchases/{purchase_id}/cancel", headers=users[W]["headers"], **kwargs)
    assert r.status_code == 422
    assert audit_spy == []


def test_cancel_missing_purchase_is_404(client, users):
    r = client.post("/api/purchases/999999/cancel", headers=users[W]["headers"],
                    json={"reason": "x"})
    assert r.status_code == 404


# ---------- P1-01: optional donation_id (migration 0005, Q13) ----------

def make_donation(Session_, users, status="recorded") -> int:
    with Session_() as db:
        donor = Donor(donor_type="individual", display_name=f"P Donor {next(_n)}",
                      created_by=users[A]["id"])
        db.add(donor)
        db.flush()
        donation = Donation(donor_id=donor.id, donation_type="cash", amount=Decimal("100.00"),
                            received_on=date(2026, 12, 1), status=status,
                            void_reason="Synthetic test" if status == "void" else None,
                            created_by=users[A]["id"])
        db.add(donation)
        db.commit()
        return donation.id


def test_create_purchase_with_donation_links_and_audits(client, Session_, users, audit_spy):
    donation_id = make_donation(Session_, users)
    body = new_body(Session_, users, donation_id=donation_id)
    r = client.post("/api/purchases", headers=users[W]["headers"], json=body)
    assert r.status_code == 201, r.text
    assert r.json()["donation_id"] == donation_id
    assert audit_spy[0]["details"]["donation_id"] == donation_id
    with Session_() as db:
        assert db.get(Purchase, r.json()["id"]).donation_id == donation_id
    got = client.get(f"/api/purchases/{r.json()['id']}", headers=users[W]["headers"])
    assert got.json()["donation_id"] == donation_id


def test_create_purchase_without_donation_has_null_and_no_audit_key(client, Session_, users, audit_spy):
    r = client.post("/api/purchases", headers=users[W]["headers"], json=new_body(Session_, users))
    assert r.status_code == 201, r.text
    assert r.json()["donation_id"] is None
    assert "donation_id" not in audit_spy[0]["details"]


def test_create_purchase_with_void_donation_is_422(client, Session_, users, audit_spy):
    donation_id = make_donation(Session_, users, status="void")
    r = client.post("/api/purchases", headers=users[W]["headers"],
                    json=new_body(Session_, users, donation_id=donation_id))
    assert r.status_code == 422, r.text
    assert r.json()["error"]["code"] == "VALIDATION_ERROR"
    assert audit_spy == []


def test_create_purchase_with_missing_donation_is_422(client, Session_, users, audit_spy):
    r = client.post("/api/purchases", headers=users[W]["headers"],
                    json=new_body(Session_, users, donation_id=999999))
    assert r.status_code == 422, r.text
    assert r.json()["error"]["code"] == "VALIDATION_ERROR"
    assert audit_spy == []
