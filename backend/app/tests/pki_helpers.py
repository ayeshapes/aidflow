"""Throw-away test CA (root + intermediate) built in memory with `cryptography`.

Used by test_pki.py and test_certificates.py. Nothing here is a real key: every
key is generated fresh per test module and only ever lives in tmp_path.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, rsa
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

NOW = datetime.now(timezone.utc)


def _name(cn: str, ou: str | None = None) -> x509.Name:
    attrs = [x509.NameAttribute(NameOID.ORGANIZATION_NAME, "AidFlow TEST")]
    if ou:
        attrs.append(x509.NameAttribute(NameOID.ORGANIZATIONAL_UNIT_NAME, ou))
    attrs.append(x509.NameAttribute(NameOID.COMMON_NAME, cn))
    return x509.Name(attrs)


def rsa_key(bits: int = 2048):
    return rsa.generate_private_key(public_exponent=65537, key_size=bits)


def _ca_cert(subject, issuer, pub, signer, *, pathlen):
    return (
        x509.CertificateBuilder()
        .subject_name(subject).issuer_name(issuer).public_key(pub)
        .serial_number(x509.random_serial_number())
        .not_valid_before(NOW - timedelta(days=1)).not_valid_after(NOW + timedelta(days=365))
        .add_extension(x509.BasicConstraints(ca=True, path_length=pathlen), critical=True)
        .add_extension(x509.KeyUsage(False, False, False, False, False, True, True, False, False), critical=True)
        .add_extension(x509.SubjectKeyIdentifier.from_public_key(pub), critical=False)
        .sign(signer, hashes.SHA256())
    )


@dataclass
class LabCA:
    root_key: object
    root: x509.Certificate
    int_key: object
    intermediate: x509.Certificate

    def issue(self, cn: str, *, key=None, client=True, ca=False, days=(-1, 30),
              signer=None, issuer_cert=None) -> tuple[x509.Certificate, object]:
        key = key or rsa_key()
        signer = signer or self.int_key
        issuer_cert = issuer_cert or self.intermediate
        b = (
            x509.CertificateBuilder()
            .subject_name(_name(cn, "Field Officers")).issuer_name(issuer_cert.subject)
            .public_key(key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(NOW + timedelta(days=days[0]))
            .not_valid_after(NOW + timedelta(days=days[1]))
            .add_extension(x509.BasicConstraints(ca=ca, path_length=None), critical=True)
        )
        eku = [ExtendedKeyUsageOID.CLIENT_AUTH] if client else [ExtendedKeyUsageOID.SERVER_AUTH]
        b = b.add_extension(x509.ExtendedKeyUsage(eku), critical=False)
        return b.sign(signer, hashes.SHA256()), key


def make_ca() -> LabCA:
    root_key = rsa_key()
    root = _ca_cert(_name("AidFlow TEST Root CA"), _name("AidFlow TEST Root CA"),
                    root_key.public_key(), root_key, pathlen=1)
    int_key = ec.generate_private_key(ec.SECP256R1())  # EC on purpose: CRL code must not assume RSA
    intermediate = _ca_cert(_name("AidFlow TEST Intermediate CA"), root.subject,
                            int_key.public_key(), root_key, pathlen=0)
    return LabCA(root_key, root, int_key, intermediate)


def pem(cert: x509.Certificate) -> bytes:
    return cert.public_bytes(serialization.Encoding.PEM)


def key_pem(key) -> bytes:
    return key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                             serialization.NoEncryption())


def install(ca: LabCA, base: Path, monkeypatch) -> Path:
    """Write the intermediate cert/key like docker-compose mounts them and point
    settings at them. Returns the CRL folder."""
    from app.core.config import settings

    (base / "intermediate").mkdir(parents=True, exist_ok=True)
    crl = base / "crl"
    crl.mkdir(exist_ok=True)
    (base / "intermediate" / "ca.crt").write_bytes(pem(ca.intermediate))
    (base / "intermediate" / "ca.key").write_bytes(key_pem(ca.int_key))
    monkeypatch.setattr(settings, "pki_issuer_cert_path", str(base / "intermediate" / "ca.crt"))
    monkeypatch.setattr(settings, "pki_issuer_key_path", str(base / "intermediate" / "ca.key"))
    monkeypatch.setattr(settings, "pki_crl_dir", str(crl))
    return crl


def root_crl_pem(ca: LabCA) -> bytes:
    crl = (
        x509.CertificateRevocationListBuilder()
        .issuer_name(ca.root.subject)
        .last_update(NOW - timedelta(minutes=1)).next_update(NOW + timedelta(days=365))
        .sign(ca.root_key, hashes.SHA256())
    )
    return crl.public_bytes(serialization.Encoding.PEM)


def crl_pem(signer, issuer_name, serials=(), *, next_update_days=30) -> bytes:
    b = (
        x509.CertificateRevocationListBuilder()
        .issuer_name(issuer_name)
        .last_update(NOW - timedelta(days=2)).next_update(NOW + timedelta(days=next_update_days))
    )
    for s in serials:
        b = b.add_revoked_certificate(
            x509.RevokedCertificateBuilder().serial_number(s).revocation_date(NOW - timedelta(days=1)).build())
    return b.sign(signer, hashes.SHA256()).public_bytes(serialization.Encoding.PEM)
