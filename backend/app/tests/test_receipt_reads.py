"""GET /purchases/{id}/receipts and GET /receipts/{id} (P1-02).

Both need view_purchases (admin, warehouse, auditor). Each receipt carries `last_verify`,
the newest receipt_verify audit entry (None if never verified): the receipts table gets no
extra columns, so it stays append-only. Fixtures follow tests/test_deactivate.py.
"""
import itertools
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.config import settings
from app.core.security import create_access_token
from app.db.base import Base
from app.db.session import get_db
from app.main import app
from app.models import AuditLog, Purchase, Receipt, Supplier, User
from app.tests.matrix_report import ROLE_ORDER

PREFIX = "rread"
A, W, F, U = "admin", "warehouse", "field", "auditor"
VIEW = {A, W, U}      # view_purchases
CALLERS = [*ROLE_ORDER, "anonymous"]
PDF = b"%PDF-1.4\n% synthetic test receipt\n%%EOF\n"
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


@pytest.fixture(autouse=True)
def rdir(tmp_path, monkeypatch):
    folder = tmp_path / "receipts"
    monkeypatch.setattr(settings, "receipt_dir", str(folder))
    return folder


def make_purchase(Session_, users) -> int:
    with Session_() as db:
        s = Supplier(name=f"RR Supplier {next(_n)}", status="active", created_by=users[W]["id"])
        db.add(s)
        db.flush()
        p = Purchase(supplier_id=s.id, reference_no=f"PO-RR{next(_n)}", status="ordered",
                     total_amount=Decimal("10.00"), created_by=users[W]["id"])
        db.add(p)
        db.commit()
        return p.id


def upload(client, users, purchase_id, name="invoice.pdf") -> dict:
    r = client.post(f"/api/purchases/{purchase_id}/receipts",
                    files={"file": (name, PDF, "application/pdf")}, headers=users[W]["headers"])
    assert r.status_code == 201, r.text
    return r.json()


def add_verify_entry(Session_, users, receipt_id, valid=True, reason=None):
    """A receipt_verify audit row as the verify route writes it (hashes are dummies here)."""
    with Session_() as db:
        n = next(_n)
        db.add(AuditLog(
            actor_id=users[U]["id"], action="receipt_verify", target=f"receipt:{receipt_id}",
            outcome="success" if valid else "failure",
            details={"stored_sha256": "a" * 64, "computed_sha256": None, "reason": reason},
            prev_hash="0" * 64, entry_hash=f"{n:064x}"))
        db.commit()


FIELDS = {"id", "purchase_id", "original_filename", "content_type", "size_bytes", "sha256",
          "uploaded_by", "uploaded_at", "last_verify"}


# ---------- permissions ----------

@pytest.mark.parametrize("caller", CALLERS)
@pytest.mark.parametrize("which", ["list", "get"])
def test_read_permissions(client, users, Session_, which, caller):
    pid = make_purchase(Session_, users)
    rid = upload(client, users, pid)["id"]
    url = f"/api/purchases/{pid}/receipts" if which == "list" else f"/api/receipts/{rid}"
    r = client.get(url, headers=users[caller]["headers"])
    expected = 401 if caller == "anonymous" else (200 if caller in VIEW else 403)
    assert r.status_code == expected, r.text


# ---------- list ----------

def test_list_is_newest_first_and_only_this_purchases_receipts(client, users, Session_):
    pid = make_purchase(Session_, users)
    first = upload(client, users, pid, name="first.pdf")
    second = upload(client, users, pid, name="second.pdf")
    upload(client, users, make_purchase(Session_, users), name="other.pdf")
    r = client.get(f"/api/purchases/{pid}/receipts", headers=users[A]["headers"])
    assert r.status_code == 200, r.text
    body = r.json()
    assert [x["id"] for x in body] == [second["id"], first["id"]]
    assert [x["original_filename"] for x in body] == ["second.pdf", "first.pdf"]
    assert all(set(x) == FIELDS for x in body)
    assert all(x["purchase_id"] == pid for x in body)


def test_list_of_a_purchase_without_receipts_is_empty(client, users, Session_):
    r = client.get(f"/api/purchases/{make_purchase(Session_, users)}/receipts",
                   headers=users[U]["headers"])
    assert r.status_code == 200 and r.json() == []


def test_list_missing_purchase_is_404(client, users):
    r = client.get("/api/purchases/999999/receipts", headers=users[A]["headers"])
    assert r.status_code == 404, r.text
    assert r.json()["error"]["code"] == "PURCHASE_NOT_FOUND"


# ---------- get one ----------

def test_get_one_matches_the_upload_response_and_hides_the_stored_name(client, users, Session_):
    pid = make_purchase(Session_, users)
    up = upload(client, users, pid)
    r = client.get(f"/api/receipts/{up['id']}", headers=users[W]["headers"])
    assert r.status_code == 200, r.text
    body = r.json()
    assert set(body) == FIELDS
    assert "stored_filename" not in body
    assert {k: v for k, v in body.items() if k != "last_verify"} == up
    assert body["last_verify"] is None


def test_get_missing_receipt_is_404(client, users):
    r = client.get("/api/receipts/999999", headers=users[A]["headers"])
    assert r.status_code == 404, r.text
    assert r.json()["error"]["code"] == "NOT_FOUND"


def test_get_with_a_non_number_id_is_422(client, users):
    r = client.get("/api/receipts/abc", headers=users[A]["headers"])
    assert r.status_code == 422


# ---------- last verify result ----------

def test_last_verify_is_the_newest_entry_for_that_receipt_only(client, users, Session_):
    pid = make_purchase(Session_, users)
    a, b = upload(client, users, pid, name="a.pdf"), upload(client, users, pid, name="b.pdf")
    add_verify_entry(Session_, users, a["id"], valid=False, reason="HASH_MISMATCH")
    add_verify_entry(Session_, users, a["id"], valid=True)         # newest for a
    add_verify_entry(Session_, users, b["id"], valid=False, reason="FILE_MISSING")
    body = {x["id"]: x for x in client.get(f"/api/purchases/{pid}/receipts",
                                           headers=users[A]["headers"]).json()}
    assert body[a["id"]]["last_verify"]["valid"] is True
    assert body[a["id"]]["last_verify"]["reason"] is None
    assert body[b["id"]]["last_verify"]["valid"] is False
    assert body[b["id"]]["last_verify"]["reason"] == "FILE_MISSING"
    assert body[a["id"]]["last_verify"]["verified_at"]


def test_a_receipt_never_verified_has_no_last_verify(client, users, Session_):
    pid = make_purchase(Session_, users)
    a, b = upload(client, users, pid, name="a.pdf"), upload(client, users, pid, name="b.pdf")
    add_verify_entry(Session_, users, a["id"])
    body = {x["id"]: x for x in client.get(f"/api/purchases/{pid}/receipts",
                                           headers=users[A]["headers"]).json()}
    assert body[a["id"]]["last_verify"] is not None
    assert body[b["id"]]["last_verify"] is None


def test_another_receipts_verify_entry_never_shows_up(client, users, Session_):
    """Targets are matched exactly: an entry for a different receipt id is ignored."""
    pid = make_purchase(Session_, users)
    rec = upload(client, users, pid)
    add_verify_entry(Session_, users, rec["id"] * 10 + 10_000)
    r = client.get(f"/api/receipts/{rec['id']}", headers=users[A]["headers"])
    assert r.json()["last_verify"] is None


def test_real_verify_then_get_shows_the_result(client, users, Session_, rdir):
    """No mocking: the verify route writes the audit entry, the read route reports it."""
    pid = make_purchase(Session_, users)
    rec = upload(client, users, pid)
    ok = client.get(f"/api/receipts/{rec['id']}/verify", headers=users[U]["headers"])
    assert ok.status_code == 200 and ok.json()["valid"] is True
    assert client.get(f"/api/receipts/{rec['id']}",
                      headers=users[A]["headers"]).json()["last_verify"]["valid"] is True
    # Tamper with the stored file, verify again: the newest result is now a failure.
    with Session_() as db:
        stored = rdir / db.get(Receipt, rec["id"]).stored_filename
    stored.write_bytes(PDF + b"tampered")
    bad = client.get(f"/api/receipts/{rec['id']}/verify", headers=users[U]["headers"])
    assert bad.status_code == 200 and bad.json()["valid"] is False
    last = client.get(f"/api/receipts/{rec['id']}", headers=users[A]["headers"]).json()["last_verify"]
    assert last["valid"] is False and last["reason"] == "HASH_MISMATCH"


def test_reading_receipts_writes_no_audit_entry(client, users, Session_):
    pid = make_purchase(Session_, users)
    rec = upload(client, users, pid)
    with Session_() as db:
        before = db.query(AuditLog).count()
    client.get(f"/api/purchases/{pid}/receipts", headers=users[A]["headers"])
    client.get(f"/api/receipts/{rec['id']}", headers=users[A]["headers"])
    with Session_() as db:
        assert db.query(AuditLog).count() == before
