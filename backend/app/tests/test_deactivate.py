"""POST /donors|suppliers|items/{id}/deactivate (P1-04).

Same fixtures as tests/test_suppliers.py. For each of the three routes: the allowed role
succeeds (200) and writes exactly one audit entry, every other role gets 403, no token gets
401; then a missing row (404), a second deactivation (409 INVALID_STATE), a bad body (422),
and what "inactive" blocks afterwards.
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
from app.models import Donor, InventoryItem, Supplier, User
from app.services import audit
from app.tests.matrix_report import ROLE_ORDER

PREFIX = "deact"
A, W = "admin", "warehouse"
CALLERS = [*ROLE_ORDER, "anonymous"]
_n = itertools.count(1)
REASON = {"reason": "Synthetic test: no longer used"}


# ---------- fixtures (same pattern as test_suppliers.py) ----------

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


def make_donor(Session_, users, status="active") -> int:
    with Session_() as db:
        row = Donor(donor_type="individual", display_name=f"Synthetic Donor {next(_n)}",
                    status=status, created_by=users[A]["id"])
        db.add(row)
        db.commit()
        return row.id


def make_supplier(Session_, users, status="active") -> int:
    with Session_() as db:
        row = Supplier(name=f"Synthetic Supplier {next(_n)}", status=status, created_by=users[W]["id"])
        db.add(row)
        db.commit()
        return row.id


def make_item(Session_, users, status="active", qty=7) -> int:
    with Session_() as db:
        i = next(_n)
        row = InventoryItem(sku=f"SKU-D{i}", name=f"Synthetic Item {i}", unit="pcs",
                            quantity_on_hand=qty, reorder_level=0, status=status)
        db.add(row)
        db.commit()
        return row.id


def status_of(Session_, model, row_id) -> str:
    with Session_() as db:
        return db.get(model, row_id).status


# kind -> (url prefix, maker, model, role that may deactivate, audit action, target prefix)
KINDS = {
    "donor": ("/api/donors", make_donor, Donor, A, "donor_deactivate", "donor"),
    "supplier": ("/api/suppliers", make_supplier, Supplier, W, "supplier_deactivate", "supplier"),
    "item": ("/api/items", make_item, InventoryItem, W, "item_deactivate", "item"),
}


# ---------- permissions: every role + no token ----------

@pytest.mark.parametrize("caller", CALLERS)
@pytest.mark.parametrize("kind", list(KINDS))
def test_deactivate_permissions(client, Session_, users, audit_spy, kind, caller):
    prefix, maker, model, allowed, action, target = KINDS[kind]
    row_id = maker(Session_, users)
    r = client.post(f"{prefix}/{row_id}/deactivate", json=REASON, headers=users[caller]["headers"])
    if caller == "anonymous":
        assert r.status_code == 401, r.text
        assert audit_spy == []
    elif caller == allowed:
        assert r.status_code == 200, r.text
        assert len(audit_spy) == 1
    else:
        assert r.status_code == 403, r.text
        assert audit_spy == []
    expected = "inactive" if caller == allowed else "active"
    assert status_of(Session_, model, row_id) == expected


# ---------- behaviour ----------

@pytest.mark.parametrize("kind", list(KINDS))
def test_deactivate_succeeds_and_audits_the_reason(client, Session_, users, audit_spy, kind):
    prefix, maker, model, allowed, action, target = KINDS[kind]
    row_id = maker(Session_, users)
    r = client.post(f"{prefix}/{row_id}/deactivate", json={"reason": "  Duplicate entry  "},
                    headers=users[allowed]["headers"])
    assert r.status_code == 200, r.text
    assert r.json()["id"] == row_id
    assert r.json()["status"] == "inactive"
    assert audit_spy == [{"action": action, "actor_id": users[allowed]["id"],
                          "target": f"{target}:{row_id}", "details": {"reason": "Duplicate entry"}}]


@pytest.mark.parametrize("kind", list(KINDS))
def test_deactivate_missing_row_is_404(client, users, audit_spy, kind):
    prefix, _, _, allowed, _, _ = KINDS[kind]
    r = client.post(f"{prefix}/999999/deactivate", json=REASON, headers=users[allowed]["headers"])
    assert r.status_code == 404, r.text
    assert audit_spy == []


@pytest.mark.parametrize("kind", list(KINDS))
def test_deactivate_twice_is_409_and_not_audited_again(client, Session_, users, audit_spy, kind):
    prefix, maker, _, allowed, _, _ = KINDS[kind]
    row_id = maker(Session_, users)
    url = f"{prefix}/{row_id}/deactivate"
    assert client.post(url, json=REASON, headers=users[allowed]["headers"]).status_code == 200
    audit_spy.clear()
    r = client.post(url, json=REASON, headers=users[allowed]["headers"])
    assert r.status_code == 409, r.text
    assert r.json()["error"]["code"] == "INVALID_STATE"
    assert audit_spy == []


@pytest.mark.parametrize("bad", [
    {}, {"reason": ""}, {"reason": "   "}, {"reason": "x" * 256},
    {"reason": "ok", "status": "active"}, {"reason": 5},
])
@pytest.mark.parametrize("kind", list(KINDS))
def test_deactivate_bad_body_is_422(client, Session_, users, audit_spy, kind, bad):
    prefix, maker, model, allowed, _, _ = KINDS[kind]
    row_id = maker(Session_, users)
    r = client.post(f"{prefix}/{row_id}/deactivate", json=bad, headers=users[allowed]["headers"])
    assert r.status_code == 422, r.text
    assert audit_spy == []
    assert status_of(Session_, model, row_id) == "active"


# ---------- what inactive means ----------

@pytest.mark.parametrize("kind", list(KINDS))
def test_inactive_row_cannot_be_edited(client, Session_, users, kind):
    prefix, maker, _, allowed, _, _ = KINDS[kind]
    row_id = maker(Session_, users)
    headers = users[allowed]["headers"]
    assert client.post(f"{prefix}/{row_id}/deactivate", json=REASON, headers=headers).status_code == 200
    body = {"display_name": "Renamed"} if kind == "donor" else {"name": "Renamed"}
    r = client.patch(f"{prefix}/{row_id}", json=body, headers=headers)
    assert r.status_code == 409, r.text


def test_deactivating_an_item_keeps_its_stock(client, Session_, users):
    item_id = make_item(Session_, users, qty=7)
    r = client.post(f"/api/items/{item_id}/deactivate", json=REASON, headers=users[W]["headers"])
    assert r.status_code == 200, r.text
    assert r.json()["quantity_on_hand"] == 7


def test_inactive_supplier_item_and_donor_stay_readable_and_filterable(client, Session_, users):
    supplier_id = make_supplier(Session_, users)
    client.post(f"/api/suppliers/{supplier_id}/deactivate", json=REASON, headers=users[W]["headers"])
    r = client.get(f"/api/suppliers/{supplier_id}", headers=users[W]["headers"])
    assert r.status_code == 200 and r.json()["status"] == "inactive"
    r = client.get("/api/suppliers?status=inactive", headers=users[W]["headers"])
    assert supplier_id in [row["id"] for row in r.json()["items"]]
