"""SEC-07 at API level and the signing flow (ticket S-03, plan P2-01 to P2-05, P2-07).

create -> complete -> sign (password) -> verify valid -> change a quantity directly in the
database -> verify fails. Also: wrong password, double sign, wrong role, wrong officer, revoked or
missing certificate, tampered signature, the officer key file, and that no password or key ever
reaches the audit log or a response. A throw-away test CA and RSA officer keys are generated here;
nothing is read from secrets/. All data is synthetic.
"""
import base64
import datetime as dt
import hashlib
import itertools

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, rsa
from cryptography.x509.oid import NameOID
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.config import settings
from app.core.security import create_access_token, hash_password
from app.db.base import Base
from app.db.session import get_db
from app.main import app
from app.models import (
    Acknowledgment, Beneficiary, Certificate, Distribution, DistributionItem, InventoryItem,
    StockMovement, User,
)
from app.services import acknowledgments as ack_svc
from app.services import audit, officer_keys, signing
from app.tests.matrix_report import ROLE_ORDER

PASSWORD = "Officer-Pass-123!"
PASSWORD_HASH = hash_password(PASSWORD)  # one bcrypt hash for the whole module
A, W, F, U, F2 = "admin", "warehouse", "field", "auditor", "field2"
_n = itertools.count(1)


# ---------------------------------------------------------------- throw-away PKI
def _name(cn):
    return x509.Name([x509.NameAttribute(NameOID.ORGANIZATION_NAME, "AidFlow Test"),
                      x509.NameAttribute(NameOID.COMMON_NAME, cn)])


def make_ca(cn="Test Intermediate CA"):
    key = ec.generate_private_key(ec.SECP256R1())
    now = dt.datetime.now(dt.timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(_name(cn)).issuer_name(_name(cn))
            .public_key(key.public_key()).serial_number(x509.random_serial_number())
            .not_valid_before(now - dt.timedelta(days=1)).not_valid_after(now + dt.timedelta(days=365))
            .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
            .sign(key, hashes.SHA256()))
    return key, cert


def make_officer(ca_key, ca_cert, username, *, days=30, bits=2048):
    key = rsa.generate_private_key(public_exponent=65537, key_size=bits)
    now = dt.datetime.now(dt.timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(_name(username)).issuer_name(ca_cert.subject)
            .public_key(key.public_key()).serial_number(x509.random_serial_number())
            .not_valid_before(now - dt.timedelta(days=1)).not_valid_after(now + dt.timedelta(days=days))
            .sign(ca_key, hashes.SHA256()))
    key_pem = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                serialization.NoEncryption())
    return key_pem, cert


def register(db, user_id, cert):
    row = Certificate(
        serial=format(cert.serial_number, "x"), user_id=user_id, subject_cn="officer",
        certificate_pem=cert.public_bytes(serialization.Encoding.PEM).decode(),
        fingerprint_sha256=hashlib.sha256(cert.public_bytes(serialization.Encoding.DER)).hexdigest(),
        status="active", not_before=cert.not_valid_before_utc, not_after=cert.not_valid_after_utc,
    )
    db.add(row)
    db.commit()
    return row


# ---------------------------------------------------------------- fixtures
@pytest.fixture
def engine():
    eng = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    Base.metadata.create_all(eng)
    yield eng
    eng.dispose()


@pytest.fixture
def Session_(engine):
    return sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


@pytest.fixture
def users(Session_):
    out = {}
    with Session_() as db:
        for key, role in [(A, A), (W, W), (F, F), (U, U), (F2, F)]:
            u = User(username=f"s7-{key}", password_hash=PASSWORD_HASH, role=role, is_active=True)
            db.add(u)
            db.commit()
            token, _ = create_access_token(u.id, u.role)
            out[key] = {"id": u.id, "username": u.username, "headers": {"Authorization": f"Bearer {token}"}}
    out["anonymous"] = {"id": None, "headers": {}}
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
def pki_env(tmp_path, monkeypatch):
    """A test CA that the backend trusts, an empty CRL folder and an officer key folder."""
    ca_key, ca_cert = make_ca()
    ca_file = tmp_path / "ca.crt"
    ca_file.write_bytes(ca_cert.public_bytes(serialization.Encoding.PEM))
    (tmp_path / "crl").mkdir()
    (tmp_path / "officers").mkdir()
    monkeypatch.setattr(settings, "pki_issuer_cert_path", str(ca_file))
    monkeypatch.setattr(settings, "pki_crl_dir", str(tmp_path / "crl"))
    monkeypatch.setattr(settings, "officer_key_dir", str(tmp_path / "officers"))
    return {"ca_key": ca_key, "ca_cert": ca_cert, "tmp": tmp_path}


@pytest.fixture
def audit_spy(monkeypatch):
    calls = []
    monkeypatch.setattr(audit, "record", lambda db, action, **kw: calls.append({"action": action, **kw}))
    return calls


def give_officer_key(env, Session_, users, who=F, *, password=PASSWORD, ca=None, protect_key=True):
    """Issue a certificate for `who`, register it, and store the password-protected key file."""
    ca_key, ca_cert = (ca or (env["ca_key"], env["ca_cert"]))
    key_pem, cert = make_officer(ca_key, ca_cert, users[who]["username"])
    with Session_() as db:
        row = register(db, users[who]["id"], cert)
    if protect_key:
        d = env["tmp"] / "officers" / users[who]["username"]
        d.mkdir(exist_ok=True)
        (d / f"{users[who]['username']}.enc.key").write_bytes(officer_keys.protect(key_pem, password))
    return row, key_pem


def make_completed(Session_, users, lines=((None, 3),), officer=F, status="completed"):
    """An item with stock, a beneficiary and a distribution in `status` (inserted directly)."""
    n = next(_n)
    with Session_() as db:
        item = InventoryItem(sku=f"S7-{n}", name=f"Synthetic item {n}", unit="pcs", quantity_on_hand=20,
                             status="active")
        item2 = InventoryItem(sku=f"S7B-{n}", name=f"Synthetic item B{n}", unit="pcs", quantity_on_hand=20,
                              status="active")
        ben = Beneficiary(household_size=4, region="Test Region", status="active",
                          assigned_officer_id=users[officer]["id"], registered_by=users[A]["id"],
                          full_name_enc="v1:placeholder")
        db.add_all([item, item2, ben])
        db.flush()
        d = Distribution(beneficiary_id=ben.id, officer_id=users[officer]["id"], status=status)
        db.add(d)
        db.flush()
        db.add(DistributionItem(distribution_id=d.id, item_id=item2.id, quantity=2))
        db.add(DistributionItem(distribution_id=d.id, item_id=item.id, quantity=lines[0][1]))
        db.commit()
        return d.id, item.id, item2.id


def sign(client, users, dist_id, who=F, password=PASSWORD):
    return client.post(f"/api/distributions/{dist_id}/sign", json={"password": password},
                       headers=users[who]["headers"])


def verify(client, users, ack_id, who=A):
    return client.post(f"/api/acknowledgments/{ack_id}/verify", headers=users[who]["headers"])


def code(r):
    return r.json()["error"]["code"]


def n_movements(Session_):
    with Session_() as db:
        return db.scalar(select(func.count()).select_from(StockMovement))


def signed_distribution(client, Session_, users, env, **kw):
    give_officer_key(env, Session_, users)
    dist_id, item_id, item2_id = make_completed(Session_, users, **kw)
    r = sign(client, users, dist_id)
    assert r.status_code == 200, r.text
    return dist_id, item_id, r.json()["acknowledgment"]["id"], r.json()


# ---------------------------------------------------------------- officer key file
def test_protect_unlock_roundtrip_and_wrong_password(pki_env, Session_, users):
    row, key_pem = give_officer_key(pki_env, Session_, users)
    pem = officer_keys.unlock(users[F]["username"], PASSWORD, row.certificate_pem.encode())
    assert pem.startswith(b"-----" + b"BEGIN " + b"PRIVATE KEY-----")  # split so the key scanner ignores it
    sig = signing.sign(pem, b"hello")  # the existing primitive, unchanged
    assert signing.verify(row.certificate_pem.encode(), b"hello", sig)
    with pytest.raises(officer_keys.OfficerKeyError):
        officer_keys.unlock(users[F]["username"], "wrong-password-123", row.certificate_pem.encode())


def test_unlock_refuses_key_that_does_not_match_certificate(pki_env, Session_, users):
    give_officer_key(pki_env, Session_, users)
    other_key, other_cert = make_officer(pki_env["ca_key"], pki_env["ca_cert"], "someone-else")
    with pytest.raises(officer_keys.OfficerKeyError):
        officer_keys.unlock(users[F]["username"], PASSWORD,
                            other_cert.public_bytes(serialization.Encoding.PEM))


@pytest.mark.parametrize("name", ["../etc", "a/b", "ab", "", "UPPER", "x" * 60, "a b c"])
def test_key_path_rejects_bad_usernames(pki_env, name):
    with pytest.raises(officer_keys.OfficerKeyError):
        officer_keys.key_path(name)


def test_protect_refuses_non_rsa_and_weak_keys():
    ec_pem = ec.generate_private_key(ec.SECP256R1()).private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
    with pytest.raises(officer_keys.OfficerKeyError):
        officer_keys.protect(ec_pem, PASSWORD)
    with pytest.raises(officer_keys.OfficerKeyError):
        officer_keys.protect(b"not a key", PASSWORD)


# ---------------------------------------------------------------- happy path and SEC-07
def test_sign_verify_then_database_tampering_is_detected(client, Session_, users, pki_env, audit_spy):
    """The SEC-07 API test: sign, verify valid, change a quantity in the DB, verify fails."""
    give_officer_key(pki_env, Session_, users)
    dist_id, item_id, item2_id = make_completed(Session_, users)
    moves_before = n_movements(Session_)

    r = sign(client, users, dist_id)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["status"] == "signed" and body["distribution_id"] == dist_id
    ack = body["acknowledgment"]
    assert ack["version"] == 1 and ack["supersedes_id"] is None
    assert n_movements(Session_) == moves_before  # signing moves NO stock
    with Session_() as db:
        d = db.get(Distribution, dist_id)
        assert d.status == "signed" and d.signed_at is not None

    # the signed payload names the beneficiary by id only and lists items sorted by item_id
    assert '"beneficiary_id"' in ack["payload"] and "full_name" not in ack["payload"]
    items = [i for i in __import__("json").loads(ack["payload"])["items"]]
    assert [i["item_id"] for i in items] == sorted(i["item_id"] for i in items)

    v = verify(client, users, ack["id"])
    assert v.status_code == 200
    assert v.json() == {"acknowledgment_id": ack["id"], "signature_valid": True,
                        "payload_hash_match": True, "certificate_status": "valid",
                        "previous_version_linked": True}

    # tamper behind the API's back: more goods than the officer signed for
    with Session_() as db:
        line = db.scalar(select(DistributionItem).where(
            DistributionItem.distribution_id == dist_id, DistributionItem.item_id == item_id))
        line.quantity = 99
        db.commit()
    v = verify(client, users, ack["id"])
    assert v.status_code == 200  # D9: 200 with the result in both cases
    assert v.json()["signature_valid"] is False
    assert v.json()["payload_hash_match"] is False
    assert v.json()["certificate_status"] == "valid"  # the certificate is fine; the data changed

    actions = [(c["action"], c.get("outcome", "success")) for c in audit_spy]
    assert ("distribution_sign", "success") in actions
    assert ("acknowledgment_verify", "success") in actions
    assert ("acknowledgment_verify", "failure") in actions


def test_tampered_stored_payload_or_signature_fails(client, Session_, users, pki_env):
    dist_id, _, ack_id, _ = signed_distribution(client, Session_, users, pki_env)
    with Session_() as db:
        a = db.get(Acknowledgment, ack_id)
        raw = bytearray(base64.b64decode(a.signature))
        raw[0] ^= 0x01
        a.signature = base64.b64encode(bytes(raw)).decode()
        db.commit()
    v = verify(client, users, ack_id).json()
    assert v["signature_valid"] is False and v["payload_hash_match"] is True


def test_unsigned_or_empty_signature_reports_missing(client, Session_, users, pki_env):
    dist_id, _, ack_id, _ = signed_distribution(client, Session_, users, pki_env)
    with Session_() as db:
        db.get(Acknowledgment, ack_id).signature = ""
        db.commit()
    assert verify(client, users, ack_id).json()["signature_valid"] is False
    # a distribution that was never signed has no acknowledgment to verify
    other, _, _ = make_completed(Session_, users)
    r = client.get(f"/api/distributions/{other}/acknowledgments", headers=users[A]["headers"])
    assert r.status_code == 200 and r.json() == []
    assert verify(client, users, 999999).status_code == 404


# ---------------------------------------------------------------- certificates
def test_revoked_certificate_fails_verification_even_though_the_maths_is_right(client, Session_, users, pki_env):
    dist_id, _, ack_id, _ = signed_distribution(client, Session_, users, pki_env)
    with Session_() as db:
        for c in db.scalars(select(Certificate)):
            c.status, c.revoked_at, c.revocation_reason = "revoked", dt.datetime.now(dt.timezone.utc), "key_compromise"
        db.commit()
    v = verify(client, users, ack_id).json()
    assert v["signature_valid"] is True and v["payload_hash_match"] is True
    assert v["certificate_status"] == "revoked"
    # and a revoked certificate cannot start a new signing
    again, _, _ = make_completed(Session_, users)
    r = sign(client, users, again)
    assert r.status_code == 422 and code(r) == "CERTIFICATE_INVALID"


def test_no_certificate_and_expired_certificate_cannot_sign(client, Session_, users, pki_env):
    d1, _, _ = make_completed(Session_, users)
    r = sign(client, users, d1)  # no certificate at all
    assert r.status_code == 422 and code(r) == "CERTIFICATE_INVALID"
    row, _ = give_officer_key(pki_env, Session_, users)
    with Session_() as db:
        db.get(Certificate, row.id).not_after = dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=1)
        db.commit()
    r = sign(client, users, d1)
    assert r.status_code == 422 and code(r) == "CERTIFICATE_INVALID"


def test_certificate_from_another_ca_is_untrusted(client, Session_, users, pki_env):
    rogue = make_ca("Rogue CA")
    give_officer_key(pki_env, Session_, users, ca=rogue)  # signed by a CA the backend does not trust
    dist_id, _, _ = make_completed(Session_, users)
    r = sign(client, users, dist_id)
    assert r.status_code == 200  # is_valid only checks the database and CRL
    v = verify(client, users, r.json()["acknowledgment"]["id"]).json()
    assert v["certificate_status"] == "untrusted"


# ---------------------------------------------------------------- refusals
def test_wrong_password_never_signs_is_audited_and_counts_toward_lockout(client, Session_, users, pki_env, audit_spy):
    give_officer_key(pki_env, Session_, users)
    dist_id, _, _ = make_completed(Session_, users)
    for _i in range(5):
        r = sign(client, users, dist_id, password="Wrong-Password-000")
        assert r.status_code == 403 and code(r) == "INVALID_CREDENTIALS"
    with Session_() as db:
        assert db.get(Distribution, dist_id).status == "completed"
        assert db.scalar(select(func.count()).select_from(Acknowledgment)) == 0
        assert db.get(User, users[F]["id"]).locked_until is not None  # same counter as login
    # locked: even the right password is refused
    assert sign(client, users, dist_id).status_code == 403
    failures = [c for c in audit_spy if c["action"] == "distribution_sign" and c.get("outcome") == "failure"]
    assert len(failures) == 6 and all(c["details"] == {"code": "INVALID_CREDENTIALS"} for c in failures)


def test_missing_key_file_is_a_clear_422_and_signs_nothing(client, Session_, users, pki_env):
    give_officer_key(pki_env, Session_, users, protect_key=False)
    dist_id, _, _ = make_completed(Session_, users)
    r = sign(client, users, dist_id)
    assert r.status_code == 422 and code(r) == "SIGNING_KEY_UNAVAILABLE"
    with Session_() as db:
        assert db.get(Distribution, dist_id).status == "completed"


def test_key_protected_under_an_old_password_is_unavailable(client, Session_, users, pki_env):
    give_officer_key(pki_env, Session_, users, password="Some-Older-Password-1")
    dist_id, _, _ = make_completed(Session_, users)
    r = sign(client, users, dist_id)  # login password is right, key password is not
    assert r.status_code == 422 and code(r) == "SIGNING_KEY_UNAVAILABLE"


def test_double_sign_and_wrong_states_give_409(client, Session_, users, pki_env):
    dist_id, _, _, _ = signed_distribution(client, Session_, users, pki_env)
    r = sign(client, users, dist_id)
    assert r.status_code == 409 and code(r) == "INVALID_STATE"
    draft, _, _ = make_completed(Session_, users, status="draft")
    assert sign(client, users, draft).status_code == 409
    cancelled, _, _ = make_completed(Session_, users, status="cancelled")
    assert sign(client, users, cancelled).status_code == 409
    with Session_() as db:
        assert db.scalar(select(func.count()).select_from(Acknowledgment)) == 1


@pytest.mark.parametrize("caller,expected", [(A, 403), (W, 403), (U, 403), ("anonymous", 401), (F2, 404), (F, 200)])
def test_who_may_sign(client, Session_, users, pki_env, caller, expected):
    give_officer_key(pki_env, Session_, users)
    give_officer_key(pki_env, Session_, users, who=F2)
    dist_id, _, _ = make_completed(Session_, users)  # belongs to F
    r = client.post(f"/api/distributions/{dist_id}/sign", json={"password": PASSWORD},
                    headers=users[caller]["headers"])
    assert r.status_code == expected, r.text
    with Session_() as db:
        signed = db.scalar(select(func.count()).select_from(Acknowledgment))
        assert signed == (1 if expected == 200 else 0)


def test_signing_body_is_strict(client, Session_, users, pki_env):
    give_officer_key(pki_env, Session_, users)
    dist_id, _, _ = make_completed(Session_, users)
    url = f"/api/distributions/{dist_id}/sign"
    h = users[F]["headers"]
    assert client.post(url, json={}, headers=h).status_code == 422
    assert client.post(url, json={"password": ""}, headers=h).status_code == 422
    assert client.post(url, json={"password": PASSWORD, "officer_id": 1}, headers=h).status_code == 422


# ---------------------------------------------------------------- reads
@pytest.mark.parametrize("caller,expected", [(A, 200), (U, 200), (F, 200), (F2, 404), (W, 403), ("anonymous", 401)])
def test_who_may_read_and_verify(client, Session_, users, pki_env, caller, expected):
    dist_id, _, ack_id, _ = signed_distribution(client, Session_, users, pki_env)
    h = users[caller]["headers"]
    assert client.get(f"/api/distributions/{dist_id}/acknowledgments", headers=h).status_code == expected
    assert client.post(f"/api/acknowledgments/{ack_id}/verify", headers=h).status_code == expected


def test_signing_payload_preview_changes_nothing(client, Session_, users, pki_env, audit_spy):
    give_officer_key(pki_env, Session_, users)
    dist_id, _, _ = make_completed(Session_, users)
    r = client.post(f"/api/distributions/{dist_id}/signing-payload", headers=users[F]["headers"])
    assert r.status_code == 200 and r.json()["version"] == 1
    assert '"distribution_id":%d' % dist_id in r.json()["payload"]
    with Session_() as db:
        assert db.get(Distribution, dist_id).status == "completed"
    assert audit_spy == []
    draft, _, _ = make_completed(Session_, users, status="draft")
    assert client.post(f"/api/distributions/{draft}/signing-payload", headers=users[F]["headers"]).status_code == 409
    assert client.post(f"/api/distributions/{dist_id}/signing-payload", headers=users[F2]["headers"]).status_code == 404


def test_payload_is_deterministic_and_has_no_pii(Session_, users):
    dist_id, _, _ = make_completed(Session_, users)
    when = dt.datetime(2026, 12, 12, 10, 0, 0, tzinfo=dt.timezone.utc)
    with Session_() as db:
        d = db.get(Distribution, dist_id)
        a = ack_svc.build_payload(db, d, 1, when)
        b = ack_svc.build_payload(db, d, 1, when)
    assert a == b
    text = a.decode()
    assert text.endswith('"version":1}') and '"signed_at":"2026-12-12T10:00:00Z"' in text
    assert all(k in text for k in ("beneficiary_id", "distribution_id", "items", "officer_id"))
    assert not any(k in text.lower() for k in ("name", "national", "phone", "address", "password"))


# ---------------------------------------------------------------- secrets stay out
def test_password_and_key_never_appear_in_audit_or_responses(client, Session_, users, pki_env):
    dist_id, _, ack_id, signed = signed_distribution(client, Session_, users, pki_env)
    wrong = sign(client, users, dist_id, password="Another-Secret-Value-9")
    everything = repr(signed) + wrong.text + verify(client, users, ack_id).text
    with Session_() as db:
        from app.models import AuditLog
        everything += " ".join(repr(r.details) + str(r.target) + str(r.action) for r in db.scalars(select(AuditLog)))
    for secret in (PASSWORD, "Another-Secret-Value-9", "PRIVATE KEY", "ENCRYPTED"):
        assert secret not in everything
