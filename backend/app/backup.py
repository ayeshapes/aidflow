"""backup: encrypted database backups and restore checks (ticket W-04).

Normally run through the host scripts, which do the pg_dump / pg_restore part in
the `db` container and pipe it to or from this command:

    ./scripts/backup.sh --actor <admin username>
    ./scripts/restore.sh --actor <admin username> [backup file name | latest]

The sub-commands, all inside the backend container
(docker compose run --rm -T backend python -m app.backup ...):

    create  --actor NAME            read a pg_dump stream (custom format, ending with the
                                    backup.sh sentinel) on stdin; encrypt and record it
    list                            backups rows, newest first, and whether each file exists
    latest                          print the newest completed backup's file name
    verify  --actor NAME FILE       file hash, decryption and dump hash; no restore
    decrypt FILE                    write the plaintext dump to stdout (for pg_restore only;
                                    refuses to write to a terminal)
    check   --actor NAME --scratch-db DB FILE [--step name=seconds ...] [--failed STEP]
                                    compare a restored scratch database with the manifest

--actor must be an active user holding manage_backups (admin): the backups row and
the audit entries name them. --json prints the result as one JSON object (for the
R-05 timing harness). Exit codes: 0 OK, 1 the backup or check failed, 2 bad
arguments or actor.
"""
from __future__ import annotations

import argparse
import json
import sys
from typing import Any

from sqlalchemy import create_engine, select
from sqlalchemy.engine import make_url
from sqlalchemy.orm import sessionmaker

from app.services import backups
from app.services.backups import BackupError

OK, FAILED, USAGE = 0, 1, 2


def _err(msg: str) -> None:
    print(msg, file=sys.stderr)


def _actor_id(db, username: str) -> int | None:
    from app.core.permissions import has_capability
    from app.models import User
    user = db.scalar(select(User).where(User.username == username))
    if user is None or not user.is_active or not has_capability(user, "manage_backups"):
        _err("ERROR: --actor must be an active user with the manage_backups capability (an admin).")
        return None
    return user.id


def _steps(values: list[str]) -> dict[str, float]:
    out = {}
    for item in values or []:
        name, _, secs = item.partition("=")
        try:
            out[name.strip()] = round(float(secs), 3)
        except ValueError:
            raise SystemExit(f"--step expects name=seconds, got {item!r}")
    return out


def _print(result: dict[str, Any], as_json: bool, lines: list[str]) -> None:
    if as_json:
        print(json.dumps(result, sort_keys=True, default=str))
    else:
        for line in lines:
            print(line)


def _scratch_session_factory(scratch_db: str):
    from app.core.config import settings
    url = make_url(settings.database_url).set(database=scratch_db)
    engine = create_engine(url, pool_pre_ping=True)
    return sessionmaker(bind=engine, autoflush=False), engine


def main(argv: list[str] | None = None, *, session_factory=None, stdin=None, stdout=None,
         scratch_factory=None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.backup",
                                     description="Encrypted AidFlow backups (W-04).")
    sub = parser.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("create", help="encrypt a pg_dump stream from stdin")
    p.add_argument("--actor", required=True)
    p.add_argument("--json", action="store_true")
    p = sub.add_parser("list", help="list backups")
    p.add_argument("--json", action="store_true")
    sub.add_parser("latest", help="print the newest completed backup file name")
    p = sub.add_parser("verify", help="hash + decryption check, no restore")
    p.add_argument("--actor", required=True)
    p.add_argument("--json", action="store_true")
    p.add_argument("filename")
    p = sub.add_parser("decrypt", help="plaintext dump to stdout (pipe it to pg_restore)")
    p.add_argument("filename")
    p = sub.add_parser("check", help="compare a restored scratch database with the manifest")
    p.add_argument("--actor", required=True)
    p.add_argument("--scratch-db", required=True)
    p.add_argument("--step", action="append", default=[], metavar="NAME=SECONDS")
    p.add_argument("--failed", default=None, metavar="STEP")
    p.add_argument("--json", action="store_true")
    p.add_argument("filename")
    args = parser.parse_args(argv)

    stdin = stdin if stdin is not None else sys.stdin.buffer
    stdout = stdout if stdout is not None else sys.stdout.buffer

    if args.cmd == "decrypt":
        # No database needed: works even when the live database is gone.
        if hasattr(stdout, "isatty") and stdout.isatty():
            _err("ERROR: refusing to write a plaintext database dump to a terminal; pipe it to pg_restore.")
            return USAGE
        try:
            backups.decrypt_to(args.filename, stdout)
            stdout.flush()
        except BackupError as exc:
            _err(f"ERROR: {exc}")
            return FAILED
        return OK

    if session_factory is None:
        from app.db.session import SessionLocal  # imported late so tests never touch it
        session_factory = SessionLocal

    with session_factory() as db:
        if args.cmd == "list":
            from app.models.backup import Backup
            rows = db.scalars(select(Backup).order_by(Backup.created_at.desc(), Backup.id.desc())).all()
            data = [{"id": r.id, "filename": r.filename, "status": r.status, "size_bytes": r.size_bytes,
                     "created_at": r.created_at, "file_present": (backups.backup_dir() / r.filename).is_file(),
                     "error": r.error} for r in rows]
            lines = [f"{d['id']:>4}  {d['status']:<9}  {d['filename']:<42}  "
                     f"{d['size_bytes'] or 0:>12} bytes  file={'yes' if d['file_present'] else 'NO'}"
                     + (f"  error={d['error']}" if d["error"] else "") for d in data] or ["(no backups yet)"]
            _print({"backups": data}, args.json, lines)
            return OK

        if args.cmd == "latest":
            name = backups.latest_completed(db)
            if not name:
                _err("ERROR: there is no completed backup yet. Run ./scripts/backup.sh first.")
                return FAILED
            print(name)
            return OK

        actor = _actor_id(db, args.actor)
        if actor is None:
            return USAGE

        if args.cmd == "create":
            try:
                result = backups.create_backup(db, stdin, actor_id=actor)
            except BackupError as exc:
                _err(f"ERROR: backup failed: {exc}")
                return FAILED
            _print(result, args.json, [
                f"backup id      : {result['backup_id']}",
                f"file           : {result['filename']}",
                f"encrypted      : {result['encrypted_bytes']} bytes, sha256 {result['encrypted_sha256']}",
                f"dump           : {result['dump_bytes']} bytes, sha256 {result['dump_sha256']}",
                f"tables / rows  : {len(result['tables'])} / {result['total_rows']}",
                f"audit head     : id {result['audit_head']['id']}",
                f"duration       : {result['duration_seconds']} s",
                "RESULT         : OK - encrypted backup written",
            ])
            return OK

        try:
            backups.check_filename(args.filename)
        except BackupError as exc:
            _err(f"ERROR: {exc}")
            return USAGE

        if args.cmd == "verify":
            result = backups.verify_backup(db, args.filename, actor_id=actor)
            _print(result, args.json, [
                f"file           : {result['filename']}",
                f"hash matches   : {result['hash_match']} (expected hash from {result['expected_from']})",
                f"decrypts       : {result['decrypts']}",
                f"dump hash      : {result['dump_hash_match']}",
                "RESULT         : " + ("OK - backup verified" if result["ok"] else f"FAILED - {result['error']}"),
            ])
            return OK if result["ok"] else FAILED

        # check
        from app.core.config import settings
        live_db = make_url(settings.database_url).database
        try:
            backups.check_scratch_db(args.scratch_db, live_db)
        except BackupError as exc:
            _err(f"ERROR: {exc}")
            return USAGE
        engine = None
        if scratch_factory is None:
            scratch_factory, engine = _scratch_session_factory(args.scratch_db)
        try:
            with scratch_factory() as scratch:
                result = backups.check_restore(db, scratch, args.filename, actor_id=actor,
                                               scratch_db=args.scratch_db, steps=_steps(args.step),
                                               failed_step=args.failed)
        finally:
            if engine is not None:
                engine.dispose()
        lines = [f"file           : {result['filename']}",
                 f"scratch db     : {result['scratch_db']}"]
        if "tables_checked" in result:
            lines += [
                f"tables checked : {result['tables_checked']} ({len(result['mismatched_tables'])} differ)",
                f"rows           : {result['rows_restored']} restored / {result['rows_expected']} in backup",
                f"audit chain    : valid={result['audit_chain_valid']} rows={result['audit_rows_checked']} "
                f"head matches backup={result['audit_head_match']}",
                f"field key      : beneficiary decrypts={result['beneficiary_decrypts']}",
                f"backup age     : {result['backup_age_seconds']} s (created {result['backup_created_at']})",
                f"live rows since: {result['rows_added_since_backup'] or 'none'}",
            ]
            for m in result["mismatched_tables"]:
                lines.append(f"  DIFFERS {m['table']}: backup={m['expected']} restored={m['restored']}")
        lines += [f"step {k:<10}: {v} s" for k, v in result["steps_seconds"].items()]
        lines += [f"total          : {result['total_seconds']} s",
                  "RESULT         : " + ("OK - restore reproduces the backup" if result["ok"]
                                         else f"FAILED - {result['error']}")]
        _print(result, args.json, lines)
        return OK if result["ok"] else FAILED


if __name__ == "__main__":
    sys.exit(main())
