"""POST /inventory/donation-receipts and POST /inventory/damage (P1-03).

Same fixtures as tests/test_deactivate.py. Both routes need record_stock_movements
(warehouse only). Each success writes exactly one stock movement and one audit entry;
every failure writes neither and leaves stock unchanged.
"""
import itertools
from datetime import date
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.security import create_access_token
from app.db.base import Base
from app.db.session import get_db
from app.main import app
from app.models import Donation, Donor, InventoryItem, StockMovement, User
from app.services import audit
from app.tests.matrix_report import ROLE_ORDER

PREFIX = "rcpt"
A, W = "admin", "warehouse"
CALLERS = [*ROLE_ORDER, "anonymous"]
_n = itertools.count(1)


# ---------- fixtures (same pattern as test_deactivate.py) ----------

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


def make_item(Session_, qty=0, status="active") -> int:
    with Session_() as db:
        i = next(_n)
        row = InventoryItem(sku=f"SKU-R{i}", name=f"Synthetic Item {i}", unit="pcs",
                            quantity_on_hand=qty, reorder_level=0, status=status)
        db.add(row)
        db.commit()
        return row.id


def make_donation(Session_, users, donation_type="in_kind", status="recorded") -> int:
    with Session_() as db:
        donor = Donor(donor_type="individual", display_name=f"Synthetic Donor {next(_n)}",
                      created_by=users[A]["id"])
        db.add(donor)
        db.flush()
        donation = Donation(
            donor_id=donor.id, donation_type=donation_type,
            amount=Decimal("50.00") if donation_type == "cash" else None,
            received_on=date(2026, 12, 1), status=status,
            void_reason="Synthetic test" if status == "void" else None,
            created_by=users[A]["id"])
        db.add(donation)
        db.commit()
        return donation.id


def stock_of(Session_, item_id) -> int:
    with Session_() as db:
        return db.get(InventoryItem, item_id).quantity_on_hand


def movement_count(Session_, item_id) -> int:
    with Session_() as db:
        return db.scalar(select(func.count()).select_from(StockMovement)
                         .where(StockMovement.item_id == item_id))


def receipt_body(Session_, users, **over):
    body = {"donation_id": make_donation(Session_, users), "item_id": make_item(Session_, qty=5),
            "quantity": 4}
    body.update(over)
    return body


def damage_body(Session_, **over):
    body = {"item_id": make_item(Session_, qty=5), "quantity": 2, "note": "Water damage in transit"}
    body.update(over)
    return body


# ---------- permissions: every role + no token ----------

@pytest.mark.parametrize("caller", CALLERS)
@pytest.mark.parametrize("path", ["/api/inventory/donation-receipts", "/api/inventory/damage"])
def test_permissions(client, Session_, users, audit_spy, path, caller):
    body = receipt_body(Session_, users) if "donation" in path else damage_body(Session_)
    r = client.post(path, json=body, headers=users[caller]["headers"])
    expected = 401 if caller == "anonymous" else (201 if caller == W else 403)
    assert r.status_code == expected, r.text
    assert len(audit_spy) == (1 if expected == 201 else 0)
    assert movement_count(Session_, body["item_id"]) == (1 if expected == 201 else 0)


# ---------- donation receipts ----------

def test_donation_receipt_adds_stock_and_writes_one_movement_and_audit(client, Session_, users, audit_spy):
    body = receipt_body(Session_, users, note="  Delivered by donor  ")
    r = client.post("/api/inventory/donation-receipts", json=body, headers=users[W]["headers"])
    assert r.status_code == 201, r.text
    m = r.json()
    assert (m["movement_type"], m["reason"], m["quantity"]) == ("IN", "donation_receipt", 4)
    assert m["reference_id"] == body["donation_id"]
    assert m["item_id"] == body["item_id"]
    assert m["note"] == "Delivered by donor"
    assert m["user_id"] == users[W]["id"]
    assert stock_of(Session_, body["item_id"]) == 9
    assert movement_count(Session_, body["item_id"]) == 1
    assert audit_spy == [{"action": "stock_movement_create", "actor_id": users[W]["id"],
                          "target": f"stock_movement:{m['id']}",
                          "details": {"item_id": body["item_id"], "movement_type": "IN",
                                      "quantity": 4, "reason": "donation_receipt",
                                      "donation_id": body["donation_id"]}}]


def test_donation_receipt_note_is_optional_and_blank_becomes_none(client, Session_, users):
    r = client.post("/api/inventory/donation-receipts", headers=users[W]["headers"],
                    json=receipt_body(Session_, users, note="   "))
    assert r.status_code == 201, r.text
    assert r.json()["note"] is None


def test_one_donation_can_be_received_twice(client, Session_, users):
    donation_id = make_donation(Session_, users)
    item_id = make_item(Session_)
    for _ in range(2):
        r = client.post("/api/inventory/donation-receipts", headers=users[W]["headers"],
                        json={"donation_id": donation_id, "item_id": item_id, "quantity": 3})
        assert r.status_code == 201, r.text
    assert stock_of(Session_, item_id) == 6
    assert movement_count(Session_, item_id) == 2


@pytest.mark.parametrize("kind,code,status", [
    ("missing_donation", "DONATION_NOT_FOUND", 404),
    ("missing_item", "ITEM_NOT_FOUND", 404),
    ("cash_donation", "INVALID_STATE", 409),
    ("void_donation", "INVALID_STATE", 409),
    ("inactive_item", "INVALID_STATE", 409),
])
def test_donation_receipt_refusals_change_nothing(client, Session_, users, audit_spy, kind, code, status):
    body = receipt_body(Session_, users)
    if kind == "missing_donation":
        body["donation_id"] = 999999
    elif kind == "missing_item":
        body["item_id"] = 999999
    elif kind == "cash_donation":
        body["donation_id"] = make_donation(Session_, users, donation_type="cash")
    elif kind == "void_donation":
        body["donation_id"] = make_donation(Session_, users, status="void")
    elif kind == "inactive_item":
        body["item_id"] = make_item(Session_, qty=5, status="inactive")
    r = client.post("/api/inventory/donation-receipts", json=body, headers=users[W]["headers"])
    assert r.status_code == status, r.text
    assert r.json()["error"]["code"] == code
    assert audit_spy == []
    if kind != "missing_item":
        assert stock_of(Session_, body["item_id"]) == 5
        assert movement_count(Session_, body["item_id"]) == 0


@pytest.mark.parametrize("bad", [
    {"donation_id": 0}, {"item_id": 0}, {"quantity": 0}, {"quantity": -1}, {"quantity": "3"},
    {"quantity": True}, {"quantity": 2_147_483_648}, {"note": "x" * 256},
    {"reason": "adjustment_count"}, {"reference_id": 5},
])
def test_donation_receipt_bad_body_is_422(client, Session_, users, audit_spy, bad):
    body = receipt_body(Session_, users)
    body.update(bad)
    r = client.post("/api/inventory/donation-receipts", json=body, headers=users[W]["headers"])
    assert r.status_code == 422, r.text
    assert audit_spy == []
    assert movement_count(Session_, body["item_id"]) == 0


@pytest.mark.parametrize("missing", ["donation_id", "item_id", "quantity"])
def test_donation_receipt_missing_field_is_422(client, Session_, users, audit_spy, missing):
    body = receipt_body(Session_, users)
    del body[missing]
    r = client.post("/api/inventory/donation-receipts", json=body, headers=users[W]["headers"])
    assert r.status_code == 422, r.text
    assert audit_spy == []


# ---------- damage ----------

def test_damage_removes_stock_and_writes_one_movement_and_audit(client, Session_, users, audit_spy):
    body = damage_body(Session_, note="  Spoiled by flood  ")
    r = client.post("/api/inventory/damage", json=body, headers=users[W]["headers"])
    assert r.status_code == 201, r.text
    m = r.json()
    assert (m["movement_type"], m["reason"], m["quantity"]) == ("OUT", "adjustment_damage", 2)
    assert m["reference_id"] is None
    assert m["note"] == "Spoiled by flood"
    assert stock_of(Session_, body["item_id"]) == 3
    assert movement_count(Session_, body["item_id"]) == 1
    assert audit_spy == [{"action": "stock_movement_create", "actor_id": users[W]["id"],
                          "target": f"stock_movement:{m['id']}",
                          "details": {"item_id": body["item_id"], "movement_type": "OUT",
                                      "quantity": 2, "reason": "adjustment_damage"}}]


def test_damage_can_take_stock_to_exactly_zero(client, Session_, users):
    body = damage_body(Session_, quantity=5)
    r = client.post("/api/inventory/damage", json=body, headers=users[W]["headers"])
    assert r.status_code == 201, r.text
    assert stock_of(Session_, body["item_id"]) == 0


@pytest.mark.parametrize("kind,code,status", [
    ("too_much", "STOCK_TOO_LOW", 409),
    ("missing_item", "ITEM_NOT_FOUND", 404),
    ("inactive_item", "INVALID_STATE", 409),
])
def test_damage_refusals_change_nothing(client, Session_, users, audit_spy, kind, code, status):
    body = damage_body(Session_)
    if kind == "too_much":
        body["quantity"] = 6
    elif kind == "missing_item":
        body["item_id"] = 999999
    elif kind == "inactive_item":
        body["item_id"] = make_item(Session_, qty=5, status="inactive")
    r = client.post("/api/inventory/damage", json=body, headers=users[W]["headers"])
    assert r.status_code == status, r.text
    assert r.json()["error"]["code"] == code
    assert audit_spy == []
    if kind != "missing_item":
        assert stock_of(Session_, body["item_id"]) == 5
        assert movement_count(Session_, body["item_id"]) == 0


@pytest.mark.parametrize("bad", [
    {"quantity": 0}, {"quantity": -2}, {"quantity": "2"}, {"item_id": 0},
    {"note": ""}, {"note": "   "}, {"note": "x" * 256},
    {"direction": "out"}, {"reason": "adjustment_count"},
])
def test_damage_bad_body_is_422(client, Session_, users, audit_spy, bad):
    body = damage_body(Session_)
    body.update(bad)
    r = client.post("/api/inventory/damage", json=body, headers=users[W]["headers"])
    assert r.status_code == 422, r.text
    assert audit_spy == []
    assert stock_of(Session_, body["item_id"]) == 5 if "item_id" not in bad else True


def test_damage_requires_a_note(client, Session_, users, audit_spy):
    body = damage_body(Session_)
    del body["note"]
    r = client.post("/api/inventory/damage", json=body, headers=users[W]["headers"])
    assert r.status_code == 422, r.text
    assert audit_spy == []


def test_new_movements_show_up_in_the_movement_list_by_reason(client, Session_, users):
    donation = receipt_body(Session_, users)
    client.post("/api/inventory/donation-receipts", json=donation, headers=users[W]["headers"])
    damage = damage_body(Session_)
    client.post("/api/inventory/damage", json=damage, headers=users[W]["headers"])
    for reason, item_id in (("donation_receipt", donation["item_id"]),
                            ("adjustment_damage", damage["item_id"])):
        r = client.get("/api/inventory/movements", params={"reason": reason, "item_id": item_id},
                       headers=users[A]["headers"])
        assert r.status_code == 200, r.text
        assert r.json()["total"] == 1
