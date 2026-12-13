"""PATCH /beneficiaries/{id} and POST /beneficiaries/{id}/deactivate (P1-05).

PATCH needs register_beneficiary (admin, field); a field officer reaches only their own
rows (someone else's is 404, D8). Deactivate needs assign_beneficiary (admin only).
SEC-04 must still hold after an edit: the column holds ciphertext, only changed fields are
encrypted again, and the audit entry carries field NAMES only. All data is synthetic.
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
from app.models import User
from app.services import audit
from app.tests.matrix_report import ROLE_ORDER
from app.tests.test_beneficiaries import PERSON, PII, make_beneficiary

PREFIX = "benu"
A, W, F, U = "admin", "warehouse", "field", "auditor"
F2 = "field2"
CALLERS = [*ROLE_ORDER, "anonymous"]
_n = itertools.count(1)


# ---------- fixtures ----------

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


def raw_row(engine, ben_id) -> dict:
    with engine.connect() as conn:
        return dict(conn.execute(text("SELECT * FROM beneficiaries WHERE id = :i"), {"i": ben_id}).mappings().one())


# ---------- permissions: every role + no token ----------

@pytest.mark.parametrize("caller", CALLERS)
def test_patch_permissions(client, Session_, users, audit_spy, caller):
    ben_id = make_beneficiary(Session_, users, officer=F)   # owned by the field caller
    r = client.patch(f"/api/beneficiaries/{ben_id}", json={"region": "Test Region South"},
                     headers=users[caller]["headers"])
    expected = 401 if caller == "anonymous" else (200 if caller in {A, F} else 403)
    assert r.status_code == expected, r.text
    assert len(audit_spy) == (1 if expected == 200 else 0)


@pytest.mark.parametrize("caller", CALLERS)
def test_deactivate_permissions(client, Session_, users, audit_spy, caller):
    ben_id = make_beneficiary(Session_, users, officer=F)
    r = client.post(f"/api/beneficiaries/{ben_id}/deactivate", headers=users[caller]["headers"])
    expected = 401 if caller == "anonymous" else (200 if caller == A else 403)
    assert r.status_code == expected, r.text
    assert len(audit_spy) == (1 if expected == 200 else 0)


# ---------- PATCH behaviour ----------

def test_field_officer_edits_own_record_and_sees_full_pii(client, Session_, users, audit_spy):
    ben_id = make_beneficiary(Session_, users, officer=F)
    r = client.patch(f"/api/beneficiaries/{ben_id}", headers=users[F]["headers"],
                     json={"full_name": "  Synthetic Person Beta  ", "household_size": 7})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["full_name"] == "Synthetic Person Beta"
    assert body["household_size"] == 7
    assert body["phone"] == PERSON["phone"] and body["region"] == PERSON["region"]
    assert audit_spy == [{"action": "beneficiary_update", "actor_id": users[F]["id"],
                          "target": f"beneficiary:{ben_id}",
                          "details": {"fields": ["full_name", "household_size"]}}]
    again = client.get(f"/api/beneficiaries/{ben_id}", headers=users[F]["headers"]).json()
    assert again["full_name"] == "Synthetic Person Beta" and again["household_size"] == 7


def test_admin_edits_any_record_and_sees_masked_pii(client, Session_, users):
    ben_id = make_beneficiary(Session_, users, officer=F)
    r = client.patch(f"/api/beneficiaries/{ben_id}", headers=users[A]["headers"],
                     json={"phone": "+92 300 9999999"})
    assert r.status_code == 200, r.text
    assert r.json()["phone"].endswith("9999") and "+92 300 9999999" != r.json()["phone"]
    full = client.get(f"/api/beneficiaries/{ben_id}", headers=users[F]["headers"]).json()
    assert full["phone"] == "+92 300 9999999"


def test_field_officer_cannot_edit_someone_elses_record_it_is_404(client, Session_, users, audit_spy):
    ben_id = make_beneficiary(Session_, users, officer=F2)
    r = client.patch(f"/api/beneficiaries/{ben_id}", headers=users[F]["headers"], json={"region": "Elsewhere"})
    assert r.status_code == 404, r.text
    assert r.json()["error"]["code"] == "BENEFICIARY_NOT_FOUND"
    assert audit_spy == []


def test_patch_missing_row_is_404(client, users, audit_spy):
    r = client.patch("/api/beneficiaries/999999", headers=users[A]["headers"], json={"region": "X"})
    assert r.status_code == 404 and audit_spy == []


def test_patch_inactive_beneficiary_is_409(client, Session_, users, audit_spy):
    ben_id = make_beneficiary(Session_, users, officer=F, status="inactive")
    r = client.patch(f"/api/beneficiaries/{ben_id}", headers=users[A]["headers"], json={"region": "X"})
    assert r.status_code == 409, r.text
    assert r.json()["error"]["code"] == "INVALID_STATE"
    assert audit_spy == []


def test_optional_pii_can_be_cleared_with_null(client, Session_, users):
    ben_id = make_beneficiary(Session_, users, officer=F)
    r = client.patch(f"/api/beneficiaries/{ben_id}", headers=users[F]["headers"],
                     json={"national_id": None, "address": None})
    assert r.status_code == 200, r.text
    assert r.json()["national_id"] is None and r.json()["address"] is None
    assert r.json()["phone"] == PERSON["phone"]


@pytest.mark.parametrize("bad", [
    {}, {"full_name": None}, {"full_name": ""}, {"full_name": "   "}, {"full_name": "x" * 121},
    {"household_size": None}, {"household_size": 0}, {"household_size": 51},
    {"region": None}, {"region": ""}, {"region": "bad<region>"},
    {"national_id": "abc"}, {"phone": "call me"}, {"address": "x" * 256},
    {"status": "inactive"}, {"assigned_officer_id": 1}, {"registered_by": 1}, {"id": 5},
])
def test_patch_bad_body_is_422_and_changes_nothing(client, Session_, users, audit_spy, engine, bad):
    ben_id = make_beneficiary(Session_, users, officer=F)
    before = raw_row(engine, ben_id)
    r = client.patch(f"/api/beneficiaries/{ben_id}", headers=users[A]["headers"], json=bad)
    assert r.status_code == 422, r.text
    assert audit_spy == []
    assert raw_row(engine, ben_id) == before


# ---------- SEC-04 still holds after an edit ----------

def test_sec04_edited_columns_are_ciphertext_and_untouched_ones_are_unchanged(client, Session_, users, engine):
    ben_id = make_beneficiary(Session_, users, officer=F)
    before = raw_row(engine, ben_id)
    new_name, new_phone = "Synthetic Person Gamma", "+92 300 5555555"
    r = client.patch(f"/api/beneficiaries/{ben_id}", headers=users[F]["headers"],
                     json={"full_name": new_name, "phone": new_phone})
    assert r.status_code == 200, r.text
    after = raw_row(engine, ben_id)
    for column in ("full_name_enc", "phone_enc"):
        assert after[column].startswith("v1:")
        assert after[column] != before[column]              # re-encrypted
    for plain in (new_name, new_phone):
        assert not any(plain in str(v) for v in after.values())
    # Columns that were not in the request keep exactly the same ciphertext.
    assert after["national_id_enc"] == before["national_id_enc"]
    assert after["address_enc"] == before["address_enc"]


def test_same_value_sent_twice_still_gives_a_fresh_ciphertext(client, Session_, users, engine):
    ben_id = make_beneficiary(Session_, users, officer=F)
    client.patch(f"/api/beneficiaries/{ben_id}", headers=users[F]["headers"], json={"phone": "+92 300 1111111"})
    first = raw_row(engine, ben_id)["phone_enc"]
    client.patch(f"/api/beneficiaries/{ben_id}", headers=users[F]["headers"], json={"phone": "+92 300 1111111"})
    assert raw_row(engine, ben_id)["phone_enc"] != first     # new nonce every time


def test_audit_entry_has_field_names_only_never_values(client, Session_, users, audit_spy):
    ben_id = make_beneficiary(Session_, users, officer=F)
    client.patch(f"/api/beneficiaries/{ben_id}", headers=users[F]["headers"],
                 json={"national_id": "99999-9999999-9", "address": "Secret Lane 5", "region": "Moved Region"})
    (entry,) = audit_spy
    assert entry["details"] == {"fields": ["address", "national_id", "region"]}
    flat = str(entry)
    for secret in ("99999-9999999-9", "Secret Lane 5", "Moved Region"):
        assert secret not in flat


# ---------- deactivate ----------

def test_admin_deactivates_and_the_row_stays(client, Session_, users, audit_spy):
    ben_id = make_beneficiary(Session_, users, officer=F)
    r = client.post(f"/api/beneficiaries/{ben_id}/deactivate", headers=users[A]["headers"])
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "inactive" and r.json()["id"] == ben_id
    assert audit_spy == [{"action": "beneficiary_deactivate", "actor_id": users[A]["id"],
                          "target": f"beneficiary:{ben_id}",
                          "details": {"assigned_officer_id": users[F]["id"]}}]
    listed = client.get("/api/beneficiaries", params={"status": "inactive"}, headers=users[A]["headers"])
    assert ben_id in [row["id"] for row in listed.json()["items"]]


def test_deactivate_twice_is_409_and_missing_row_is_404(client, Session_, users, audit_spy):
    ben_id = make_beneficiary(Session_, users, officer=F)
    h = users[A]["headers"]
    assert client.post(f"/api/beneficiaries/{ben_id}/deactivate", headers=h).status_code == 200
    audit_spy.clear()
    r = client.post(f"/api/beneficiaries/{ben_id}/deactivate", headers=h)
    assert r.status_code == 409 and r.json()["error"]["code"] == "INVALID_STATE"
    assert client.post("/api/beneficiaries/999999/deactivate", headers=h).status_code == 404
    assert audit_spy == []


def test_inactive_beneficiary_cannot_be_edited_or_assigned(client, Session_, users):
    ben_id = make_beneficiary(Session_, users, officer=F)
    h = users[A]["headers"]
    client.post(f"/api/beneficiaries/{ben_id}/deactivate", headers=h)
    assert client.patch(f"/api/beneficiaries/{ben_id}", headers=h, json={"region": "X"}).status_code == 409
    assert client.post(f"/api/beneficiaries/{ben_id}/assign", headers=h,
                       json={"officer_id": users[F2]["id"]}).status_code == 409


def test_deactivated_beneficiary_still_decrypts_for_the_field_officer(client, Session_, users):
    ben_id = make_beneficiary(Session_, users, officer=F)
    client.post(f"/api/beneficiaries/{ben_id}/deactivate", headers=users[A]["headers"])
    r = client.get(f"/api/beneficiaries/{ben_id}", headers=users[F]["headers"])
    assert r.status_code == 200 and r.json()["status"] == "inactive"
    assert all(r.json()[f] for f in PII)
