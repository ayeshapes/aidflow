"""SEC-05: tampered ciphertext is rejected (Implementation Plan, section 7).

Objective: if anyone changes an encrypted beneficiary field in the database,
AidFlow refuses to show the record instead of returning wrong or partial data,
says so with one fixed error, never echoes the token or the plaintext, and
leaves a trace in the log and the audit chain.

Two levels:
  1. services/crypto.py on its own: every kind of change to a v1 token
     (nonce, ciphertext, tag, length, prefix, key, context) raises ValueError.
  2. The real API on an in-memory database: register a beneficiary, change
     one stored column with raw SQL, read it back as each role.

All names and numbers are synthetic. Design: documentation/cryptography.md.
"""
import base64
import logging

import pytest
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select, text
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.security import create_access_token
from app.db.base import Base
from app.db.session import get_db
from app.main import app
from app.models import AuditLog, User
from app.services import audit, crypto
from app.services.beneficiaries import ENCRYPTED_COLUMNS, context_for

PREFIX = "sec05"
A, F, U = "admin", "field", "auditor"
PII = sorted(ENCRYPTED_COLUMNS)  # address, full_name, national_id, phone
CTX = "beneficiaries.full_name"
NAME = "Synthetic Sec Five Person"

PERSON = {
    "full_name": NAME,
    "national_id": "00000-0000000-5",
    "phone": "+92 300 0000005",
    "address": "House 5, Synthetic Street, Test Town",
    "household_size": 4,
    "region": "Test Region SEC05",
}


def _blob(token: str) -> bytes:
    return base64.b64decode(token[3:])


def _token(blob: bytes) -> str:
    return "v1:" + base64.b64encode(blob).decode()


def _flip(token: str, position: int) -> str:
    blob = bytearray(_blob(token))
    blob[position] ^= 0x01
    return _token(bytes(blob))


# ======================================================================
# Level 1: the primitive. One flipped bit anywhere is enough.
# ======================================================================

def test_sec05_every_single_bit_flip_is_rejected():
    """Exhaustive: flip each of the 8 bits of every byte (nonce, ciphertext
    and tag) of a real token. GCM must reject all of them."""
    token = crypto.encrypt_field(NAME, context=CTX)
    blob = _blob(token)
    rejected = 0
    for i in range(len(blob)):
        for bit in range(8):
            bad = bytearray(blob)
            bad[i] ^= 1 << bit
            with pytest.raises(ValueError):
                crypto.decrypt_field(_token(bytes(bad)), context=CTX)
            rejected += 1
    assert rejected == len(blob) * 8 == (12 + len(NAME) + 16) * 8
    assert crypto.decrypt_field(token, context=CTX) == NAME  # the original still works


@pytest.mark.parametrize("region,position", [("nonce", 0), ("nonce", 11),
                                             ("ciphertext", 12), ("ciphertext", 12 + len(NAME) - 1),
                                             ("tag", -16), ("tag", -1)])
def test_sec05_each_part_of_the_token_is_protected(region, position):
    with pytest.raises(ValueError, match="failed authentication"):
        crypto.decrypt_field(_flip(crypto.encrypt_field(NAME, context=CTX), position), context=CTX)


def test_sec05_ciphertext_cannot_be_edited_to_a_chosen_value():
    """AES-GCM is a stream mode: XOR-ing the ciphertext changes the plaintext
    predictably. Without the tag check an attacker could turn one name into
    another of the same length. The tag check stops exactly that."""
    token = crypto.encrypt_field("Synthetic Name AAAA", context=CTX)
    blob = bytearray(_blob(token))
    delta = bytes(a ^ b for a, b in zip(b"Synthetic Name AAAA", b"Synthetic Name BBBB"))
    for i, d in enumerate(delta):
        blob[12 + i] ^= d
    with pytest.raises(ValueError):
        crypto.decrypt_field(_token(bytes(blob)), context=CTX)


def test_sec05_token_made_with_another_key_is_rejected():
    """A token built with a different 32-byte key in exactly our format."""
    nonce = b"\x00" * 12
    sealed = AESGCM(b"\x09" * 32).encrypt(nonce, NAME.encode(), CTX.encode())
    with pytest.raises(ValueError):
        crypto.decrypt_field(_token(nonce + sealed), context=CTX)


def test_sec05_tag_cannot_be_stripped_or_shortened():
    blob = _blob(crypto.encrypt_field(NAME, context=CTX))
    for cut in (1, 4, 8, 15, 16):
        with pytest.raises(ValueError):
            crypto.decrypt_field(_token(blob[:-cut]), context=CTX)


# ======================================================================
# Level 2: the API on a database whose rows we tamper with.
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
def users(Session_):
    out = {}
    with Session_() as db:
        for role in (A, F, U):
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
    yield TestClient(app, raise_server_exceptions=False)
    app.dependency_overrides.clear()


def register(client, users) -> int:
    """Through the API, exactly as a field officer would."""
    r = client.post("/api/beneficiaries", headers=users[F]["headers"], json=PERSON)
    assert r.status_code == 201, r.text
    return r.json()["id"]


def stored(engine, ben_id, column) -> str:
    with engine.connect() as conn:
        return conn.execute(text(f"SELECT {column} FROM beneficiaries WHERE id = :i"), {"i": ben_id}).scalar_one()


def overwrite(engine, ben_id, column, value) -> None:
    """The attacker: direct SQL access to the database, no key."""
    with engine.begin() as conn:
        conn.execute(text(f"UPDATE beneficiaries SET {column} = :v WHERE id = :i"), {"v": value, "i": ben_id})


def assert_refused(r, *secrets):
    assert r.status_code == 500, r.text
    assert r.json() == {"error": {"code": "DECRYPTION_FAILED",
                                  "message": "Stored beneficiary data failed its integrity check"}}
    for s in secrets:
        assert s not in r.text


@pytest.mark.parametrize("field", PII)
def test_sec05_one_flipped_bit_in_any_pii_column_is_refused(client, users, engine, field):
    ben_id = register(client, users)
    h = users[F]["headers"]
    assert client.get(f"/api/beneficiaries/{ben_id}", headers=h).json()[field] == PERSON[field]

    column = ENCRYPTED_COLUMNS[field]
    original = stored(engine, ben_id, column)
    tampered = _flip(original, 12)  # first ciphertext byte
    overwrite(engine, ben_id, column, tampered)

    r = client.get(f"/api/beneficiaries/{ben_id}", headers=h)
    # Not a garbled value, not the other fields: the whole record is refused.
    assert_refused(r, PERSON[field], tampered[3:], original[3:], NAME)

    # Putting the original token back makes the record readable again,
    # which shows that the refusal came from the change and nothing else.
    overwrite(engine, ben_id, column, original)
    assert client.get(f"/api/beneficiaries/{ben_id}", headers=h).json()[field] == PERSON[field]


@pytest.mark.parametrize("attack", [
    "plaintext",          # someone writes a clear value into the column
    "other_column",       # moves the phone token into full_name (AAD = column)
    "other_key",          # a valid-looking token made with another key
    "truncated",          # the tag cut off
    "not_base64",
])
def test_sec05_other_tampering_of_the_name_column_is_refused(client, users, engine, attack):
    ben_id = register(client, users)
    good = stored(engine, ben_id, "full_name_enc")
    nonce = b"\x01" * 12
    values = {
        "plaintext": "Synthetic Replaced Name",
        "other_column": stored(engine, ben_id, "phone_enc"),
        "other_key": _token(nonce + AESGCM(b"\x09" * 32).encrypt(
            nonce, b"Synthetic Replaced Name", context_for("full_name").encode())),
        "truncated": _token(_blob(good)[:-16]),
        "not_base64": "v1:%%%not-base64%%%",
    }
    overwrite(engine, ben_id, "full_name_enc", values[attack])
    r = client.get(f"/api/beneficiaries/{ben_id}", headers=users[F]["headers"])
    assert_refused(r, "Synthetic Replaced Name", PERSON["phone"], NAME)


def test_sec05_admin_masked_view_is_refused_too(client, users, engine):
    """The admin sees masked values, but masking happens after decryption, so
    a tampered row is refused for the admin as well."""
    ben_id = register(client, users)
    overwrite(engine, ben_id, "national_id_enc", _flip(stored(engine, ben_id, "national_id_enc"), -1))
    assert_refused(client.get(f"/api/beneficiaries/{ben_id}", headers=users[A]["headers"]))


def test_sec05_list_refuses_instead_of_skipping_the_bad_row(client, users, engine):
    ben_id = register(client, users)
    overwrite(engine, ben_id, "address_enc", _flip(stored(engine, ben_id, "address_enc"), 20))
    r = client.get("/api/beneficiaries", headers=users[F]["headers"], params={"region": PERSON["region"]})
    assert_refused(r, PERSON["address"])


def test_sec05_auditor_never_decrypts_so_is_not_affected(client, users, engine):
    """Least privilege (D7): the auditor's view has no PII and never calls
    decrypt, so a tampered row still answers 200 for the auditor, without PII."""
    ben_id = register(client, users)
    overwrite(engine, ben_id, "full_name_enc", _flip(stored(engine, ben_id, "full_name_enc"), 12))
    r = client.get(f"/api/beneficiaries/{ben_id}", headers=users[U]["headers"])
    assert r.status_code == 200
    assert not {"full_name", "national_id", "phone", "address"} & {k for k, v in r.json().items() if v}


def test_sec05_failure_is_logged_without_the_token(client, users, engine, caplog):
    ben_id = register(client, users)
    tampered = _flip(stored(engine, ben_id, "phone_enc"), 12)
    overwrite(engine, ben_id, "phone_enc", tampered)
    with caplog.at_level(logging.ERROR, logger="aidflow.beneficiaries"):
        client.get(f"/api/beneficiaries/{ben_id}", headers=users[F]["headers"])
    lines = [r.getMessage() for r in caplog.records if r.name == "aidflow.beneficiaries"]
    assert lines == [f"beneficiary {ben_id}: phone_enc failed decryption (integrity check)"]
    assert tampered[3:] not in caplog.text and PERSON["phone"] not in caplog.text


def test_sec05_failure_is_recorded_in_the_audit_chain(client, users, engine, Session_):
    """A real audit.record (no spy): the refused read leaves a failure row
    with ids and the error code only, and the chain still verifies."""
    ben_id = register(client, users)
    overwrite(engine, ben_id, "full_name_enc", _flip(stored(engine, ben_id, "full_name_enc"), 12))
    client.get(f"/api/beneficiaries/{ben_id}", headers=users[F]["headers"])
    with Session_() as db:
        row = db.scalars(select(AuditLog).where(AuditLog.target == f"beneficiary:{ben_id}")
                         .order_by(AuditLog.id.desc())).first()
        assert (row.action, row.outcome, row.actor_id) == ("beneficiary_view", "failure", users[F]["id"])
        assert row.details == {"error": "DECRYPTION_FAILED"}
        assert audit.verify_chain(db)["valid"] is True
