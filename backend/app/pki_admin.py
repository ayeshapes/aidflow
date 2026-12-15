"""PKI admin commands, run inside the backend container (like app.create_admin).

  Record an officer certificate issued by scripts/generate_certificates.sh, so
  the API lists it and pki.is_valid accepts it (the certificate is read from
  stdin; PUBLIC certificate only, a private key is refused):

    docker compose run --rm -T backend python -m app.pki_admin register --username <user> \
        < secrets/pki/officers/<user>/<user>.crt

  Re-sign the CRL from the database (do this before it expires; default 30 days):

    docker compose run --rm backend python -m app.pki_admin refresh-crl

  Show whether the backend can see the issuing CA and the CRL:

    docker compose run --rm backend python -m app.pki_admin status

This is the interim way to issue certificates while POST /certificates waits
for capability decision Q6 (and Q2, where officer keys live).
"""
import argparse
import sys
from pathlib import Path

from sqlalchemy import select

from app.core.config import settings
from app.core.errors import AppError
from app.db.session import SessionLocal
from app.models import User
from app.services import audit, pki
from app.services import certificates as svc

MAX_PEM_BYTES = 64 * 1024


def _register(username: str, pem: bytes) -> int:
    if len(pem) > MAX_PEM_BYTES:
        print("Input is too large to be one certificate.")
        return 1
    with SessionLocal() as db:
        user = db.scalar(select(User).where(User.username == username))
        if user is None or not user.is_active:
            print("No active user with that username.")
            return 1
        try:
            parsed = pki.parse_client_certificate(pem)
            cert = svc.register_certificate(db, parsed, user)
        except pki.CertificateRejected as exc:
            print(f"Rejected: {exc}")
            return 1
        except pki.PkiNotConfigured as exc:
            print(f"PKI not configured: {exc} ({settings.pki_issuer_cert_path})")
            return 1
        except AppError as exc:
            print(f"Rejected: {exc.message}")
            return 1
        audit.record(db, "certificate_register", actor_id=None, target=f"certificate:{cert.serial}",
                     details={"user_id": user.id, "via": "pki_admin"})
        print(f"Registered certificate serial={cert.serial} CN={cert.subject_cn} "
              f"for user '{user.username}' (role {user.role}), valid until {cert.not_after:%Y-%m-%d}.")
        if user.role != "field":
            print("Note: this user is not a field officer.")
    return 0


def _refresh() -> int:
    with SessionLocal() as db:
        try:
            pki.regenerate_crl(db)
        except pki.PkiNotConfigured as exc:
            print(f"PKI not configured: {exc}")
            return 1
    print(f"CRL re-signed in {settings.pki_crl_dir} (valid {settings.pki_crl_days} days).")
    return 0


def _status() -> int:
    issuer = pki.load_issuer_certificate()
    print(f"issuing CA cert : {settings.pki_issuer_cert_path} -> "
          f"{issuer.subject.rfc4514_string() if issuer else 'MISSING'}")
    print(f"issuing CA key  : {'present' if Path(settings.pki_issuer_key_path).is_file() else 'MISSING'}")
    for name in (pki.ROOT_CRL, pki.INTERMEDIATE_CRL, pki.CRL_BUNDLE):
        p = pki.crl_dir() / name
        print(f"{name:<21}: {'present' if p.is_file() else 'MISSING'}")
    return 0 if issuer else 1


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.pki_admin")
    sub = parser.add_subparsers(dest="cmd", required=True)
    reg = sub.add_parser("register", help="record an issued officer certificate (PEM on stdin)")
    reg.add_argument("--username", required=True)
    sub.add_parser("refresh-crl", help="re-sign the CRL from the database")
    sub.add_parser("status", help="show what PKI files the backend can see")
    args = parser.parse_args(argv)
    if args.cmd == "register":
        return _register(args.username, sys.stdin.buffer.read(MAX_PEM_BYTES + 1))
    if args.cmd == "refresh-crl":
        return _refresh()
    return _status()


if __name__ == "__main__":
    sys.exit(main())
