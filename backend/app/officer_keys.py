"""Protect an officer's signing key under their login password (run inside the backend container).

    read -rs OFFICER_PASSWORD; export OFFICER_PASSWORD
    docker compose run --rm -T -e OFFICER_PASSWORD backend \
        python -m app.officer_keys protect --username field1 \
        < secrets/pki/officers/field1/field1.key \
        > secrets/pki/officers/field1/field1.enc.key
    unset OFFICER_PASSWORD

The password must be the officer's CURRENT login password (it is checked against the stored bcrypt
hash), because the signing screen asks for exactly that password. If the officer changes their
password, run this again with the plaintext key.
Only the encrypted key goes to stdout; nothing secret is printed.
"""
import argparse
import os
import sys

from sqlalchemy import select

from app.core.security import verify_password
from app.db.session import SessionLocal
from app.models import User
from app.services import officer_keys

MAX_STDIN = 16 * 1024


def _protect(username: str) -> int:
    password = os.environ.get("OFFICER_PASSWORD", "")
    if not password:
        print("Set OFFICER_PASSWORD (the officer's login password) first.", file=sys.stderr)
        return 2
    with SessionLocal() as db:
        user = db.scalar(select(User).where(User.username == username))
        if user is None or not user.is_active or user.role != "field":
            print("No active field officer with that username.", file=sys.stderr)
            return 1
        if not verify_password(password, user.password_hash):
            print("That is not the officer's login password.", file=sys.stderr)
            return 1
    pem = sys.stdin.buffer.read(MAX_STDIN + 1)
    if len(pem) > MAX_STDIN:
        print("Input is too large to be one key.", file=sys.stderr)
        return 1
    try:
        out = officer_keys.protect(pem, password)
    except officer_keys.OfficerKeyError:
        print("Input is not a usable unencrypted RSA private key (PEM, at least 2048 bits).", file=sys.stderr)
        return 1
    sys.stdout.buffer.write(out)
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(prog="python -m app.officer_keys")
    sub = parser.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("protect", help="re-encrypt a plaintext key under the officer's password")
    p.add_argument("--username", required=True)
    args = parser.parse_args()
    return _protect(args.username.strip().lower())


if __name__ == "__main__":
    sys.exit(main())
