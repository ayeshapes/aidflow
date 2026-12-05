"""Goods receipt: POST /purchases/{id}/receive (record_stock_movements).

Locks the purchase row, requires status ordered (else 409
PURCHASE_NOT_RECEIVABLE), writes one IN movement per line through
stock.apply_movement (reason purchase_receipt, reference_id = purchase id) and
sets status received in ONE commit (decision D11).
Fixtures follow tests/test_permissions.py.
"""
import itertools
from decimal import Decimal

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
from app.models import InventoryItem, Purchase, PurchaseItem, StockMovement, Supplier, User
from app.services import audit, stock
from app.services import purchases as purchases_svc
from app.tests.matrix_report import ROLE_ORDER

PREFIX = "gr"
A, W, F, U = "admin", "warehouse", "field", "auditor"
RECORD = {W}            # record_stock_movements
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


def make_purchase(Session_, users, status="ordered", lines=None) -> int:
    """lines: [(item_id, quantity)]; default two lines on fresh items."""
    lines = lines or [(make_item(Session_, qty=1), 4), (make_item(Session_, qty=0), 6)]
    with Session_() as db:
        s = Supplier(name=f"GR Supplier {next(_n)}", status="active", created_by=users[W]["id"])
        db.add(s)
        db.flush()
        p = Purchase(supplier_id=s.id, reference_no=f"PO-GR{next(_n)}", status=status,
                     total_amount=Decimal(sum(q for _, q in lines)), created_by=users[W]["id"])
        db.add(p)
        db.flush()
        for item_id, q in lines:
            db.add(PurchaseItem(purchase_id=p.id, item_id=item_id, quantity=q, unit_price=Decimal("1.00")))
        db.commit()
        return p.id


def purchase_row(Session_, purchase_id) -> Purchase:
    with Session_() as db:
        return db.get(Purchase, purchase_id)


def line_items(Session_, purchase_id) -> list[int]:
    with Session_() as db:
        return list(db.scalars(select(PurchaseItem.item_id).where(PurchaseItem.purchase_id == purchase_id)
                               .order_by(PurchaseItem.id)))


def receive(client, users, purchase_id, caller=W):
    return client.post(f"/api/purchases/{purchase_id}/receive", headers=users[caller]["headers"])


# ---------- permissions ----------

@pytest.mark.parametrize("caller", CALLERS)
def test_receive_permissions(client, Session_, users, audit_spy, caller):
    purchase_id = make_purchase(Session_, users)
    r = receive(client, users, purchase_id, caller)
    check_permission(r, caller, RECORD, 200, "POST", audit_spy)
    if caller not in RECORD:
        assert purchase_row(Session_, purchase_id).status == "ordered"
        assert movements_for(Session_, reason="purchase_receipt", reference_id=purchase_id) == []


@pytest.mark.parametrize("caller", [U, F])
def test_auditor_and_field_cannot_receive(client, Session_, users, audit_spy, caller):
    purchase_id = make_purchase(Session_, users)
    items = line_items(Session_, purchase_id)
    r = receive(client, users, purchase_id, caller)
    assert r.status_code == 403
    assert r.json()["error"]["code"] == "FORBIDDEN"
    assert [stock_of(Session_, i) for i in items] == [1, 0]
    assert purchase_row(Session_, purchase_id).status == "ordered"
    assert audit_spy == []


# ---------- receive ----------

def test_receive_adds_stock_per_line_and_sets_received(client, Session_, users, audit_spy):
    purchase_id = make_purchase(Session_, users)
    i1, i2 = line_items(Session_, purchase_id)
    r = receive(client, users, purchase_id)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["status"] == "received"
    assert body["received_by"] == users[W]["id"]
    assert body["received_at"] is not None
    assert body["items"] == [{"item_id": i1, "quantity": 4, "unit_price": "1.00"},
                             {"item_id": i2, "quantity": 6, "unit_price": "1.00"}]
    assert (stock_of(Session_, i1), stock_of(Session_, i2)) == (5, 6)
    moves = movements_for(Session_, reference_id=purchase_id, reason="purchase_receipt")
    assert [(m.item_id, m.movement_type, m.quantity, m.user_id) for m in moves] == [
        (i1, "IN", 4, users[W]["id"]), (i2, "IN", 6, users[W]["id"])]
    row = purchase_row(Session_, purchase_id)
    assert (row.status, row.received_by) == ("received", users[W]["id"])
    assert audit_spy == [{"action": "purchase_receive", "actor_id": users[W]["id"],
                          "target": f"purchase:{purchase_id}",
                          "details": {"from": "ordered", "to": "received", "lines": 2,
                                      "total_quantity": 10}}]


def test_receive_twice_is_409_and_stock_unchanged(client, Session_, users, audit_spy):
    purchase_id = make_purchase(Session_, users)
    items = line_items(Session_, purchase_id)
    assert receive(client, users, purchase_id).status_code == 200
    audit_spy.clear()
    r = receive(client, users, purchase_id)
    assert r.status_code == 409
    assert r.json()["error"]["code"] == "PURCHASE_NOT_RECEIVABLE"
    assert [stock_of(Session_, i) for i in items] == [5, 6]
    assert len(movements_for(Session_, reference_id=purchase_id, reason="purchase_receipt")) == 2
    assert audit_spy == []


@pytest.mark.parametrize("status", ["draft", "cancelled"])
def test_receive_not_ordered_is_409(client, Session_, users, audit_spy, status):
    purchase_id = make_purchase(Session_, users, status=status)
    items = line_items(Session_, purchase_id)
    r = receive(client, users, purchase_id)
    assert r.status_code == 409
    assert r.json()["error"]["code"] == "PURCHASE_NOT_RECEIVABLE"
    assert purchase_row(Session_, purchase_id).status == status
    assert [stock_of(Session_, i) for i in items] == [1, 0]
    assert movements_for(Session_, reference_id=purchase_id, reason="purchase_receipt") == []
    assert audit_spy == []


def test_receive_missing_purchase_is_404(client, users, audit_spy):
    r = receive(client, users, 999999)
    assert r.status_code == 404
    assert r.json()["error"]["code"] == "PURCHASE_NOT_FOUND"
    assert audit_spy == []


def test_receive_invalid_path_is_422(client, users, audit_spy):
    r = client.post("/api/purchases/abc/receive", headers=users[W]["headers"])
    assert r.status_code == 422
    assert audit_spy == []


def test_receive_ignores_any_body(client, Session_, users, audit_spy):
    """The endpoint takes no body, so a client cannot choose quantities or stock."""
    purchase_id = make_purchase(Session_, users)
    items = line_items(Session_, purchase_id)
    r = client.post(f"/api/purchases/{purchase_id}/receive", headers=users[W]["headers"],
                    json={"items": [{"item_id": items[0], "quantity": 999}], "quantity_on_hand": 5})
    assert r.status_code == 200
    assert [stock_of(Session_, i) for i in items] == [5, 6]


def test_receive_locks_the_purchase_row(client, Session_, users, audit_spy, monkeypatch):
    calls = []
    real = purchases_svc.get_purchase_or_404

    def spy(db, purchase_id, *, lock=False):
        calls.append(lock)
        return real(db, purchase_id, lock=lock)

    monkeypatch.setattr(purchases_svc, "get_purchase_or_404", spy)
    purchase_id = make_purchase(Session_, users)
    assert receive(client, users, purchase_id).status_code == 200
    assert calls and calls[0] is True


def test_receive_uses_apply_movement_for_every_line(client, Session_, users, audit_spy, monkeypatch):
    calls = []
    real = stock.apply_movement

    def spy(db, item_id, movement_type, quantity, **kw):
        calls.append((item_id, movement_type, quantity, kw))
        return real(db, item_id, movement_type, quantity, **kw)

    monkeypatch.setattr(stock, "apply_movement", spy)
    purchase_id = make_purchase(Session_, users)
    i1, i2 = line_items(Session_, purchase_id)
    assert receive(client, users, purchase_id).status_code == 200
    kw = {"reason": "purchase_receipt", "user_id": users[W]["id"], "reference_id": purchase_id}
    assert calls == [(i1, "IN", 4, kw), (i2, "IN", 6, kw)]


def test_receive_is_atomic_when_the_second_line_fails(client, Session_, users, audit_spy, monkeypatch):
    """The first line really is applied, then the second fails: the whole request
    rolls back, so stock, movements and status are exactly as before."""
    real = stock.apply_movement
    calls = []

    def fail_on_second(db, item_id, movement_type, quantity, **kw):
        calls.append(item_id)
        if len(calls) == 2:
            raise AppError(409, "STOCK_TOO_LOW", "Injected failure on line 2")
        return real(db, item_id, movement_type, quantity, **kw)

    monkeypatch.setattr(stock, "apply_movement", fail_on_second)
    purchase_id = make_purchase(Session_, users)
    i1, i2 = line_items(Session_, purchase_id)
    r = receive(client, users, purchase_id)
    assert r.status_code == 409
    assert calls == [i1, i2]
    assert (stock_of(Session_, i1), stock_of(Session_, i2)) == (1, 0)
    row = purchase_row(Session_, purchase_id)
    assert (row.status, row.received_at, row.received_by) == ("ordered", None, None)
    assert movements_for(Session_, reference_id=purchase_id, reason="purchase_receipt") == []
    assert audit_spy == []

    # After the failure is gone, the same purchase can still be received once.
    monkeypatch.setattr(stock, "apply_movement", real)
    assert receive(client, users, purchase_id).status_code == 200
    assert (stock_of(Session_, i1), stock_of(Session_, i2)) == (5, 6)


def test_receive_works_for_an_item_switched_off_after_ordering(client, Session_, users, audit_spy):
    """Goods that were ordered still arrive; an inactive catalogue item is no
    reason to refuse the delivery (documented in api_contracts.md)."""
    item_id = make_item(Session_, qty=0, status="inactive")
    purchase_id = make_purchase(Session_, users, lines=[(item_id, 3)])
    assert receive(client, users, purchase_id).status_code == 200
    assert stock_of(Session_, item_id) == 3


def test_received_purchase_cannot_be_cancelled_or_edited(client, Session_, users):
    purchase_id = make_purchase(Session_, users)
    assert receive(client, users, purchase_id).status_code == 200
    r = client.post(f"/api/purchases/{purchase_id}/cancel", headers=users[W]["headers"],
                    json={"reason": "too late"})
    assert r.status_code == 409
    r = client.patch(f"/api/purchases/{purchase_id}", headers=users[W]["headers"],
                     json={"ordered_on": "2026-12-01"})
    assert r.status_code == 409
