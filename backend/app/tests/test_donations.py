"""Donors and donations API (edit_donations / view_donations).

Fixtures follow tests/test_permissions.py: a StaticPool SQLite engine, one
active user per role, tokens minted with create_access_token, get_db override.
For every endpoint: the allowed roles succeed, every other role gets 403, no
token gets 401. Then validation (422), missing rows (404), invalid state (409)
and the audit calls (spy on audit.record).
"""
from datetime import date
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.security import create_access_token
from app.db.base import Base
from app.db.session import get_db
from app.main import app
from app.models import Donation, Donor, User
from app.services import audit
from app.tests.matrix_report import ROLE_ORDER

A, W, F, U = "admin", "warehouse", "field", "auditor"
EDIT = {A}            # edit_donations
VIEW = {A, W, U}      # view_donations
CALLERS = [*ROLE_ORDER, "anonymous"]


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
            user = User(username=f"don-{role}", password_hash="not-used", role=role, is_active=True)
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


def make_donor(Session_, users, status="active", name="Synthetic Donor") -> int:
    with Session_() as db:
        donor = Donor(donor_type="individual", display_name=name, status=status,
                      created_by=users[A]["id"])
        db.add(donor)
        db.commit()
        return donor.id


def make_donation(Session_, users, donor_id=None, status="recorded", amount="100.00") -> int:
    donor_id = donor_id or make_donor(Session_, users)
    with Session_() as db:
        d = Donation(donor_id=donor_id, donation_type="cash", amount=Decimal(amount),
                     received_on=date(2026, 11, 1), status=status,
                     void_reason="test" if status == "void" else None,
                     created_by=users[A]["id"])
        db.add(d)
        db.commit()
        return d.id


# ---------- permissions: every endpoint x every role + no token ----------

def _cash(donor_id):
    return {"donor_id": donor_id, "donation_type": "cash", "amount": "1250.00",
            "received_on": "2026-11-20"}


# name -> (method, path(donor_id, donation_id), body(donor_id) or None, allowed roles, success status)
ENDPOINTS = {
    "create_donor": ("POST", lambda d, n: "/api/donors",
                     lambda d: {"donor_type": "organization", "display_name": "Org Alpha"}, EDIT, 201),
    "list_donors": ("GET", lambda d, n: "/api/donors", None, VIEW, 200),
    "get_donor": ("GET", lambda d, n: f"/api/donors/{d}", None, VIEW, 200),
    "update_donor": ("PATCH", lambda d, n: f"/api/donors/{d}",
                     lambda d: {"display_name": "Renamed Donor"}, EDIT, 200),
    "create_donation": ("POST", lambda d, n: "/api/donations", _cash, EDIT, 201),
    "list_donations": ("GET", lambda d, n: "/api/donations", None, VIEW, 200),
    "get_donation": ("GET", lambda d, n: f"/api/donations/{n}", None, VIEW, 200),
    "update_donation": ("PATCH", lambda d, n: f"/api/donations/{n}",
                        lambda d: {"description": "Bank transfer ref SYN-001"}, EDIT, 200),
    "cancel_donation": ("POST", lambda d, n: f"/api/donations/{n}/cancel",
                        lambda d: {"reason": "Entered twice"}, EDIT, 200),
}


@pytest.mark.parametrize("caller", CALLERS)
@pytest.mark.parametrize("name", list(ENDPOINTS))
def test_endpoint_permissions(client, Session_, users, audit_spy, name, caller):
    method, path, body, allowed, ok_status = ENDPOINTS[name]
    donor_id = make_donor(Session_, users)
    donation_id = make_donation(Session_, users, donor_id=donor_id)
    kwargs = {"headers": users[caller]["headers"]}
    if body:
        kwargs["json"] = body(donor_id)
    r = client.request(method, path(donor_id, donation_id), **kwargs)
    if caller == "anonymous":
        expected = 401
    elif caller in allowed:
        expected = ok_status
    else:
        expected = 403
    assert r.status_code == expected, r.text
    if expected != ok_status or method == "GET":
        assert audit_spy == []  # denials and reads write no audit entry


# ---------- donors ----------

def test_create_donor_returns_donor_and_audits(client, users, audit_spy):
    r = client.post("/api/donors", headers=users[A]["headers"], json={
        "donor_type": "individual", "display_name": "  Test Person ",
        "email": "Test.Person@Example.org", "phone": "+92 300 0000000"})
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["display_name"] == "Test Person"
    assert body["email"] == "test.person@example.org"
    assert body["status"] == "active"
    assert set(body) == {"id", "donor_type", "display_name", "email", "phone", "status",
                         "created_at", "updated_at"}
    assert audit_spy == [{"action": "donor_create", "actor_id": users[A]["id"],
                          "target": f"donor:{body['id']}", "details": {"donor_type": "individual"}}]


@pytest.mark.parametrize("bad", [
    {},
    {"donor_type": "company", "display_name": "X"},
    {"donor_type": "individual", "display_name": "   "},
    {"donor_type": "individual", "display_name": "x" * 121},
    {"donor_type": "individual", "display_name": "X", "email": "not-an-email"},
    {"donor_type": "individual", "display_name": "X", "phone": "call me"},
    {"donor_type": "individual", "display_name": "X", "status": "inactive"},  # extra field
])
def test_create_donor_invalid_body_is_422(client, users, audit_spy, bad):
    r = client.post("/api/donors", headers=users[A]["headers"], json=bad)
    assert r.status_code == 422
    assert r.json()["error"]["code"] == "VALIDATION_ERROR"
    assert audit_spy == []


def test_get_missing_donor_is_404(client, users):
    r = client.get("/api/donors/999999", headers=users[A]["headers"])
    assert r.status_code == 404
    assert r.json()["error"]["code"] == "DONOR_NOT_FOUND"


def test_update_donor_changes_fields_and_audits(client, Session_, users, audit_spy):
    donor_id = make_donor(Session_, users)
    r = client.patch(f"/api/donors/{donor_id}", headers=users[A]["headers"],
                     json={"phone": "0300-1234567", "email": None})
    assert r.status_code == 200, r.text
    assert r.json()["phone"] == "0300-1234567"
    assert r.json()["email"] is None
    assert audit_spy == [{"action": "donor_update", "actor_id": users[A]["id"],
                          "target": f"donor:{donor_id}", "details": {"fields": ["email", "phone"]}}]


@pytest.mark.parametrize("bad", [{}, {"display_name": None}, {"status": "inactive"},
                                 {"donor_type": "organization"}])
def test_update_donor_invalid_body_is_422(client, Session_, users, audit_spy, bad):
    donor_id = make_donor(Session_, users)
    r = client.patch(f"/api/donors/{donor_id}", headers=users[A]["headers"], json=bad)
    assert r.status_code == 422
    assert audit_spy == []


def test_update_missing_donor_is_404(client, users, audit_spy):
    r = client.patch("/api/donors/999999", headers=users[A]["headers"], json={"phone": "12345"})
    assert r.status_code == 404
    assert r.json()["error"]["code"] == "DONOR_NOT_FOUND"
    assert audit_spy == []


def test_update_inactive_donor_is_409(client, Session_, users, audit_spy):
    donor_id = make_donor(Session_, users, status="inactive")
    r = client.patch(f"/api/donors/{donor_id}", headers=users[A]["headers"], json={"phone": "12345"})
    assert r.status_code == 409
    assert r.json()["error"]["code"] == "INVALID_STATE"
    assert audit_spy == []


def test_list_donors_is_paginated_ordered_and_filtered(client, Session_, users):
    ids = [make_donor(Session_, users, name=f"ListZeta {i}") for i in range(3)]
    gone = make_donor(Session_, users, status="inactive", name="ListZeta gone")
    r = client.get("/api/donors", headers=users[W]["headers"],
                   params={"q": "listzeta", "status": "active", "page_size": 2})
    assert r.status_code == 200
    body = r.json()
    assert body["total"] == 3 and body["page_size"] == 2
    assert [d["id"] for d in body["items"]] == ids[:2]
    page2 = client.get("/api/donors", headers=users[W]["headers"],
                       params={"q": "listzeta", "status": "active", "page_size": 2, "page": 2}).json()
    assert [d["id"] for d in page2["items"]] == ids[2:]
    inactive = client.get("/api/donors", headers=users[U]["headers"],
                          params={"q": "ListZeta", "status": "inactive"}).json()
    assert [d["id"] for d in inactive["items"]] == [gone]


def test_list_donors_q_treats_wildcards_literally(client, Session_, users):
    make_donor(Session_, users, name="Percent Donor")
    r = client.get("/api/donors", headers=users[A]["headers"], params={"q": "%"})
    assert r.json()["total"] == 0


def test_list_donors_bad_status_filter_is_422(client, users):
    r = client.get("/api/donors", headers=users[A]["headers"], params={"status": "deleted"})
    assert r.status_code == 422


# ---------- donations: create ----------

def test_create_cash_donation_and_audit_has_amount(client, Session_, users, audit_spy):
    donor_id = make_donor(Session_, users)
    r = client.post("/api/donations", headers=users[A]["headers"], json={
        "donor_id": donor_id, "donation_type": "cash", "amount": "1250.5",
        "received_on": "2026-11-20"})
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["amount"] == "1250.50"  # decimal string, two places (D12)
    assert body["currency"] == "PKR"
    assert body["status"] == "recorded"
    assert body["created_by"] == users[A]["id"]
    assert audit_spy == [{"action": "donation_create", "actor_id": users[A]["id"],
                          "target": f"donation:{body['id']}",
                          "details": {"donor_id": donor_id, "donation_type": "cash",
                                      "amount": "1250.50"}}]
    with Session_() as db:
        assert db.get(Donation, body["id"]).amount == Decimal("1250.50")


def test_create_in_kind_donation(client, Session_, users, audit_spy):
    donor_id = make_donor(Session_, users)
    r = client.post("/api/donations", headers=users[A]["headers"], json={
        "donor_id": donor_id, "donation_type": "in_kind",
        "description": "20 synthetic blankets", "received_on": "2026-11-21"})
    assert r.status_code == 201, r.text
    assert r.json()["amount"] is None
    assert audit_spy[0]["details"]["amount"] is None


@pytest.mark.parametrize("change", [
    {"amount": 1250.0},          # JSON number: floats are refused (D12)
    {"amount": 1250},            # JSON integer too: money is a string
    {"amount": "0"},
    {"amount": "0.00"},
    {"amount": "-5.00"},
    {"amount": "10.005"},        # three decimals
    {"amount": "1e3"},
    {"amount": "NaN"},
    {"amount": "12345678901.00"},  # does not fit NUMERIC(12,2)
    {"amount": None},            # cash needs an amount
    {"donation_type": "in_kind"},  # in_kind with an amount and no description
    {"donation_type": "crypto"},
    {"received_on": "not-a-date"},
    {"donor_id": 0},
    {"status": "void"},          # extra field
])
def test_create_donation_invalid_body_is_422(client, Session_, users, audit_spy, change):
    body = {**_cash(make_donor(Session_, users)), **change}
    r = client.post("/api/donations", headers=users[A]["headers"], json=body)
    assert r.status_code == 422, r.text
    assert r.json()["error"]["code"] == "VALIDATION_ERROR"
    assert audit_spy == []


def test_create_donation_missing_donor_is_404(client, users, audit_spy):
    r = client.post("/api/donations", headers=users[A]["headers"], json=_cash(999999))
    assert r.status_code == 404
    assert r.json()["error"]["code"] == "DONOR_NOT_FOUND"
    assert audit_spy == []


def test_create_donation_inactive_donor_is_404(client, Session_, users, audit_spy):
    donor_id = make_donor(Session_, users, status="inactive")
    r = client.post("/api/donations", headers=users[A]["headers"], json=_cash(donor_id))
    assert r.status_code == 404
    assert r.json()["error"]["code"] == "DONOR_NOT_FOUND"
    assert audit_spy == []


# ---------- donations: read ----------

def test_get_missing_donation_is_404(client, users):
    r = client.get("/api/donations/999999", headers=users[U]["headers"])
    assert r.status_code == 404
    assert r.json()["error"]["code"] == "DONATION_NOT_FOUND"


def test_list_donations_is_paginated_ordered_and_filtered(client, Session_, users):
    donor_id = make_donor(Session_, users)
    ids = [make_donation(Session_, users, donor_id=donor_id) for _ in range(3)]
    void_id = make_donation(Session_, users, donor_id=donor_id, status="void")
    r = client.get("/api/donations", headers=users[W]["headers"],
                   params={"donor_id": donor_id, "status": "recorded", "page_size": 2})
    body = r.json()
    assert r.status_code == 200
    assert body["total"] == 3
    assert [d["id"] for d in body["items"]] == ids[:2]
    void = client.get("/api/donations", headers=users[U]["headers"],
                      params={"donor_id": donor_id, "status": "void"}).json()
    assert [d["id"] for d in void["items"]] == [void_id]
    dated = client.get("/api/donations", headers=users[A]["headers"], params={
        "donor_id": donor_id, "donation_type": "cash", "from": "2026-11-01", "to": "2026-11-01"}).json()
    assert dated["total"] == 4
    none = client.get("/api/donations", headers=users[A]["headers"],
                      params={"donor_id": donor_id, "from": "2026-11-02"}).json()
    assert none["total"] == 0


@pytest.mark.parametrize("params", [{"status": "pledged"}, {"donation_type": "bitcoin"},
                                    {"from": "yesterday"}, {"page_size": 101}])
def test_list_donations_bad_filter_is_422(client, users, params):
    r = client.get("/api/donations", headers=users[A]["headers"], params=params)
    assert r.status_code == 422


# ---------- donations: PATCH (notes only) ----------

def test_update_donation_notes_and_audit(client, Session_, users, audit_spy):
    donation_id = make_donation(Session_, users)
    r = client.patch(f"/api/donations/{donation_id}", headers=users[A]["headers"],
                     json={"description": "  Bank ref SYN-42 "})
    assert r.status_code == 200, r.text
    assert r.json()["description"] == "Bank ref SYN-42"
    assert r.json()["amount"] == "100.00"
    assert audit_spy == [{"action": "donation_update", "actor_id": users[A]["id"],
                          "target": f"donation:{donation_id}", "details": {"fields": ["description"]}}]


@pytest.mark.parametrize("bad", [{}, {"description": "  "}, {"amount": "5.00"},
                                 {"status": "void"}, {"donor_id": 1},
                                 {"description": "x" * 501}])
def test_update_donation_only_notes_else_422(client, Session_, users, audit_spy, bad):
    donation_id = make_donation(Session_, users)
    r = client.patch(f"/api/donations/{donation_id}", headers=users[A]["headers"], json=bad)
    assert r.status_code == 422
    assert audit_spy == []


def test_update_missing_donation_is_404(client, users, audit_spy):
    r = client.patch("/api/donations/999999", headers=users[A]["headers"], json={"description": "x"})
    assert r.status_code == 404
    assert r.json()["error"]["code"] == "DONATION_NOT_FOUND"


def test_update_void_donation_is_409(client, Session_, users, audit_spy):
    donation_id = make_donation(Session_, users, status="void")
    r = client.patch(f"/api/donations/{donation_id}", headers=users[A]["headers"],
                     json={"description": "late note"})
    assert r.status_code == 409
    assert r.json()["error"]["code"] == "INVALID_STATE"
    assert audit_spy == []


# ---------- donations: cancel (recorded -> void) ----------

def test_cancel_donation_voids_it_and_audits_amount(client, Session_, users, audit_spy):
    donation_id = make_donation(Session_, users, amount="75.25")
    r = client.post(f"/api/donations/{donation_id}/cancel", headers=users[A]["headers"],
                    json={"reason": "Duplicate entry"})
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "void"
    assert r.json()["void_reason"] == "Duplicate entry"
    assert audit_spy == [{"action": "donation_cancel", "actor_id": users[A]["id"],
                          "target": f"donation:{donation_id}",
                          "details": {"amount": "75.25", "from": "recorded", "to": "void"}}]
    with Session_() as db:  # still there: no hard deletes
        assert db.get(Donation, donation_id).status == "void"


def test_cancel_twice_is_409_invalid_transition(client, Session_, users, audit_spy):
    donation_id = make_donation(Session_, users, status="void")
    r = client.post(f"/api/donations/{donation_id}/cancel", headers=users[A]["headers"],
                    json={"reason": "again"})
    assert r.status_code == 409
    assert r.json()["error"]["code"] == "INVALID_TRANSITION"
    assert audit_spy == []


@pytest.mark.parametrize("bad", [{}, {"reason": ""}, {"reason": "   "}, {"reason": "x" * 256},
                                 {"reason": "ok", "status": "recorded"}])
def test_cancel_invalid_body_is_422(client, Session_, users, audit_spy, bad):
    donation_id = make_donation(Session_, users)
    r = client.post(f"/api/donations/{donation_id}/cancel", headers=users[A]["headers"], json=bad)
    assert r.status_code == 422
    assert audit_spy == []


def test_cancel_missing_donation_is_404(client, users):
    r = client.post("/api/donations/999999/cancel", headers=users[A]["headers"], json={"reason": "x"})
    assert r.status_code == 404
    assert r.json()["error"]["code"] == "DONATION_NOT_FOUND"


# ---------- no deletes ----------

@pytest.mark.parametrize("path", ["/api/donors/1", "/api/donations/1"])
def test_no_delete_routes(client, users, path):
    assert client.delete(path, headers=users[A]["headers"]).status_code == 405
    routes = [(m, r.path) for r in app.routes for m in getattr(r, "methods", ())]
    assert not [x for x in routes if x[0] == "DELETE" and x[1].startswith(("/api/donors", "/api/donations"))]
