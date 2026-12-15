"""SEC-07: a modified signed distribution fails verification (Implementation
Plan, section 7).

Objective: once a field officer has signed the acknowledgment of a completed
distribution, any later change (to the signed payload, to the signature, to
the distribution rows it describes, or to which certificate it is checked
against) makes verification fail. The unchanged original keeps verifying.

What this tests: services/signing.py (RSA-PSS, SHA-256, canonical JSON), with
officer certificates from a throw-away test CA (pki_helpers). The
acknowledgment endpoints, the stored officer keys and the final payload field
list are ticket S-03, which is not built (it waits on D2/D3 and Q6). The
payload below is the one documentation/cryptography.md proposes; S-03 can
change its fields without changing these tests' logic.

All data is synthetic; every key is generated fresh and never written to the
repository.
"""
import base64
import hashlib
import inspect
import shutil
import subprocess
from datetime import datetime, timezone
from decimal import Decimal

import pytest
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, padding
from sqlalchemy import create_engine, select, text
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db.base import Base
from app.models import (
    Acknowledgment, Beneficiary, Certificate, Distribution, DistributionItem, InventoryItem, User,
)
from app.services import signing
from app.services.signing import canonical_json, sign, verify
from app.tests.pki_helpers import key_pem, make_ca, pem, rsa_key

COMPLETED_AT = datetime(2026, 12, 9, 10, 30, tzinfo=timezone.utc)


# ---------------------------------------------------------------- keys

@pytest.fixture(scope="module")
def ca():
    return make_ca()


@pytest.fixture(scope="module")
def officer_a(ca):
    cert, key = ca.issue("sec07-officer-a")
    return {"cert": cert, "cert_pem": pem(cert), "key_pem": key_pem(key)}


@pytest.fixture(scope="module")
def officer_b(ca):
    cert, key = ca.issue("sec07-officer-b")
    return {"cert": cert, "cert_pem": pem(cert), "key_pem": key_pem(key)}


def payload_dict(**over) -> dict:
    data = {
        "type": "aidflow.distribution_acknowledgment",
        "version": 1,
        "distribution_id": 41,
        "beneficiary_id": 7,
        "officer_id": 3,
        "completed_at": COMPLETED_AT.isoformat(),
        "items": [{"item_id": 2, "quantity": 5}, {"item_id": 9, "quantity": 1}],
    }
    data.update(over)
    return data


# ======================================================================
# The primitive: frozen interface, round trip, canonical bytes.
# ======================================================================

def test_signatures_are_frozen():
    assert list(inspect.signature(sign).parameters) == ["private_key_pem", "payload"]
    assert list(inspect.signature(verify).parameters) == ["certificate_pem", "payload", "signature"]


def test_sec07_unchanged_signed_payload_verifies(officer_a):
    payload = canonical_json(payload_dict())
    signature = sign(officer_a["key_pem"], payload)
    assert len(signature) == 256  # 2048-bit RSA
    assert verify(officer_a["cert_pem"], payload, signature) is True


def test_officer_key_size_from_the_ca_script_works(ca):
    """generate_certificates.sh issues RSA 3072 officer keys."""
    cert, key = ca.issue("sec07-officer-3072", key=rsa_key(3072))
    payload = canonical_json(payload_dict())
    signature = sign(key_pem(key), payload)
    assert len(signature) == 384 and verify(pem(cert), payload, signature) is True


def test_rsa_pss_is_randomised_but_both_signatures_verify(officer_a):
    payload = canonical_json(payload_dict())
    s1, s2 = sign(officer_a["key_pem"], payload), sign(officer_a["key_pem"], payload)
    assert s1 != s2  # random salt
    assert verify(officer_a["cert_pem"], payload, s1) and verify(officer_a["cert_pem"], payload, s2)


def test_canonical_json_ignores_key_order_and_whitespace():
    a = payload_dict()
    b = dict(reversed(list(payload_dict().items())))
    assert canonical_json(a) == canonical_json(b)
    assert b" " not in canonical_json(a).replace(b"aidflow.distribution_acknowledgment", b"")
    assert canonical_json({"name": "طب"}) == '{"name":"طب"}'.encode("utf-8")
    assert canonical_json({"amount": Decimal("10.50")}) == b'{"amount":"10.50"}'


@pytest.mark.parametrize("bad", [{"q": 1.5}, {"q": [0.1]}, {1: "int key"}, {"q": float("nan")}, {"q": object()}])
def test_canonical_json_refuses_ambiguous_values(bad):
    with pytest.raises(TypeError):
        canonical_json(bad)


# ======================================================================
# SEC-07: every modification fails.
# ======================================================================

MODIFICATIONS = {
    "quantity raised": {"items": [{"item_id": 2, "quantity": 50}, {"item_id": 9, "quantity": 1}]},
    "item swapped": {"items": [{"item_id": 3, "quantity": 5}, {"item_id": 9, "quantity": 1}]},
    "line added": {"items": [{"item_id": 2, "quantity": 5}, {"item_id": 9, "quantity": 1},
                             {"item_id": 11, "quantity": 1}]},
    "line removed": {"items": [{"item_id": 2, "quantity": 5}]},
    "other beneficiary": {"beneficiary_id": 8},
    "other officer": {"officer_id": 4},
    "other distribution": {"distribution_id": 42},
    "date moved": {"completed_at": "2026-12-08T10:30:00+00:00"},
    "version bumped": {"version": 2},
}


@pytest.mark.parametrize("change", list(MODIFICATIONS))
def test_sec07_modified_payload_fails(officer_a, change):
    signature = sign(officer_a["key_pem"], canonical_json(payload_dict()))
    modified = canonical_json(payload_dict(**MODIFICATIONS[change]))
    assert verify(officer_a["cert_pem"], modified, signature) is False


def test_sec07_any_single_flipped_payload_byte_fails(officer_a):
    payload = canonical_json(payload_dict())
    signature = sign(officer_a["key_pem"], payload)
    for i in range(len(payload)):
        bad = bytearray(payload)
        bad[i] ^= 0x01
        assert verify(officer_a["cert_pem"], bytes(bad), signature) is False, i
    assert verify(officer_a["cert_pem"], payload + b" ", signature) is False
    assert verify(officer_a["cert_pem"], payload[:-1], signature) is False


def test_sec07_modified_signature_fails(officer_a):
    payload = canonical_json(payload_dict())
    signature = sign(officer_a["key_pem"], payload)
    for i in (0, 1, 127, 128, 254, 255):
        bad = bytearray(signature)
        bad[i] ^= 0x80
        assert verify(officer_a["cert_pem"], payload, bytes(bad)) is False, i
    for bad in (signature[:-1], signature + b"\x00", b"", b"\x00" * 256):
        assert verify(officer_a["cert_pem"], payload, bad) is False


def test_sec07_signature_by_another_officer_fails(officer_a, officer_b):
    """Officer B signs; checking against officer A's certificate fails, and
    B's signature verifies only with B's certificate."""
    payload = canonical_json(payload_dict())
    by_b = sign(officer_b["key_pem"], payload)
    assert verify(officer_a["cert_pem"], payload, by_b) is False
    assert verify(officer_b["cert_pem"], payload, by_b) is True


def test_sec07_correction_needs_its_own_signature(officer_a):
    """A correction is a new version with a new signature (D13); version 1's
    signature never covers version 2."""
    v1 = canonical_json(payload_dict())
    v2 = canonical_json(payload_dict(version=2, items=[{"item_id": 2, "quantity": 4},
                                                       {"item_id": 9, "quantity": 1}]))
    sig_v1 = sign(officer_a["key_pem"], v1)
    assert verify(officer_a["cert_pem"], v2, sig_v1) is False
    assert verify(officer_a["cert_pem"], v2, sign(officer_a["key_pem"], v2)) is True
    assert verify(officer_a["cert_pem"], v1, sig_v1) is True  # the original stays valid


def test_sec07_pkcs1v15_signature_with_the_right_key_fails(officer_a):
    """Algorithm pinning: verify accepts RSA-PSS only, not a PKCS#1 v1.5
    signature made with the very same key."""
    payload = canonical_json(payload_dict())
    key = serialization.load_pem_private_key(officer_a["key_pem"], password=None)
    v15 = key.sign(payload, padding.PKCS1v15(), hashes.SHA256())
    assert verify(officer_a["cert_pem"], payload, v15) is False


@pytest.mark.parametrize("cert", [b"", b"not a certificate", b"-----BEGIN CERTIFICATE-----\nAAAA\n-----END CERTIFICATE-----\n"])
def test_verify_never_raises_on_a_bad_certificate(officer_a, cert):
    payload = canonical_json(payload_dict())
    assert verify(cert, payload, sign(officer_a["key_pem"], payload)) is False


def test_verify_rejects_non_rsa_and_non_bytes(ca, officer_a):
    payload = canonical_json(payload_dict())
    signature = sign(officer_a["key_pem"], payload)
    ec_cert, _ = ca.issue("sec07-ec", key=ec.generate_private_key(ec.SECP256R1()))
    assert verify(pem(ec_cert), payload, signature) is False
    assert verify(officer_a["cert_pem"], payload.decode(), signature) is False  # type: ignore[arg-type]
    assert verify(officer_a["cert_pem"], payload, base64.b64encode(signature).decode()) is False  # type: ignore[arg-type]


def test_sign_refuses_unusable_keys(officer_a):
    payload = canonical_json(payload_dict())
    weak = key_pem(rsa_key(1024))
    ec_key = key_pem(ec.generate_private_key(ec.SECP256R1()))
    locked = serialization.load_pem_private_key(officer_a["key_pem"], password=None).private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
        serialization.BestAvailableEncryption(b"synthetic-test-passphrase"))
    for bad, message in [(weak, "at least 2048"), (ec_key, "must be RSA"),
                         (locked, "encrypted"), (b"garbage", "usable"), (officer_a["cert_pem"], "usable")]:
        with pytest.raises(ValueError, match=message):
            sign(bad, payload)
    with pytest.raises(TypeError):
        sign(officer_a["key_pem"], payload.decode())  # type: ignore[arg-type]


@pytest.mark.skipif(shutil.which("openssl") is None, reason="openssl not installed")
def test_sec07_openssl_agrees(officer_a, tmp_path):
    """Independent check for the live demo: openssl verifies the original and
    rejects the modified payload with the same signature."""
    payload = canonical_json(payload_dict())
    (tmp_path / "officer.crt").write_bytes(officer_a["cert_pem"])
    pub = subprocess.run(["openssl", "x509", "-in", str(tmp_path / "officer.crt"), "-pubkey", "-noout"],
                         capture_output=True, check=True).stdout
    (tmp_path / "officer_pub.pem").write_bytes(pub)
    (tmp_path / "ack.json").write_bytes(payload)
    (tmp_path / "ack.sig").write_bytes(sign(officer_a["key_pem"], payload))
    (tmp_path / "ack_modified.json").write_bytes(canonical_json(payload_dict(**MODIFICATIONS["quantity raised"])))

    def openssl_verify(name):
        return subprocess.run(
            ["openssl", "dgst", "-sha256", "-sigopt", "rsa_padding_mode:pss", "-sigopt", "rsa_pss_saltlen:32",
             "-verify", str(tmp_path / "officer_pub.pem"), "-signature", str(tmp_path / "ack.sig"),
             str(tmp_path / name)], capture_output=True, text=True)

    good, bad = openssl_verify("ack.json"), openssl_verify("ack_modified.json")
    assert good.returncode == 0 and "Verified OK" in good.stdout
    assert bad.returncode != 0 and "Verification failure" in (bad.stdout + bad.stderr)


# ======================================================================
# SEC-07 against stored rows: a signed distribution modified in the database.
# ======================================================================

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
def world(Session_, officer_a, officer_b):
    """Two field officers with certificate rows, an admin, two stock items."""
    out = {}
    with Session_() as db:
        admin = User(username="sec07-admin", password_hash="not-used", role="admin", is_active=True)
        db.add(admin)
        for key, officer in (("a", officer_a), ("b", officer_b)):
            user = User(username=f"sec07-field-{key}", password_hash="not-used", role="field", is_active=True)
            db.add(user)
            db.flush()
            c = officer["cert"]
            cert = Certificate(
                serial=format(c.serial_number, "x"), user_id=user.id,
                subject_cn=f"sec07-officer-{key}", certificate_pem=officer["cert_pem"].decode(),
                fingerprint_sha256=c.fingerprint(hashes.SHA256()).hex(), status="active",
                not_before=c.not_valid_before_utc, not_after=c.not_valid_after_utc)
            db.add(cert)
            db.flush()
            out[key] = {"user_id": user.id, "cert_id": cert.id, **officer}
        items = [InventoryItem(sku=f"SEC07-{n}", name=f"Synthetic item {n}", unit="pcs",
                               quantity_on_hand=100, status="active") for n in (1, 2)]
        db.add_all(items)
        db.commit()
        out["admin_id"] = admin.id
        out["items"] = [i.id for i in items]
    return out


def completed_distribution(Session_, world, officer="a") -> int:
    with Session_() as db:
        ben = Beneficiary(household_size=3, region="Test Region", status="active",
                          assigned_officer_id=world[officer]["user_id"],
                          registered_by=world["admin_id"], full_name_enc="v1:placeholder")
        db.add(ben)
        db.flush()
        d = Distribution(beneficiary_id=ben.id, officer_id=world[officer]["user_id"],
                         status="completed", completed_at=COMPLETED_AT)
        db.add(d)
        db.flush()
        for item_id, qty in zip(world["items"], (5, 1)):
            db.add(DistributionItem(distribution_id=d.id, item_id=item_id, quantity=qty))
        db.commit()
        return d.id


def payload_from_db(db, distribution_id: int, version: int = 1) -> bytes:
    d = db.get(Distribution, distribution_id)
    lines = db.scalars(select(DistributionItem).where(DistributionItem.distribution_id == d.id)
                       .order_by(DistributionItem.item_id))
    completed = d.completed_at if d.completed_at.tzinfo else d.completed_at.replace(tzinfo=timezone.utc)
    return canonical_json({
        "type": "aidflow.distribution_acknowledgment", "version": version,
        "distribution_id": d.id, "beneficiary_id": d.beneficiary_id, "officer_id": d.officer_id,
        "completed_at": completed.isoformat(),
        "items": [{"item_id": li.item_id, "quantity": li.quantity} for li in lines],
    })


def sign_and_store(Session_, world, distribution_id, officer="a") -> int:
    """What S-03 will do: sign the canonical payload, store an append-only row."""
    with Session_() as db:
        payload = payload_from_db(db, distribution_id)
        ack = Acknowledgment(
            distribution_id=distribution_id, version=1, payload=payload.decode("utf-8"),
            payload_sha256=hashlib.sha256(payload).hexdigest(),
            signature=base64.b64encode(sign(world[officer]["key_pem"], payload)).decode(),
            certificate_id=world[officer]["cert_id"], signed_by=world[officer]["user_id"],
            signed_at=datetime.now(timezone.utc))
        db.add(ack)
        db.get(Distribution, distribution_id).status = "signed"
        db.commit()
        return ack.id


def check(Session_, ack_id) -> dict:
    """The three checks a verifier (S-03 / auditor) runs on a stored row."""
    with Session_() as db:
        ack = db.get(Acknowledgment, ack_id)
        cert = db.get(Certificate, ack.certificate_id)
        payload = ack.payload.encode("utf-8")
        return {
            "signature": verify(cert.certificate_pem.encode(), payload, base64.b64decode(ack.signature)),
            "hash": hashlib.sha256(payload).hexdigest() == ack.payload_sha256,
            "matches_rows": payload == payload_from_db(db, ack.distribution_id, ack.version),
            "signer_owns_cert": cert.user_id == ack.signed_by,
        }


ALL_OK = {"signature": True, "hash": True, "matches_rows": True, "signer_owns_cert": True}


def test_sec07_stored_signed_distribution_verifies(Session_, world):
    ack_id = sign_and_store(Session_, world, completed_distribution(Session_, world))
    assert check(Session_, ack_id) == ALL_OK


def test_sec07_changed_distribution_line_no_longer_matches(Session_, world, engine):
    dist = completed_distribution(Session_, world)
    ack_id = sign_and_store(Session_, world, dist)
    with engine.begin() as conn:
        conn.execute(text("UPDATE distribution_items SET quantity = 50 WHERE distribution_id = :d AND item_id = :i"),
                     {"d": dist, "i": world["items"][0]})
    result = check(Session_, ack_id)
    assert result["matches_rows"] is False
    # The stored acknowledgment itself is untouched, so its signature is still
    # valid: it proves what was really signed (5, not 50).
    assert result["signature"] is True and b'"quantity":5' in _payload(Session_, ack_id)


def test_sec07_changed_beneficiary_on_the_distribution_no_longer_matches(Session_, world, engine):
    dist = completed_distribution(Session_, world)
    other = completed_distribution(Session_, world)
    ack_id = sign_and_store(Session_, world, dist)
    with engine.begin() as conn:
        conn.execute(text("UPDATE distributions SET beneficiary_id = "
                          "(SELECT beneficiary_id FROM distributions WHERE id = :o) WHERE id = :d"),
                     {"o": other, "d": dist})
    assert check(Session_, ack_id)["matches_rows"] is False


def test_sec07_edited_stored_payload_fails_signature_and_hash(Session_, world, engine):
    ack_id = sign_and_store(Session_, world, completed_distribution(Session_, world))
    with engine.begin() as conn:
        conn.execute(text("UPDATE acknowledgments SET payload = REPLACE(payload, :old, :new) WHERE id = :i"),
                     {"old": '"quantity":5', "new": '"quantity":50', "i": ack_id})
    result = check(Session_, ack_id)
    assert b'"quantity":50' in _payload(Session_, ack_id)  # the edit really happened
    assert result["signature"] is False and result["hash"] is False


def test_sec07_edited_payload_with_recomputed_hash_still_fails(Session_, world, engine):
    """The SHA-256 column is only a quick check; an attacker can recompute it.
    The signature is what they cannot recompute without the officer's key."""
    ack_id = sign_and_store(Session_, world, completed_distribution(Session_, world))
    forged = _payload(Session_, ack_id).replace(b'"quantity":5', b'"quantity":50')
    with engine.begin() as conn:
        conn.execute(text("UPDATE acknowledgments SET payload = :p, payload_sha256 = :h WHERE id = :i"),
                     {"p": forged.decode(), "h": hashlib.sha256(forged).hexdigest(), "i": ack_id})
    result = check(Session_, ack_id)
    assert result["hash"] is True and result["signature"] is False


def test_sec07_replaced_signature_fails(Session_, world, engine):
    """Officer B's signature over the same payload pasted into A's row."""
    dist = completed_distribution(Session_, world)
    ack_id = sign_and_store(Session_, world, dist)
    sig_b = base64.b64encode(sign(world["b"]["key_pem"], _payload(Session_, ack_id))).decode()
    with engine.begin() as conn:
        conn.execute(text("UPDATE acknowledgments SET signature = :s WHERE id = :i"), {"s": sig_b, "i": ack_id})
    assert check(Session_, ack_id)["signature"] is False


def test_sec07_swapping_signature_and_certificate_is_caught_by_ownership(Session_, world, engine):
    """If an attacker replaces both the signature and the certificate_id with
    officer B's, the signature is valid, but the certificate no longer belongs
    to the officer recorded as signer (signed_by), so the check fails."""
    ack_id = sign_and_store(Session_, world, completed_distribution(Session_, world))
    sig_b = base64.b64encode(sign(world["b"]["key_pem"], _payload(Session_, ack_id))).decode()
    with engine.begin() as conn:
        conn.execute(text("UPDATE acknowledgments SET signature = :s, certificate_id = :c WHERE id = :i"),
                     {"s": sig_b, "c": world["b"]["cert_id"], "i": ack_id})
    result = check(Session_, ack_id)
    assert result["signature"] is True and result["signer_owns_cert"] is False


def _payload(Session_, ack_id) -> bytes:
    with Session_() as db:
        return db.get(Acknowledgment, ack_id).payload.encode("utf-8")


def test_module_has_no_database_or_key_storage():
    """Scope guard: signing.py is primitives only; S-03 owns storage and access."""
    source = inspect.getsource(signing)
    for forbidden in ("sqlalchemy", "Session", "settings", "open("):
        assert forbidden not in source, forbidden
