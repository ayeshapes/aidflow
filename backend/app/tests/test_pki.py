"""services/pki.py: is_valid (W-03), CRL generation (D14), certificate parsing.

A fresh throw-away CA is generated per test (pki_helpers.make_ca); settings are
pointed at tmp_path, never at /run/pki.
"""
from datetime import timedelta
from typing import get_args

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db.base import Base
from app.models import Certificate, User
from app.schemas.certificate import RevocationReason
from app.services import pki
from app.tests import pki_helpers as h


@pytest.fixture
def db():
    eng = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    Base.metadata.create_all(eng)
    with sessionmaker(bind=eng, autoflush=False, expire_on_commit=False)() as s:
        s.add(User(username="pki-officer", password_hash="x", role="field", is_active=True))
        s.commit()
        yield s
    eng.dispose()


@pytest.fixture
def ca():
    return h.make_ca()


@pytest.fixture
def crl_dir(ca, tmp_path, monkeypatch):
    return h.install(ca, tmp_path, monkeypatch)


def _store(db, cert, *, status="active", reason=None) -> Certificate:
    row = Certificate(
        serial=pki.serial_hex(cert.serial_number), user_id=1,
        subject_cn="x", certificate_pem=h.pem(cert).decode(),
        fingerprint_sha256=cert.fingerprint(hashes.SHA256()).hex(),
        status=status, not_before=cert.not_valid_before_utc, not_after=cert.not_valid_after_utc,
        revoked_at=h.NOW if status == "revoked" else None,
        revocation_reason=reason if status == "revoked" else None,
    )
    db.add(row)
    db.commit()
    return row


# ---------------------------------------------------------------- normalize_serial
@pytest.mark.parametrize("raw,expected", [
    ("1a2b", "1a2b"), ("1A2B", "1a2b"), ("001a2b", "1a2b"), ("00:1A:2B", "1a2b"), (" 1a ", "1a"),
    ("0", "0"),
])
def test_normalize_serial_accepts_hex_forms(raw, expected):
    assert pki.normalize_serial(raw) == expected


@pytest.mark.parametrize("raw", ["", "xyz", "12 34", "-1", "1" * 65, "1a2b'; DROP", None, 12])
def test_normalize_serial_rejects_junk(raw):
    assert pki.normalize_serial(raw) is None


# ---------------------------------------------------------------- is_valid (DB only)
def test_active_certificate_is_valid(db, ca, crl_dir):
    cert, _ = ca.issue("officer1")
    row = _store(db, cert)
    assert pki.is_valid(db, row.serial) is True
    assert pki.is_valid(db, row.serial.upper()) is True   # same serial, other spelling


def test_unknown_or_malformed_serial_is_not_valid(db):
    assert pki.is_valid(db, "abcdef") is False
    assert pki.is_valid(db, "not-hex") is False
    assert pki.is_valid(db, "") is False


def test_revoked_in_database_is_not_valid(db, ca):
    cert, _ = ca.issue("officer1")
    row = _store(db, cert, status="revoked", reason="key_compromise")
    assert pki.is_valid(db, row.serial) is False


def test_expired_is_not_valid(db, ca, crl_dir):
    cert, _ = ca.issue("officer1", days=(-30, -1))
    row = Certificate(serial=pki.serial_hex(cert.serial_number), user_id=1, subject_cn="x",
                      certificate_pem="x", fingerprint_sha256="a" * 64, status="active",
                      not_before=cert.not_valid_before_utc, not_after=cert.not_valid_after_utc)
    db.add(row)
    db.commit()
    assert pki.is_valid(db, row.serial) is False


def test_not_yet_valid_is_not_valid(db, ca, crl_dir):
    cert, _ = ca.issue("officer1", days=(2, 30))
    row = Certificate(serial=pki.serial_hex(cert.serial_number), user_id=1, subject_cn="x",
                      certificate_pem="x", fingerprint_sha256="b" * 64, status="active",
                      not_before=cert.not_valid_before_utc, not_after=cert.not_valid_after_utc)
    db.add(row)
    db.commit()
    assert pki.is_valid(db, row.serial) is False


def test_no_crl_file_means_database_decides(db, ca, tmp_path, monkeypatch):
    from app.core.config import settings
    monkeypatch.setattr(settings, "pki_crl_dir", str(tmp_path / "nowhere"))
    cert, _ = ca.issue("officer1")
    row = _store(db, cert)
    assert pki.is_valid(db, row.serial) is True


# ---------------------------------------------------------------- is_valid (CRL)
def test_serial_listed_in_crl_is_not_valid_even_if_database_says_active(db, ca, crl_dir):
    cert, _ = ca.issue("officer1")
    row = _store(db, cert)
    (crl_dir / pki.INTERMEDIATE_CRL).write_bytes(
        h.crl_pem(ca.int_key, ca.intermediate.subject, [cert.serial_number]))
    assert pki.is_valid(db, row.serial) is False


def test_crl_not_listing_serial_keeps_it_valid(db, ca, crl_dir):
    cert, _ = ca.issue("officer1")
    row = _store(db, cert)
    (crl_dir / pki.INTERMEDIATE_CRL).write_bytes(h.crl_pem(ca.int_key, ca.intermediate.subject, [12345]))
    assert pki.is_valid(db, row.serial) is True


def test_crl_signed_by_another_key_fails_closed(db, ca, crl_dir):
    cert, _ = ca.issue("officer1")
    row = _store(db, cert)
    forged = h.crl_pem(ec.generate_private_key(ec.SECP256R1()), ca.intermediate.subject)
    (crl_dir / pki.INTERMEDIATE_CRL).write_bytes(forged)
    assert pki.is_valid(db, row.serial) is False


def test_expired_crl_fails_closed(db, ca, crl_dir):
    cert, _ = ca.issue("officer1")
    row = _store(db, cert)
    (crl_dir / pki.INTERMEDIATE_CRL).write_bytes(
        h.crl_pem(ca.int_key, ca.intermediate.subject, next_update_days=-1))
    assert pki.is_valid(db, row.serial) is False


def test_garbage_crl_fails_closed(db, ca, crl_dir):
    cert, _ = ca.issue("officer1")
    row = _store(db, cert)
    (crl_dir / pki.INTERMEDIATE_CRL).write_text("-----BEGIN X509 CRL-----\nnope\n-----END X509 CRL-----\n")
    assert pki.is_valid(db, row.serial) is False


# ---------------------------------------------------------------- CRL generation
def test_regenerated_crl_lists_revoked_serials_with_reason(db, ca, crl_dir):
    active, _ = ca.issue("a")
    gone, _ = ca.issue("b")
    old, _ = ca.issue("c")
    _store(db, active)
    _store(db, gone, status="revoked", reason="key_compromise")
    _store(db, old, status="revoked", reason="unspecified")
    (crl_dir / pki.ROOT_CRL).write_bytes(h.root_crl_pem(ca))

    pki.regenerate_crl(db)

    crl = x509.load_pem_x509_crl((crl_dir / pki.INTERMEDIATE_CRL).read_bytes())
    assert crl.is_signature_valid(ca.int_key.public_key())
    assert crl.issuer == ca.intermediate.subject
    assert crl.get_revoked_certificate_by_serial_number(active.serial_number) is None
    entry = crl.get_revoked_certificate_by_serial_number(gone.serial_number)
    assert entry.extensions.get_extension_for_class(x509.CRLReason).value.reason == x509.ReasonFlags.key_compromise
    unspecified = crl.get_revoked_certificate_by_serial_number(old.serial_number)
    assert len(unspecified.extensions) == 0      # RFC 5280: omit the reason for "unspecified"
    assert crl.next_update_utc - crl.last_update_utc > timedelta(days=29)
    # nginx bundle = intermediate CRL + root CRL
    bundle = (crl_dir / pki.CRL_BUNDLE).read_bytes()
    assert bundle.count(b"BEGIN X509 CRL") == 2
    assert not list(crl_dir.glob(".*.tmp"))       # no temp files left behind


def test_crl_number_increases(db, ca, crl_dir):
    def number():
        crl = x509.load_pem_x509_crl((crl_dir / pki.INTERMEDIATE_CRL).read_bytes())
        return crl.extensions.get_extension_for_class(x509.CRLNumber).value.crl_number
    pki.regenerate_crl(db)
    first = number()
    pki.regenerate_crl(db)
    assert number() == first + 1


def test_prepare_crl_without_ca_raises(db, tmp_path, monkeypatch):
    from app.core.config import settings
    (tmp_path / "crl").mkdir()
    monkeypatch.setattr(settings, "pki_crl_dir", str(tmp_path / "crl"))
    monkeypatch.setattr(settings, "pki_issuer_cert_path", str(tmp_path / "missing.crt"))
    with pytest.raises(pki.PkiNotConfigured):
        pki.prepare_crl(db)


def test_reason_allow_list_matches_schema():
    assert set(get_args(RevocationReason)) == set(pki.REVOCATION_REASONS)


# ---------------------------------------------------------------- parse_client_certificate
def test_parse_good_officer_certificate(ca, crl_dir):
    cert, _ = ca.issue("officer1")
    p = pki.parse_client_certificate(h.pem(cert))
    assert p.serial == format(cert.serial_number, "x")
    assert p.subject_cn == "officer1"
    assert len(p.fingerprint_sha256) == 64
    assert "PRIVATE" not in p.certificate_pem


def test_parse_refuses_private_key_without_echoing_it(ca, crl_dir):
    cert, key = ca.issue("officer1")
    with pytest.raises(pki.CertificateRejected) as exc:
        pki.parse_client_certificate(h.pem(cert) + h.key_pem(key))
    assert "BEGIN" not in str(exc.value)


@pytest.mark.parametrize("case", ["other_ca", "root_signed", "ca_cert", "server_cert", "ec_key", "expired", "junk"])
def test_parse_rejects(case, ca, crl_dir):
    other = h.make_ca()
    if case == "other_ca":
        cert, _ = other.issue("x")
    elif case == "root_signed":          # issued by the ROOT, not the intermediate
        cert, _ = ca.issue("x", signer=ca.root_key, issuer_cert=ca.root)
    elif case == "ca_cert":
        cert, _ = ca.issue("x", ca=True)
    elif case == "server_cert":
        cert, _ = ca.issue("x", client=False)
    elif case == "ec_key":
        cert, _ = ca.issue("x", key=ec.generate_private_key(ec.SECP256R1()))
    elif case == "expired":
        cert, _ = ca.issue("x", days=(-30, -1))
    if case == "junk":
        data = b"hello"
    else:
        data = h.pem(cert)
    with pytest.raises(pki.CertificateRejected):
        pki.parse_client_certificate(data)
