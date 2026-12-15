"""Distributions API (ticket S-02).

Done when (Implementation Plan): over-distribution returns 409 and leaves stock
unchanged. Also covered: completing writes one OUT stock movement per line in
ONE transaction (a failure on any line rolls all of them back), only the
creating field officer can see or change a distribution (others get 404, D8),
the beneficiary must be the caller's own and active, every state change is
audited with ids only (no PII, no free-text reason). All data is synthetic.
"""
import itertools

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.errors import AppError
from app.core.security import create_access_token
from app.db.base import Base
from app.db.session import get_db
from app.main import app
from app.models import (
    AuditLog, Beneficiary, Distribution, DistributionItem, InventoryItem, StockMovement, User,
)
from app.services import audit, stock
from app.tests.matrix_report import ROLE_ORDER

PREFIX = "dis"
A, W, F, U = "admin", "warehouse", "field", "auditor"
F2 = "field2"
DISTRIBUTE = {F}
CALLERS = [*ROLE_ORDER, "anonymous"]
_n = itertools.count(1)


# ---------- fixtures (copied from test_beneficiaries.py) ----------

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
    specs = [(r, r) for r in ROLE_ORDER] + [(F2, F)]
    with Session_() as db:
        for key, role in specs:
            user = User(username=f"{PREFIX}-{key}", password_hash="not-used", role=role, is_active=True)
            db.add(user)
            db.commit()
            token, _ = create_access_token(user.id, user.role)
            out[key] = {"id": user.id, "headers": {"Authorization": f"Bearer {token}"}}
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


def make_beneficiary(Session_, users, officer=F, status="active") -> int:
    """Encrypted columns hold placeholder tokens: these tests never read PII."""
    with Session_() as db:
        row = Beneficiary(household_size=3, region="Test Region", status=status,
                          assigned_officer_id=users[officer]["id"] if officer else None,
                          registered_by=users[A]["id"], full_name_enc="v1:placeholder")
        db.add(row)
        db.commit()
        return row.id


def make_item(Session_, qty=10, status="active") -> int:
    n = next(_n)
    with Session_() as db:
        item = InventoryItem(sku=f"DIS-{n}", name=f"Synthetic item {n}", unit="pcs",
                             quantity_on_hand=qty, status=status)
        db.add(item)
        db.commit()
        return item.id


def on_hand(Session_, item_id) -> int:
    with Session_() as db:
        return db.get(InventoryItem, item_id).quantity_on_hand


def movements_for(Session_, distribution_id) -> list[StockMovement]:
    with Session_() as db:
        return list(db.scalars(select(StockMovement).where(
            StockMovement.reason == "distribution", StockMovement.reference_id == distribution_id
        ).order_by(StockMovement.item_id)))


def make_draft(Session_, users, lines, officer=F, beneficiary_id=None) -> int:
    """Insert a draft directly (no API, no stock check)."""
    ben = beneficiary_id or make_beneficiary(Session_, users, officer=officer)
    with Session_() as db:
        row = Distribution(beneficiary_id=ben, officer_id=users[officer]["id"], status="draft")
        db.add(row)
        db.flush()
        for item_id, qty in lines:
            db.add(DistributionItem(distribution_id=row.id, item_id=item_id, quantity=qty))
        db.commit()
        return row.id


def body_for(ben_id, *lines):
    return {"beneficiary_id": ben_id, "items": [{"item_id": i, "quantity": q} for i, q in lines]}


def err(r):
    return r.json()["error"]["code"]


# ---------- permissions: every endpoint x every role + no token ----------

# name -> (method, path(id), body(item_id, ben_id) or None, success status, audited)
ENDPOINTS = {
    "create": ("POST", lambda d: "/api/distributions",
               lambda i, b: body_for(b, (i, 1)), 201, True),
    "list": ("GET", lambda d: "/api/distributions", None, 200, False),
    "get": ("GET", lambda d: f"/api/distributions/{d}", None, 200, False),
    "update": ("PATCH", lambda d: f"/api/distributions/{d}",
               lambda i, b: {"items": [{"item_id": i, "quantity": 2}]}, 200, True),
    "cancel": ("POST", lambda d: f"/api/distributions/{d}/cancel",
               lambda i, b: {"reason": "Duplicate visit"}, 200, True),
    "complete": ("POST", lambda d: f"/api/distributions/{d}/complete", None, 200, True),
}


@pytest.mark.parametrize("caller", CALLERS)
@pytest.mark.parametrize("name", list(ENDPOINTS))
def test_endpoint_permissions(client, Session_, users, audit_spy, name, caller):
    method, path, body, ok_status, audited = ENDPOINTS[name]
    item = make_item(Session_)
    ben = make_beneficiary(Session_, users, officer=F)
    dis = make_draft(Session_, users, [(item, 1)], beneficiary_id=ben)  # owned by the field caller
    kwargs = {"headers": users[caller]["headers"]}
    if body:
        kwargs["json"] = body(item, ben)
    r = client.request(method, path(dis), **kwargs)
    readers = ("admin", "auditor") if name in ("list", "get") else ()  # P1-06: read-only roles
    expected = 401 if caller == "anonymous" else ok_status if caller in DISTRIBUTE or caller in readers else 403
    assert r.status_code == expected, r.text
    assert len(audit_spy) == (1 if expected == ok_status and audited else 0)
    if expected in (401, 403):  # nothing moved
        assert on_hand(Session_, item) == 10


def test_no_delete_route_and_a_draft_cannot_be_signed(client, Session_, users):
    """Distributions are never deleted; signing (S-03) needs a completed distribution.
    The signing flow itself is covered in test_sec07_api.py."""
    dis = make_draft(Session_, users, [(make_item(Session_), 1)])
    h = users[F]["headers"]
    assert client.delete(f"/api/distributions/{dis}", headers=h).status_code == 405
    # a body without the password is refused by validation, before anything else happens
    assert client.post(f"/api/distributions/{dis}/sign", headers=h, json={}).status_code == 422
    # with a password, a draft is refused (409) and nothing is signed
    r = client.post(f"/api/distributions/{dis}/sign", headers=h, json={"password": "irrelevant-password"})
    assert r.status_code == 409


# ---------- create ----------

def test_create_draft_does_not_move_stock(client, Session_, users, audit_spy):
    i1, i2 = make_item(Session_, qty=10), make_item(Session_, qty=5)
    ben = make_beneficiary(Session_, users)
    # Lines are sent out of order; the response and the audit entry sort them.
    r = client.post("/api/distributions", headers=users[F]["headers"], json=body_for(ben, (i2, 5), (i1, 3)))
    assert r.status_code == 201, r.text
    body = r.json()
    assert set(body) == {"id", "beneficiary_id", "officer_id", "status", "items", "created_at",
                         "completed_at", "signed_at", "cancelled_at", "cancel_reason"}
    assert body["status"] == "draft"
    assert body["officer_id"] == users[F]["id"]
    assert body["items"] == [{"item_id": i1, "quantity": 3}, {"item_id": i2, "quantity": 5}]
    assert on_hand(Session_, i1) == 10 and on_hand(Session_, i2) == 5
    assert movements_for(Session_, body["id"]) == []
    assert audit_spy == [{"action": "distribution_create", "actor_id": users[F]["id"],
                          "target": f"distribution:{body['id']}",
                          "details": {"beneficiary_id": ben,
                                      "items": [{"item_id": i1, "quantity": 3},
                                                {"item_id": i2, "quantity": 5}]}}]


def test_create_more_than_on_hand_is_409_early(client, Session_, users, audit_spy):
    item = make_item(Session_, qty=4)
    ben = make_beneficiary(Session_, users)
    r = client.post("/api/distributions", headers=users[F]["headers"], json=body_for(ben, (item, 5)))
    assert r.status_code == 409 and err(r) == "STOCK_TOO_LOW"
    assert on_hand(Session_, item) == 4
    assert audit_spy == []
    with Session_() as db:
        assert db.scalar(select(func.count()).select_from(Distribution)
                         .where(Distribution.beneficiary_id == ben)) == 0


@pytest.mark.parametrize("owner", [F2, None])
def test_create_for_someone_elses_or_unassigned_beneficiary_is_404(client, Session_, users, owner):
    ben = make_beneficiary(Session_, users, officer=owner)
    r = client.post("/api/distributions", headers=users[F]["headers"],
                    json=body_for(ben, (make_item(Session_), 1)))
    assert r.status_code == 404 and err(r) == "BENEFICIARY_NOT_FOUND"


def test_create_for_missing_beneficiary_is_404(client, Session_, users):
    r = client.post("/api/distributions", headers=users[F]["headers"],
                    json=body_for(999_999, (make_item(Session_), 1)))
    assert r.status_code == 404 and err(r) == "BENEFICIARY_NOT_FOUND"


def test_create_for_inactive_beneficiary_is_409(client, Session_, users):
    ben = make_beneficiary(Session_, users, status="inactive")
    r = client.post("/api/distributions", headers=users[F]["headers"],
                    json=body_for(ben, (make_item(Session_), 1)))
    assert r.status_code == 409 and err(r) == "INVALID_STATE"


def test_create_with_missing_or_inactive_item(client, Session_, users):
    ben = make_beneficiary(Session_, users)
    h = users[F]["headers"]
    r = client.post("/api/distributions", headers=h, json=body_for(ben, (999_999, 1)))
    assert r.status_code == 404 and err(r) == "ITEM_NOT_FOUND"
    r = client.post("/api/distributions", headers=h,
                    json=body_for(ben, (make_item(Session_, status="inactive"), 1)))
    assert r.status_code == 409 and err(r) == "INVALID_STATE"


@pytest.mark.parametrize("bad", [
    {"items": []},
    {"items": [{"item_id": 1, "quantity": 0}]},
    {"items": [{"item_id": 1, "quantity": -1}]},
    {"items": [{"item_id": 1, "quantity": 1.5}]},
    {"items": [{"item_id": 1, "quantity": "2"}]},
    {"items": [{"item_id": 1, "quantity": 1}, {"item_id": 1, "quantity": 2}]},
    {"items": [{"item_id": 1, "quantity": 1}], "officer_id": 1},
    {"items": [{"item_id": 1, "quantity": 1}], "status": "completed"},
    {"items": [{"item_id": 1, "quantity": 1, "unit_price": "1.00"}]},
])
def test_create_validation(client, users, bad):
    r = client.post("/api/distributions", headers=users[F]["headers"], json={"beneficiary_id": 1, **bad})
    assert r.status_code == 422, r.text


# ---------- complete: the S-02 "done when" ----------

def test_complete_writes_out_movements_and_decrements_stock(client, Session_, users, audit_spy):
    i1, i2 = make_item(Session_, qty=10), make_item(Session_, qty=6)
    dis = make_draft(Session_, users, [(i2, 6), (i1, 4)])
    r = client.post(f"/api/distributions/{dis}/complete", headers=users[F]["headers"])
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["status"] == "completed" and body["completed_at"] is not None
    assert body["signed_at"] is None
    assert on_hand(Session_, i1) == 6 and on_hand(Session_, i2) == 0
    moves = movements_for(Session_, dis)
    assert [(m.item_id, m.movement_type, m.quantity, m.user_id) for m in moves] == [
        (i1, "OUT", 4, users[F]["id"]), (i2, "OUT", 6, users[F]["id"])]
    assert audit_spy == [{"action": "distribution_complete", "actor_id": users[F]["id"],
                          "target": f"distribution:{dis}",
                          "details": {"from": "draft", "to": "completed",
                                      "beneficiary_id": body["beneficiary_id"],
                                      "items": [{"item_id": i1, "quantity": 4},
                                                {"item_id": i2, "quantity": 6}],
                                      "total_quantity": 10}}]


def test_over_distribution_is_409_and_leaves_stock_unchanged(client, Session_, users, audit_spy):
    """The plan's "done when". The draft was fine when made; stock dropped since.
    The first line would succeed, the second is short: NOTHING may move."""
    i1, i2 = make_item(Session_, qty=10), make_item(Session_, qty=3)
    dis = make_draft(Session_, users, [(i1, 5), (i2, 4)])
    r = client.post(f"/api/distributions/{dis}/complete", headers=users[F]["headers"])
    assert r.status_code == 409 and err(r) == "STOCK_TOO_LOW"
    assert on_hand(Session_, i1) == 10 and on_hand(Session_, i2) == 3
    assert movements_for(Session_, dis) == []
    with Session_() as db:
        row = db.get(Distribution, dis)
        assert row.status == "draft" and row.completed_at is None
    assert audit_spy == [{"action": "distribution_complete", "actor_id": users[F]["id"],
                          "target": f"distribution:{dis}", "outcome": "failure",
                          "details": {"code": "STOCK_TOO_LOW"}}]


def test_failure_on_any_line_rolls_back_every_line(client, Session_, users, monkeypatch):
    """Inject a crash on the 2nd apply_movement: the 1st must be undone too."""
    i1, i2 = make_item(Session_, qty=10), make_item(Session_, qty=10)
    dis = make_draft(Session_, users, [(i1, 1), (i2, 1)])
    real, calls = stock.apply_movement, []

    def flaky(*args, **kwargs):
        calls.append(args[1])
        if len(calls) == 2:
            raise AppError(409, "STOCK_TOO_LOW", "injected")
        return real(*args, **kwargs)

    monkeypatch.setattr(stock, "apply_movement", flaky)
    r = client.post(f"/api/distributions/{dis}/complete", headers=users[F]["headers"])
    assert r.status_code == 409
    assert calls == [i1, i2]
    assert on_hand(Session_, i1) == 10 and on_hand(Session_, i2) == 10
    assert movements_for(Session_, dis) == []


def test_second_complete_is_409_and_does_not_move_stock_twice(client, Session_, users):
    item = make_item(Session_, qty=10)
    dis = make_draft(Session_, users, [(item, 4)])
    h = users[F]["headers"]
    assert client.post(f"/api/distributions/{dis}/complete", headers=h).status_code == 200
    r = client.post(f"/api/distributions/{dis}/complete", headers=h)
    assert r.status_code == 409 and err(r) == "INVALID_STATE"
    assert on_hand(Session_, item) == 6
    assert len(movements_for(Session_, dis)) == 1


def test_two_drafts_cannot_both_take_the_last_units(client, Session_, users):
    """Drafts do not reserve stock; the second completion must fail cleanly."""
    item = make_item(Session_, qty=5)
    d1, d2 = make_draft(Session_, users, [(item, 5)]), make_draft(Session_, users, [(item, 5)])
    h = users[F]["headers"]
    assert client.post(f"/api/distributions/{d1}/complete", headers=h).status_code == 200
    r = client.post(f"/api/distributions/{d2}/complete", headers=h)
    assert r.status_code == 409 and err(r) == "STOCK_TOO_LOW"
    assert on_hand(Session_, item) == 0
    assert movements_for(Session_, d2) == []


def test_complete_after_beneficiary_reassigned_is_404(client, Session_, users):
    item = make_item(Session_)
    ben = make_beneficiary(Session_, users)
    dis = make_draft(Session_, users, [(item, 1)], beneficiary_id=ben)
    with Session_() as db:
        db.get(Beneficiary, ben).assigned_officer_id = users[F2]["id"]
        db.commit()
    r = client.post(f"/api/distributions/{dis}/complete", headers=users[F]["headers"])
    assert r.status_code == 404 and err(r) == "BENEFICIARY_NOT_FOUND"
    assert on_hand(Session_, item) == 10


def test_complete_after_beneficiary_deactivated_or_item_switched_off_is_409(client, Session_, users):
    h = users[F]["headers"]
    item = make_item(Session_)
    ben = make_beneficiary(Session_, users)
    d1 = make_draft(Session_, users, [(item, 1)], beneficiary_id=ben)
    with Session_() as db:
        db.get(Beneficiary, ben).status = "inactive"
        db.commit()
    r = client.post(f"/api/distributions/{d1}/complete", headers=h)
    assert r.status_code == 409 and err(r) == "INVALID_STATE"

    off = make_item(Session_)
    d2 = make_draft(Session_, users, [(off, 1)])
    with Session_() as db:
        db.get(InventoryItem, off).status = "inactive"
        db.commit()
    r = client.post(f"/api/distributions/{d2}/complete", headers=h)
    assert r.status_code == 409 and err(r) == "INVALID_STATE"
    assert on_hand(Session_, item) == 10 and on_hand(Session_, off) == 10


def test_completed_distribution_shows_in_inventory_movements(client, Session_, users):
    item = make_item(Session_, qty=8)
    dis = make_draft(Session_, users, [(item, 3)])
    assert client.post(f"/api/distributions/{dis}/complete", headers=users[F]["headers"]).status_code == 200
    r = client.get(f"/api/inventory/movements?item_id={item}&reason=distribution", headers=users[W]["headers"])
    assert r.status_code == 200, r.text
    [m] = r.json()["items"]
    assert m["movement_type"] == "OUT" and m["quantity"] == 3 and m["reference_id"] == dis


# ---------- ownership (D8: 404, never 403) ----------

@pytest.mark.parametrize("method,suffix,body", [
    ("GET", "", None),
    ("PATCH", "", {"items": [{"item_id": 1, "quantity": 1}]}),
    ("POST", "/cancel", {"reason": "x"}),
    ("POST", "/complete", None),
])
def test_other_officers_distribution_is_404(client, Session_, users, audit_spy, method, suffix, body):
    item = make_item(Session_)
    dis = make_draft(Session_, users, [(item, 2)], officer=F2)
    kwargs = {"headers": users[F]["headers"]}
    if body:
        kwargs["json"] = body
    r = client.request(method, f"/api/distributions/{dis}{suffix}", **kwargs)
    assert r.status_code == 404 and err(r) == "DISTRIBUTION_NOT_FOUND"
    assert audit_spy == []
    assert on_hand(Session_, item) == 10
    # ... and exactly like a missing id.
    r2 = client.request(method, f"/api/distributions/999999{suffix}", **kwargs)
    assert r2.status_code == 404 and r2.json() == r.json()


def test_list_shows_only_own_and_filters(client, Session_, users):
    item = make_item(Session_)
    ben = make_beneficiary(Session_, users)
    mine = make_draft(Session_, users, [(item, 1)], beneficiary_id=ben)
    theirs = make_draft(Session_, users, [(item, 1)], officer=F2)
    r = client.get("/api/distributions?page_size=100", headers=users[F]["headers"])
    assert r.status_code == 200
    ids = {d["id"] for d in r.json()["items"]}
    assert mine in ids and theirs not in ids
    assert all(d["officer_id"] == users[F]["id"] for d in r.json()["items"])
    r = client.get(f"/api/distributions?beneficiary_id={ben}&status=draft", headers=users[F]["headers"])
    assert [d["id"] for d in r.json()["items"]] == [mine]
    assert client.get("/api/distributions?status=lost", headers=users[F]["headers"]).status_code == 422


# ---------- update and cancel ----------

def test_update_replaces_lines_of_a_draft(client, Session_, users, audit_spy):
    i1, i2 = make_item(Session_), make_item(Session_)
    dis = make_draft(Session_, users, [(i1, 2)])
    r = client.patch(f"/api/distributions/{dis}", headers=users[F]["headers"],
                     json={"items": [{"item_id": i2, "quantity": 7}]})
    assert r.status_code == 200, r.text
    assert r.json()["items"] == [{"item_id": i2, "quantity": 7}]
    assert audit_spy[0]["action"] == "distribution_update"
    assert audit_spy[0]["details"] == {"items": [{"item_id": i2, "quantity": 7}]}
    r = client.patch(f"/api/distributions/{dis}", headers=users[F]["headers"],
                     json={"items": [{"item_id": i2, "quantity": 11}]})
    assert r.status_code == 409 and err(r) == "STOCK_TOO_LOW"
    assert client.get(f"/api/distributions/{dis}", headers=users[F]["headers"]).json()["items"] == [
        {"item_id": i2, "quantity": 7}]


def test_cancel_keeps_the_row_and_reason_but_not_in_audit(client, Session_, users, audit_spy):
    item = make_item(Session_)
    dis = make_draft(Session_, users, [(item, 2)])
    r = client.post(f"/api/distributions/{dis}/cancel", headers=users[F]["headers"],
                    json={"reason": "  Family moved away  "})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["status"] == "cancelled" and body["cancelled_at"] is not None
    assert body["cancel_reason"] == "Family moved away"
    assert audit_spy == [{"action": "distribution_cancel", "actor_id": users[F]["id"],
                          "target": f"distribution:{dis}", "details": {"from": "draft", "to": "cancelled"}}]
    assert on_hand(Session_, item) == 10


@pytest.mark.parametrize("action,kwargs", [
    ("cancel", {"json": {"reason": "late"}}),
    ("complete", {}),
    ("patch", {"json": {"items": [{"item_id": 1, "quantity": 1}]}}),
])
def test_only_drafts_change(client, Session_, users, action, kwargs):
    item = make_item(Session_)
    dis = make_draft(Session_, users, [(item, 1)])
    h = users[F]["headers"]
    assert client.post(f"/api/distributions/{dis}/complete", headers=h).status_code == 200
    if action == "patch":
        r = client.patch(f"/api/distributions/{dis}", headers=h, **kwargs)
    else:
        r = client.post(f"/api/distributions/{dis}/{action}", headers=h, **kwargs)
    assert r.status_code == 409 and err(r) == "INVALID_STATE"
    assert on_hand(Session_, item) == 9


@pytest.mark.parametrize("reason", ["", "   ", "x" * 256])
def test_cancel_reason_validation(client, Session_, users, reason):
    dis = make_draft(Session_, users, [(make_item(Session_), 1)])
    r = client.post(f"/api/distributions/{dis}/cancel", headers=users[F]["headers"], json={"reason": reason})
    assert r.status_code == 422


# ---------- the real audit chain ----------

def test_complete_writes_a_chained_audit_row(client, Session_, users):
    """No spy: the real audit.record appends a hash-chained row (W-02)."""
    item = make_item(Session_)
    dis = make_draft(Session_, users, [(item, 2)])
    assert client.post(f"/api/distributions/{dis}/complete", headers=users[F]["headers"]).status_code == 200
    with Session_() as db:
        row = db.scalar(select(AuditLog).where(AuditLog.target == f"distribution:{dis}"))
        assert row.action == "distribution_complete" and row.outcome == "success"
        assert row.details["items"] == [{"item_id": item, "quantity": 2}]
        assert audit.verify_chain(db)["valid"] is True
