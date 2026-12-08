"""Beneficiaries API (ticket S-01) and SEC-04.

SEC-04: beneficiary PII is encrypted at rest (a raw SELECT shows only "v1:"
tokens) and a field officer sees only their own assigned beneficiaries (another
officer's row is 404, never 403, D8).

Capabilities: register_beneficiary (admin, field), assign_beneficiary (admin),
view_beneficiary (admin, auditor, field own only). PII by role: admin masked,
field full, auditor none. All names and numbers below are synthetic.
"""
import itertools

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.security import create_access_token
from app.db.base import Base
from app.db.session import get_db
from app.main import app
from app.models import Beneficiary, User
from app.services import audit, crypto
from app.services.beneficiaries import context_for
from app.tests.matrix_report import ROLE_ORDER

PREFIX = "ben"
A, W, F, U = "admin", "warehouse", "field", "auditor"
F2 = "field2"          # a second field officer (officer B)
REGISTER = {A, F}
ASSIGN = {A}
VIEW = {A, F, U}
CALLERS = [*ROLE_ORDER, "anonymous"]
PII = {"full_name", "national_id", "phone", "address"}
_n = itertools.count(1)

PERSON = {
    "full_name": "Synthetic Person Alpha",
    "national_id": "00000-0000000-1",
    "phone": "+92 300 0000001",
    "address": "House 1, Synthetic Street, Test Town",
    "household_size": 5,
    "region": "Test Region North",
}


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
    """caller -> {"id", "headers"}; "anonymous" has no headers. Also a second
    field officer (F2), an inactive field officer and a warehouse user to use as
    invalid assignees."""
    out = {"anonymous": {"id": None, "headers": {}}}
    specs = [(r, r, True) for r in ROLE_ORDER] + [(F2, F, True), ("field_off", F, False)]
    with Session_() as db:
        for key, role, active in specs:
            user = User(username=f"{PREFIX}-{key}", password_hash="not-used", role=role, is_active=active)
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


def make_beneficiary(Session_, users, officer=F, status="active", **overrides) -> int:
    """Insert a row directly, encrypted the same way the service does."""
    data = {**PERSON, "full_name": f"Synthetic Person {next(_n)}", **overrides}
    with Session_() as db:
        row = Beneficiary(
            household_size=data["household_size"], region=data["region"], status=status,
            assigned_officer_id=users[officer]["id"] if officer else None,
            registered_by=users[A]["id"],
            **{f"{f}_enc": crypto.encrypt_optional(data.get(f), context=context_for(f)) for f in PII},
        )
        db.add(row)
        db.commit()
        return row.id


# ---------- permissions: every endpoint x every role + no token ----------

# name -> (method, path(id), body() or None, allowed roles, success status, audited on success)
ENDPOINTS = {
    "register": ("POST", lambda b: "/api/beneficiaries", lambda: dict(PERSON), REGISTER, 201, True),
    "list": ("GET", lambda b: "/api/beneficiaries", None, VIEW, 200, False),
    "get": ("GET", lambda b: f"/api/beneficiaries/{b}", None, VIEW, 200, True),
    "assign": ("POST", lambda b: f"/api/beneficiaries/{b}/assign",
               lambda: {"officer_id": None}, ASSIGN, 200, True),
}


@pytest.mark.parametrize("caller", CALLERS)
@pytest.mark.parametrize("name", list(ENDPOINTS))
def test_endpoint_permissions(client, Session_, users, audit_spy, name, caller):
    method, path, body, allowed, ok_status, audited = ENDPOINTS[name]
    ben_id = make_beneficiary(Session_, users, officer=F)  # owned by the field caller
    kwargs = {"headers": users[caller]["headers"]}
    if body:
        kwargs["json"] = body()
        if name == "assign":
            kwargs["json"]["officer_id"] = users[F2]["id"]
    r = client.request(method, path(ben_id), **kwargs)
    expected = 401 if caller == "anonymous" else ok_status if caller in allowed else 403
    assert r.status_code == expected, r.text
    assert len(audit_spy) == (1 if expected == ok_status and audited else 0)


def test_no_delete_patch_or_deactivate_route(client, Session_, users):
    """Editing and deactivating wait for a capability decision (Q6)."""
    ben_id = make_beneficiary(Session_, users)
    h = users[A]["headers"]
    assert client.delete(f"/api/beneficiaries/{ben_id}", headers=h).status_code == 405
    assert client.patch(f"/api/beneficiaries/{ben_id}", headers=h, json={"region": "X"}).status_code == 405
    assert client.post(f"/api/beneficiaries/{ben_id}/deactivate", headers=h, json={}).status_code == 404


# ---------- register ----------

def test_field_officer_registers_to_themselves_and_sees_full_pii(client, users, audit_spy):
    # Even if they try to assign someone else, the server forces the caller.
    r = client.post("/api/beneficiaries", headers=users[F]["headers"],
                    json={**PERSON, "assigned_officer_id": users[F2]["id"]})
    assert r.status_code == 201, r.text
    body = r.json()
    assert set(body) == {"id", "full_name", "national_id", "phone", "address", "household_size",
                         "region", "status", "assigned_officer_id", "registered_by", "created_at"}
    assert body["assigned_officer_id"] == users[F]["id"]
    assert body["registered_by"] == users[F]["id"]
    assert body["status"] == "active"
    for f in PII:
        assert body[f] == PERSON[f]
    assert audit_spy == [{"action": "beneficiary_register", "actor_id": users[F]["id"],
                          "target": f"beneficiary:{body['id']}",
                          "details": {"assigned_officer_id": users[F]["id"]}}]


def test_admin_registers_unassigned_or_assigned_and_sees_masked(client, users):
    r = client.post("/api/beneficiaries", headers=users[A]["headers"], json=PERSON)
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["assigned_officer_id"] is None
    assert body["full_name"] == "*" * (len(PERSON["full_name"]) - 4) + PERSON["full_name"][-4:]
    assert body["national_id"].endswith("00-1") and body["national_id"].startswith("*")
    r = client.post("/api/beneficiaries", headers=users[A]["headers"],
                    json={**PERSON, "assigned_officer_id": users[F2]["id"]})
    assert r.status_code == 201
    assert r.json()["assigned_officer_id"] == users[F2]["id"]


def test_optional_pii_may_be_left_out(client, users):
    r = client.post("/api/beneficiaries", headers=users[F]["headers"],
                    json={"full_name": "Synthetic Minimal", "household_size": 1, "region": "R1"})
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["national_id"] is None and body["phone"] is None and body["address"] is None


@pytest.mark.parametrize("assignee", ["field_off", W, A])
def test_admin_must_assign_an_active_field_officer(client, users, audit_spy, assignee):
    r = client.post("/api/beneficiaries", headers=users[A]["headers"],
                    json={**PERSON, "assigned_officer_id": users[assignee]["id"]})
    assert r.status_code == 422
    assert r.json()["error"]["code"] == "VALIDATION_ERROR"
    assert audit_spy == []


def test_admin_assign_to_unknown_user_is_422(client, users):
    r = client.post("/api/beneficiaries", headers=users[A]["headers"],
                    json={**PERSON, "assigned_officer_id": 999999})
    assert r.status_code == 422


@pytest.mark.parametrize("bad", [
    {},
    {**PERSON, "full_name": "   "},
    {**PERSON, "full_name": "x" * 121},
    {**PERSON, "national_id": "ABC-123"},
    {**PERSON, "phone": "call me"},
    {**PERSON, "address": "a" * 256},
    {**PERSON, "household_size": 0},
    {**PERSON, "household_size": 51},
    {**PERSON, "household_size": "five"},
    {**PERSON, "region": ""},
    {**PERSON, "region": "<script>"},
    {**PERSON, "status": "inactive"},       # extra field
    {**PERSON, "registered_by": 1},         # extra field
    {**PERSON, "full_name_enc": "v1:AAAA"},  # cannot write a column directly
])
def test_register_invalid_body_is_422(client, users, audit_spy, bad):
    r = client.post("/api/beneficiaries", headers=users[F]["headers"], json=bad)
    assert r.status_code == 422
    assert r.json()["error"]["code"] == "VALIDATION_ERROR"
    assert audit_spy == []


def test_validation_error_never_echoes_submitted_pii(client, users):
    r = client.post("/api/beneficiaries", headers=users[F]["headers"],
                    json={**PERSON, "phone": "Synthetic Secret Phone"})
    assert r.status_code == 422
    assert "Synthetic Secret Phone" not in r.text
    assert PERSON["full_name"] not in r.text


# ---------- read: redaction by role ----------

def test_get_redacts_by_role_and_audits_the_view(client, Session_, users, audit_spy):
    ben_id = make_beneficiary(Session_, users, officer=F, full_name="Synthetic Redact Test")
    field = client.get(f"/api/beneficiaries/{ben_id}", headers=users[F]["headers"]).json()
    admin = client.get(f"/api/beneficiaries/{ben_id}", headers=users[A]["headers"]).json()
    auditor = client.get(f"/api/beneficiaries/{ben_id}", headers=users[U]["headers"]).json()

    assert field["full_name"] == "Synthetic Redact Test"
    assert field["phone"] == PERSON["phone"]
    assert admin["full_name"] == "*" * 17 + "Test"
    assert admin["phone"] == "*" * (len(PERSON["phone"]) - 4) + "0001"
    assert all(auditor[f] is None for f in PII)
    for body in (field, admin, auditor):
        assert body["household_size"] == 5 and body["region"] == PERSON["region"]
        assert not any(k.endswith("_enc") for k in body)

    assert [c["action"] for c in audit_spy] == ["beneficiary_view"] * 3
    assert [c["actor_id"] for c in audit_spy] == [users[F]["id"], users[A]["id"], users[U]["id"]]
    assert all(c["target"] == f"beneficiary:{ben_id}" and not c.get("details") for c in audit_spy)


def test_auditor_reads_never_decrypt(client, Session_, users, monkeypatch):
    ben_id = make_beneficiary(Session_, users)

    def boom(*a, **k):
        raise AssertionError("decrypt called for a role with no PII access")

    monkeypatch.setattr(crypto, "decrypt_field", boom)
    assert client.get(f"/api/beneficiaries/{ben_id}", headers=users[U]["headers"]).status_code == 200
    assert client.get("/api/beneficiaries", headers=users[U]["headers"]).status_code == 200


def test_get_missing_is_404(client, users, audit_spy):
    r = client.get("/api/beneficiaries/999999", headers=users[A]["headers"])
    assert r.status_code == 404
    assert r.json()["error"]["code"] == "BENEFICIARY_NOT_FOUND"
    assert audit_spy == []


def test_list_is_paginated_filtered_redacted_and_not_audited(client, Session_, users, audit_spy):
    region = f"ListRegion {next(_n)}"
    ids = [make_beneficiary(Session_, users, officer=F, region=region) for _ in range(3)]
    other = make_beneficiary(Session_, users, officer=F2, region=region)
    gone = make_beneficiary(Session_, users, officer=F, region=region, status="inactive")

    r = client.get("/api/beneficiaries", headers=users[A]["headers"],
                   params={"region": region, "status": "active", "page_size": 2})
    body = r.json()
    assert body["total"] == 4 and [b["id"] for b in body["items"]] == ids[:2]
    assert all(b["full_name"].startswith("*") for b in body["items"])

    by_officer = client.get("/api/beneficiaries", headers=users[U]["headers"],
                            params={"region": region, "assigned_officer_id": users[F2]["id"]}).json()
    assert [b["id"] for b in by_officer["items"]] == [other]
    assert by_officer["items"][0]["full_name"] is None

    inactive = client.get("/api/beneficiaries", headers=users[A]["headers"],
                          params={"region": region, "status": "inactive"}).json()
    assert [b["id"] for b in inactive["items"]] == [gone]
    assert audit_spy == []


@pytest.mark.parametrize("params", [{"status": "deleted"}, {"assigned_officer_id": 0},
                                    {"region": "x" * 61}, {"page_size": 101}])
def test_list_bad_query_is_422(client, users, params):
    assert client.get("/api/beneficiaries", headers=users[A]["headers"], params=params).status_code == 422


def test_tampered_row_is_refused_not_shown(client, Session_, users, engine):
    ben_id = make_beneficiary(Session_, users, officer=F)
    with engine.begin() as conn:
        # Move the phone token into the full_name column: AAD makes it fail.
        conn.execute(text("UPDATE beneficiaries SET full_name_enc = phone_enc WHERE id = :i"), {"i": ben_id})
    r = client.get(f"/api/beneficiaries/{ben_id}", headers=users[F]["headers"])
    assert r.status_code == 500
    assert r.json()["error"]["code"] == "DECRYPTION_FAILED"
    assert PERSON["phone"] not in r.text


# ---------- assign ----------

def test_assign_moves_the_beneficiary_between_officers(client, Session_, users, audit_spy):
    ben_id = make_beneficiary(Session_, users, officer=F)
    r = client.post(f"/api/beneficiaries/{ben_id}/assign", headers=users[A]["headers"],
                    json={"officer_id": users[F2]["id"]})
    assert r.status_code == 200, r.text
    assert r.json()["assigned_officer_id"] == users[F2]["id"]
    assert r.json()["full_name"].startswith("*")  # admin view stays masked
    assert audit_spy == [{"action": "beneficiary_assign", "actor_id": users[A]["id"],
                          "target": f"beneficiary:{ben_id}",
                          "details": {"officer_id": users[F2]["id"], "previous_officer_id": users[F]["id"]}}]
    # The old officer loses access at once; the new one gains it.
    assert client.get(f"/api/beneficiaries/{ben_id}", headers=users[F]["headers"]).status_code == 404
    assert client.get(f"/api/beneficiaries/{ben_id}", headers=users[F2]["headers"]).status_code == 200


def test_assign_unassigned_beneficiary(client, Session_, users):
    ben_id = make_beneficiary(Session_, users, officer=None)
    r = client.post(f"/api/beneficiaries/{ben_id}/assign", headers=users[A]["headers"],
                    json={"officer_id": users[F]["id"]})
    assert r.status_code == 200 and r.json()["assigned_officer_id"] == users[F]["id"]


def test_assign_errors(client, Session_, users, audit_spy):
    h = users[A]["headers"]
    ben_id = make_beneficiary(Session_, users)
    gone = make_beneficiary(Session_, users, status="inactive")
    assert client.post("/api/beneficiaries/999999/assign", headers=h,
                       json={"officer_id": users[F]["id"]}).status_code == 404
    r = client.post(f"/api/beneficiaries/{gone}/assign", headers=h, json={"officer_id": users[F]["id"]})
    assert r.status_code == 409 and r.json()["error"]["code"] == "INVALID_STATE"
    for bad in ("field_off", W, U):
        r = client.post(f"/api/beneficiaries/{ben_id}/assign", headers=h, json={"officer_id": users[bad]["id"]})
        assert r.status_code == 422
    for body in ({}, {"officer_id": "x"}, {"officer_id": users[F]["id"], "note": "x"}):
        assert client.post(f"/api/beneficiaries/{ben_id}/assign", headers=h, json=body).status_code == 422
    assert audit_spy == []


# ======================================================================
# SEC-04: encrypted at rest, and an officer sees only their own people.
# ======================================================================

def test_sec04_raw_select_shows_only_v1_tokens(client, users, engine):
    """Register through the API, then read the table with raw SQL: every PII
    column holds a v1: token, and the plaintext appears nowhere in the row."""
    r = client.post("/api/beneficiaries", headers=users[F]["headers"], json=PERSON)
    ben_id = r.json()["id"]
    with engine.connect() as conn:
        row = conn.execute(text("SELECT * FROM beneficiaries WHERE id = :i"), {"i": ben_id}).mappings().one()
    for f in PII:
        assert row[f"{f}_enc"].startswith("v1:"), f
    dump = " ".join(str(v) for v in row.values())
    for f in PII:
        assert PERSON[f] not in dump, f
    # No plaintext column exists at all.
    assert not (PII & set(row.keys()))
    # And the token decrypts only with its own column as context.
    assert crypto.decrypt_field(row["full_name_enc"], context="beneficiaries.full_name") == PERSON["full_name"]
    with pytest.raises(ValueError):
        crypto.decrypt_field(row["full_name_enc"], context="beneficiaries.address")


def test_sec04_officer_a_cannot_read_officer_b_beneficiary(client, Session_, users, audit_spy):
    b_id = make_beneficiary(Session_, users, officer=F2, full_name="Synthetic Officer B Person")
    r = client.get(f"/api/beneficiaries/{b_id}", headers=users[F]["headers"])
    # 404, identical to a missing row (D8): officer A cannot even learn the id exists.
    assert r.status_code == 404
    missing = client.get("/api/beneficiaries/999999", headers=users[F]["headers"])
    assert r.json() == missing.json()
    assert "Synthetic Officer B Person" not in r.text
    assert audit_spy == []
    assert client.get(f"/api/beneficiaries/{b_id}", headers=users[F2]["headers"]).status_code == 200


def test_sec04_officer_list_contains_only_own_rows(client, Session_, users):
    region = f"Sec04 Region {next(_n)}"
    mine = [make_beneficiary(Session_, users, officer=F, region=region) for _ in range(2)]
    make_beneficiary(Session_, users, officer=F2, region=region)
    make_beneficiary(Session_, users, officer=None, region=region)
    body = client.get("/api/beneficiaries", headers=users[F]["headers"], params={"region": region}).json()
    assert [b["id"] for b in body["items"]] == mine and body["total"] == 2
    # Filtering for another officer's id does not widen the scope.
    other = client.get("/api/beneficiaries", headers=users[F]["headers"],
                       params={"region": region, "assigned_officer_id": users[F2]["id"]}).json()
    assert other["items"] == [] and other["total"] == 0
    # Admin sees all four.
    assert client.get("/api/beneficiaries", headers=users[A]["headers"],
                      params={"region": region}).json()["total"] == 4


def test_sec04_no_pii_in_audit_details(client, users, Session_, audit_spy):
    r = client.post("/api/beneficiaries", headers=users[A]["headers"],
                    json={**PERSON, "assigned_officer_id": users[F]["id"]})
    ben_id = r.json()["id"]
    client.get(f"/api/beneficiaries/{ben_id}", headers=users[F]["headers"])
    client.post(f"/api/beneficiaries/{ben_id}/assign", headers=users[A]["headers"],
                json={"officer_id": users[F2]["id"]})
    flat = repr(audit_spy)
    for f in PII:
        assert PERSON[f] not in flat
    assert "v1:" not in flat
