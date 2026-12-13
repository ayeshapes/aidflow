"""Backup API support (I-04): runs the PostgreSQL client tools from the backend container and
calls the W-04 service functions (services/backups.py) unchanged.

A restore NEVER touches the live database: it goes into the scratch database SCRATCH_DB, is
compared with the manifest, and the scratch database is dropped again. Connection details come
from DATABASE_URL and are passed in the environment, never on the command line. The database
role needs CREATEDB (decision B8).
"""
from __future__ import annotations

import logging
import os
import subprocess
import threading
import time

from sqlalchemy import create_engine, func, select
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.errors import AppError
from app.models.backup import Backup
from app.services import backups
from app.services.backups import BackupError

SCRATCH_DB = "aidflow_restore_check"
log = logging.getLogger(__name__)
_busy = threading.Lock()  # one backup or restore at a time (single uvicorn process)


def _env() -> dict[str, str]:
    url = make_url(settings.database_url)
    pg = {"PGHOST": url.host, "PGPORT": str(url.port or 5432), "PGUSER": url.username,
          "PGPASSWORD": url.password, "PGDATABASE": url.database}
    return {**os.environ, **{k: v for k, v in pg.items() if v}}


def _popen(args: list[str], **kwargs) -> subprocess.Popen:
    try:
        return subprocess.Popen(args, env=_env(), **kwargs)
    except FileNotFoundError:
        raise AppError(503, "BACKUP_UNAVAILABLE",
                       "PostgreSQL client tools are missing; rebuild the backend image") from None


class _Dump:
    """pg_dump's output. The "finished" marker is added ONLY if pg_dump exits with 0, so the
    service refuses a half dump exactly as it does for scripts/backup.sh."""

    def __init__(self):
        self.proc = _popen(["pg_dump", "--format=custom"], stdout=subprocess.PIPE)
        self.done = False

    def read(self, n: int = -1) -> bytes:
        if self.done:
            return b""
        chunk = self.proc.stdout.read(n)
        if chunk:
            return chunk
        self.done = True
        return backups.DUMP_OK_SENTINEL if self.proc.wait() == 0 else b""

    def close(self) -> None:
        if self.proc.poll() is None:
            self.proc.kill()
        self.proc.stdout.close()
        self.proc.wait()


def _run(args: list[str]) -> None:
    proc = _popen(args, stderr=subprocess.PIPE)
    _, err = proc.communicate()
    if proc.returncode != 0:
        log.error("%s failed: %s", args[0], err.decode(errors="replace")[:500])
        raise BackupError(f"{args[0]} failed (see the backend log)")


def _restore_into_scratch(filename: str) -> None:
    proc = _popen(["pg_restore", "--no-owner", "--no-privileges", "--exit-on-error", "-d", SCRATCH_DB],
                  stdin=subprocess.PIPE)
    try:
        backups.decrypt_to(filename, proc.stdin)
        proc.stdin.close()
    except BrokenPipeError:
        pass  # pg_restore stopped early; its exit code says so
    finally:
        if not proc.stdin.closed:
            try:
                proc.stdin.close()
            except BrokenPipeError:
                pass
        code = proc.wait()
    if code != 0:
        raise BackupError("pg_restore failed (see the backend log)")


def _exclusive():
    if not _busy.acquire(blocking=False):
        raise AppError(409, "INVALID_STATE", "Another backup or restore is running; try again shortly")


def get_or_404(db: Session, backup_id: int) -> Backup:
    row = db.get(Backup, backup_id)
    if row is None:
        raise AppError(404, "NOT_FOUND", "Backup not found")
    return row


def create(db: Session, actor_id: int) -> Backup:
    try:
        backups.backup_key()  # unusable key: refuse before anything is recorded
    except BackupError as exc:
        raise AppError(503, "BACKUP_UNAVAILABLE", str(exc)) from None
    _exclusive()
    try:
        source = _Dump()
        try:
            backup_id = backups.create_backup(db, source, actor_id=actor_id)["backup_id"]
        except BackupError:
            # create_backup has recorded a "failed" row: return it to the caller.
            backup_id = db.scalar(select(func.max(Backup.id)).where(Backup.status == "failed"))
        finally:
            source.close()
        return db.get(Backup, backup_id)
    finally:
        _busy.release()


def restore_check(db: Session, backup_id: int, confirm: str, actor_id: int) -> dict:
    row = get_or_404(db, backup_id)
    filename = row.filename
    if row.status != "completed":
        raise AppError(409, "INVALID_STATE", "Only a completed backup can be restored")
    if confirm != filename:
        raise AppError(422, "CONFIRM_MISMATCH", "confirm must be the backup's file name")
    backups.check_scratch_db(SCRATCH_DB, make_url(settings.database_url).database)
    _exclusive()
    try:
        steps: dict[str, float] = {}

        def timed(name, fn, *args):
            start = time.monotonic()
            try:
                return fn(*args)
            finally:
                steps[name] = round(time.monotonic() - start, 3)

        verified = timed("verify", lambda: backups.verify_backup(db, filename, actor_id=actor_id))
        if not verified["ok"]:
            raise AppError(422, "INTEGRITY_FAILED", verified["error"])
        engine = create_engine(make_url(settings.database_url).set(database=SCRATCH_DB))
        step = "create_db"
        try:
            drop = ["dropdb", "--if-exists", "--force", SCRATCH_DB]
            timed(step, lambda: (_run(drop), _run(["createdb", SCRATCH_DB])))
            step = "pg_restore"
            failed = None
            try:
                timed(step, _restore_into_scratch, filename)
            except BackupError:
                failed = step
            with Session(engine) as scratch:
                return backups.check_restore(db, scratch, filename, actor_id=actor_id,
                                             scratch_db=SCRATCH_DB, steps=steps, failed_step=failed)
        except BackupError:
            return backups.check_restore(db, db, filename, actor_id=actor_id, scratch_db=SCRATCH_DB,
                                         steps=steps, failed_step=step)
        finally:
            engine.dispose()
            try:
                _run(["dropdb", "--if-exists", "--force", SCRATCH_DB])
            except (BackupError, AppError):
                log.error("could not drop the scratch database %s", SCRATCH_DB)
    finally:
        _busy.release()
