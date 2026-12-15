"""Certificates API (view_certificates to read, revoke_certificates to revoke)
and the app.pki_admin command.

Fixtures follow tests/test_permissions.py. Field officers see only their own
certificates (others: 404, D8). Revoke regenerates the CRL file (D14).
"""
import io
import itertools

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import pki_admin
from app.core.security import create_access_token
from app.db.base import Base
from app.db.session import get_db
from app.main import app
from app.models import Certificate, User
from app.services import audit, pki
from app.services import certificates as svc
from app.tests import pki_helpers as h
from app.tests.matrix_report import ROLE_ORDER

PREFIX = "cert"
A, W, F, U = "admin", "warehouse", "field", "auditor"
VIEW = {A, F, U}
REVOKE = {A}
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
    out = {"anonymous": {"id": None, "headers": {}}}
    with Session_() as db:
        for role in [*ROLE_ORDER, "field2"]:
            user = User(username=f"{PREFIX}-{role}", password_hash="not-used",
                        role=F if role == "field2" else role, is_active=True)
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


@pytest.fixture(scope="module")
def ca():
    return h.make_ca()


@pytest.fixture
def crl_dir(ca, tmp_path, monkeypatch):
    d = h.install(ca, tmp_path, monkeypatch)
    (d / pki.ROOT_CRL).write_bytes(h.root_crl_pem(ca))
    return d


@pytest.fixture
def make_cert(Session_, ca, users):
    """Issue a certificate with the test CA and store it for a user (by fixture key)."""
    def make(owner="field"):
        cert, _ = ca.issue(f"{PREFIX}-{owner}-{next(_n)}")
        with Session_() as db:
            row = Certificate(
                serial=pki.serial_hex(cert.serial_number), user_id=users[owner]["id"],
                subject_cn=cert.subject.rfc4514_string()[:120],
                certificate_pem=h.pem(cert).decode(),
                fingerprint_sha256=cert.fingerprint(hashes.SHA256()).hex(),
                status="active", not_before=cert.not_valid_before_utc, not_after=cert.not_valid_after_utc,
            )
            db.add(row)
            db.commit()
            return row.serial
    return make


# ---------- list ----------

@pytest.mark.parametrize("caller", CALLERS)
def test_list_permissions(client, users, caller):
    r = client.get("/api/certificates", headers=users[caller]["headers"])
    expected = 401 if caller == "anonymous" else (200 if caller in VIEW else 403)
    assert r.status_code == expected, r.text


def test_field_lists_only_own(client, users, make_cert):
    mine = make_cert("field")
    theirs = make_cert("field2")
    r = client.get("/api/certificates?page_size=100", headers=users[F]["headers"])
    serials = {c["serial"] for c in r.json()["items"]}
    assert mine in serials and theirs not in serials
    assert all(c["user_id"] == users[F]["id"] for c in r.json()["items"])
    # Asking for someone else's user_id gives nothing, not their certificates.
    r = client.get(f"/api/certificates?user_id={users['field2']['id']}", headers=users[F]["headers"])
    assert r.json()["items"] == []


@pytest.mark.parametrize("caller", [A, U])
def test_admin_and_auditor_list_all_with_filters(client, users, make_cert, caller):
    theirs = make_cert("field2")
    r = client.get(f"/api/certificates?user_id={users['field2']['id']}&status=active&page_size=100",
                   headers=users[caller]["headers"])
    assert r.status_code == 200
    items = r.json()["items"]
    assert theirs in {c["serial"] for c in items}
    assert all(c["user_id"] == users["field2"]["id"] and c["status"] == "active" for c in items)
    body = items[0]
    assert set(body) == {"serial", "user_id", "subject_cn", "fingerprint_sha256", "status", "not_before",
                         "not_after", "issued_at", "revoked_at", "revocation_reason", "certificate_pem"}
    assert "PRIVATE" not in body["certificate_pem"]


def test_list_rejects_bad_status_filter(client, users):
    r = client.get("/api/certificates?status=deleted", headers=users[A]["headers"])
    assert r.status_code == 422


# ---------- get ----------

def test_get_own_and_not_others(client, users, make_cert):
    mine, theirs = make_cert("field"), make_cert("field2")
    assert client.get(f"/api/certificates/{mine}", headers=users[F]["headers"]).status_code == 200
    r = client.get(f"/api/certificates/{theirs}", headers=users[F]["headers"])
    assert r.status_code == 404
    assert r.json()["error"]["code"] == "CERTIFICATE_NOT_FOUND"


@pytest.mark.parametrize("caller", CALLERS)
def test_get_permissions(client, users, make_cert, caller):
    serial = make_cert("field2")
    r = client.get(f"/api/certificates/{serial}", headers=users[caller]["headers"])
    expected = {"anonymous": 401, A: 200, U: 200, W: 403, F: 404}[caller]
    assert r.status_code == expected


def test_get_accepts_other_serial_spellings(client, users, make_cert):
    serial = make_cert("field")
    r = client.get(f"/api/certificates/00{serial.upper()}", headers=users[A]["headers"])
    assert r.status_code == 200 and r.json()["serial"] == serial


@pytest.mark.parametrize("bad", ["zzzz", "abc'--", "f" * 65])
def test_get_bad_or_unknown_serial_is_404(client, users, bad):
    assert client.get(f"/api/certificates/{bad}", headers=users[A]["headers"]).status_code == 404


# ---------- revoke ----------

@pytest.mark.parametrize("caller", CALLERS)
def test_revoke_permissions(client, users, make_cert, crl_dir, audit_spy, caller):
    serial = make_cert("field")
    r = client.post(f"/api/certificates/{serial}/revoke", json={"reason": "superseded"},
                    headers=users[caller]["headers"])
    expected = 401 if caller == "anonymous" else (200 if caller in REVOKE else 403)
    assert r.status_code == expected


def test_revoke_updates_row_crl_and_is_valid(client, users, make_cert, crl_dir, audit_spy, Session_):
    serial = make_cert("field")
    with Session_() as db:
        assert pki.is_valid(db, serial) is True

    r = client.post(f"/api/certificates/{serial}/revoke", json={"reason": "key_compromise"},
                    headers=users[A]["headers"])
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["status"] == "revoked"
    assert body["revocation_reason"] == "key_compromise"
    assert body["revoked_at"] is not None

    crl = x509.load_pem_x509_crl((crl_dir / pki.INTERMEDIATE_CRL).read_bytes())
    entry = crl.get_revoked_certificate_by_serial_number(int(serial, 16))
    assert entry is not None
    assert (crl_dir / pki.CRL_BUNDLE).read_bytes().count(b"BEGIN X509 CRL") == 2
    with Session_() as db:
        assert pki.is_valid(db, serial) is False
        row = db.scalar(select(Certificate).where(Certificate.serial == serial))
        assert row.revoked_by == users[A]["id"]

    assert audit_spy == [{"action": "certificate_revoke", "actor_id": users[A]["id"],
                          "target": f"certificate:{serial}",
                          "details": {"reason": "key_compromise", "user_id": users[F]["id"]}}]


def test_revoke_twice_is_409(client, users, make_cert, crl_dir, audit_spy):
    serial = make_cert("field")
    url = f"/api/certificates/{serial}/revoke"
    assert client.post(url, json={"reason": "superseded"}, headers=users[A]["headers"]).status_code == 200
    r = client.post(url, json={"reason": "superseded"}, headers=users[A]["headers"])
    assert r.status_code == 409 and r.json()["error"]["code"] == "INVALID_STATE"
    assert len(audit_spy) == 1


def test_revoke_unknown_is_404(client, users, crl_dir, audit_spy):
    r = client.post("/api/certificates/abcdef123/revoke", json={"reason": "superseded"},
                    headers=users[A]["headers"])
    assert r.status_code == 404
    assert audit_spy == []


@pytest.mark.parametrize("body", [{}, {"reason": "because"}, {"reason": "superseded", "status": "active"},
                                  {"reason": ""}])
def test_revoke_validation(client, users, make_cert, crl_dir, body):
    serial = make_cert("field")
    r = client.post(f"/api/certificates/{serial}/revoke", json=body, headers=users[A]["headers"])
    assert r.status_code == 422


def test_revoke_without_ca_is_503_and_changes_nothing(client, users, make_cert, tmp_path, monkeypatch,
                                                      audit_spy, Session_):
    from app.core.config import settings
    monkeypatch.setattr(settings, "pki_issuer_cert_path", str(tmp_path / "none.crt"))
    monkeypatch.setattr(settings, "pki_issuer_key_path", str(tmp_path / "none.key"))
    (tmp_path / "crl").mkdir()
    monkeypatch.setattr(settings, "pki_crl_dir", str(tmp_path / "crl"))
    serial = make_cert("field")
    r = client.post(f"/api/certificates/{serial}/revoke", json={"reason": "superseded"},
                    headers=users[A]["headers"])
    assert r.status_code == 503 and r.json()["error"]["code"] == "PKI_NOT_CONFIGURED"
    with Session_() as db:
        assert db.scalar(select(Certificate.status).where(Certificate.serial == serial)) == "active"
    assert audit_spy == []
    assert list((tmp_path / "crl").iterdir()) == []


def test_no_delete_route(client, users, make_cert):
    serial = make_cert("field")
    assert client.delete(f"/api/certificates/{serial}", headers=users[A]["headers"]).status_code == 405


# ---------- app.pki_admin ----------

@pytest.fixture
def admin_cli(engine, monkeypatch):
    monkeypatch.setattr(pki_admin, "SessionLocal", sessionmaker(bind=engine, autoflush=False))

    def run(args, stdin=b""):
        monkeypatch.setattr("sys.stdin", io.TextIOWrapper(io.BytesIO(stdin)))
        return pki_admin.main(args)
    return run


def test_cli_register_and_reject_duplicate(admin_cli, ca, crl_dir, audit_spy, Session_, capsys):
    cert, _ = ca.issue("cli-officer")
    assert admin_cli(["register", "--username", f"{PREFIX}-field"], h.pem(cert)) == 0
    serial = pki.serial_hex(cert.serial_number)
    with Session_() as db:
        assert pki.is_valid(db, serial) is True
    assert audit_spy[0]["action"] == "certificate_register"
    assert admin_cli(["register", "--username", f"{PREFIX}-field"], h.pem(cert)) == 1
    assert "already registered" in capsys.readouterr().out


def test_cli_register_refuses_private_key_and_unknown_user(admin_cli, ca, crl_dir, capsys):
    cert, key = ca.issue("cli-officer2")
    assert admin_cli(["register", "--username", f"{PREFIX}-field"], h.pem(cert) + h.key_pem(key)) == 1
    out = capsys.readouterr().out
    assert "private key" in out and "BEGIN" not in out
    assert admin_cli(["register", "--username", "nobody"], h.pem(cert)) == 1


def test_cli_refresh_crl_and_status(admin_cli, crl_dir):
    assert admin_cli(["refresh-crl"]) == 0
    assert (crl_dir / pki.INTERMEDIATE_CRL).is_file()
    assert admin_cli(["status"]) == 0


def test_service_has_no_delete():
    assert not any(name.startswith("delete") for name in dir(svc))
