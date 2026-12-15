"""Encrypted database backups and restore checks (ticket W-04; decision D16, as revised).

WHO DOES WHAT
  pg_dump and pg_restore run in the `db` container (postgres:16, so the client
  always matches the server). This module runs in the backend container and does
  everything else: encryption, hashing, the `backups` row, the manifest, the row
  counts and the audit entries. scripts/backup.sh and scripts/restore.sh connect
  the two with a pipe, so the plaintext dump never touches a disk and no host path
  is ever passed to a container (Git Bash path conversion cannot bite).

ENCRYPTED FILE FORMAT (version 1), stored in settings.backup_dir (a Docker volume
of its own, never the database volume):

    b"AIDFLOW-BACKUP 1\\n"                            magic line
    {"alg":"AES-256-GCM",...,"filename":"..."}\\n     header: compact JSON, one line
    12-byte nonce | ciphertext | 16-byte GCM tag

  Key: BACKUP_KEY from .env, 64 hex characters = 32 bytes (`openssl rand -hex 32`),
  separate from FIELD_ENCRYPTION_KEY. AAD = the magic line plus the header, so the
  header (and the file name inside it) cannot be changed without failing the tag.
  Encryption streams in 1 MiB chunks, so a large dump is never held in memory.

TWO HASHES
  backups.sha256         SHA-256 of the ENCRYPTED file (schema: checked before
                         anything is decrypted, so a changed file is refused early).
  manifest dump_sha256   SHA-256 of the plaintext pg_dump output (Implementation
                         Plan 5.4: "SHA-256 of the dump"), checked after decryption.

MANIFEST
  <filename>.json next to the backup: both hashes, sizes, the backup duration, and
  the row count and highest id of every table, counted right after the dump. A
  restore check compares a scratch database against these numbers ("restore
  reproduces row counts"). The same numbers also go into the hash-chained
  backup_create audit entry, so they are tamper-evident. The manifest holds no key,
  no PII and no data values.

HOOK FOR I-04 (backup/restore API) and R-05 (timing harness)
  create_backup(db, source, actor_id=...), verify_backup(db, filename, ...),
  check_restore(db, scratch_db, filename, ...) take open sessions and streams and
  return plain dicts, so an API endpoint can call them unchanged. What an API still
  needs is pg_dump/pg_restore reachable from the backend; see
  documentation/backup_restore.md, "For I-04".
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, BinaryIO

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from sqlalchemy import column, func, inspect, select, table
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.audit_log import AuditLog
from app.models.backup import Backup
from app.services import audit, crypto
from app.services.integrity import sha256_file

FORMAT_VERSION = 1
MAGIC = b"AIDFLOW-BACKUP 1\n"
KEY_VERSION = "v1"
CONTEXT = "backups"
NONCE_BYTES = 12
TAG_BYTES = 16
CHUNK = 1 << 20
MAX_HEADER_BYTES = 4096

# pg_dump custom-format files start with these bytes.
PGDUMP_MAGIC = b"PGDMP"
# backup.sh prints this after pg_dump, and ONLY if pg_dump succeeded
# (`pg_dump ... && printf ...`). A dump that stops half way therefore never ends
# with it, and is refused instead of being stored as "completed".
DUMP_OK_SENTINEL = b"\nAIDFLOW-PGDUMP-OK\n"

FILENAME_RE = re.compile(r"^aidflow_\d{8}T\d{6}Z(?:-\d{1,3})?\.pgdump\.enc$")
SCRATCH_DB_RE = re.compile(r"^[a-z][a-z0-9_]{2,62}$")
MANIFEST_SUFFIX = ".json"
PARTIAL_SUFFIX = ".partial"


class BackupError(Exception):
    """A backup or restore step failed. The message is safe to show and to store
    (it never contains key material or data values)."""


# ---------------------------------------------------------------------------
# key, names, paths
# ---------------------------------------------------------------------------

def decode_backup_key(raw: str | None) -> bytes:
    """BACKUP_KEY -> 32 bytes. Format: 64 hex characters (`openssl rand -hex 32`).

    Checked when a backup command runs, not at app startup, so a stack whose
    BACKUP_KEY is still a placeholder keeps working for everything else."""
    value = (raw or "").strip()
    if not re.fullmatch(r"[0-9a-fA-F]{64}", value):
        raise BackupError("BACKUP_KEY must be 64 hex characters (32 bytes); "
                          "generate it with: openssl rand -hex 32")
    return bytes.fromhex(value)


def backup_key() -> bytes:
    return decode_backup_key(settings.backup_key)


def backup_dir() -> Path:
    return Path(settings.backup_dir)


def check_filename(name: str) -> str:
    """Only server-generated names are accepted, so no path can be smuggled in."""
    if not isinstance(name, str) or not FILENAME_RE.fullmatch(name):
        raise BackupError("not a backup file name (expected aidflow_YYYYMMDDTHHMMSSZ.pgdump.enc)")
    return name


def check_scratch_db(name: str, live_db: str | None) -> str:
    if not SCRATCH_DB_RE.fullmatch(name or ""):
        raise BackupError("scratch database name must be 3-63 characters: a-z, 0-9, _ (starting with a letter)")
    if live_db and name == live_db:
        raise BackupError("the scratch database must not be the live database")
    return name


def new_filename(now: datetime, directory: Path) -> str:
    base = "aidflow_" + now.strftime("%Y%m%dT%H%M%SZ")
    for n in range(0, 1000):
        name = f"{base}{'' if n == 0 else f'-{n}'}.pgdump.enc"
        if not (directory / name).exists() and not (directory / (name + PARTIAL_SUFFIX)).exists():
            return name
    raise BackupError("too many backups in the same second")


def _utc_text(value: datetime) -> str:
    return value.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _canon(obj: dict) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("ascii")


# ---------------------------------------------------------------------------
# encryption (streaming AES-256-GCM)
# ---------------------------------------------------------------------------

def make_header(*, filename: str, created_at: datetime, key_version: str = KEY_VERSION) -> bytes:
    """Magic line + one JSON line. Both are authenticated as GCM AAD."""
    body = {"alg": "AES-256-GCM", "context": CONTEXT, "created_at": _utc_text(created_at),
            "filename": filename, "format": FORMAT_VERSION, "key_version": key_version}
    return MAGIC + _canon(body) + b"\n"


def encrypt_stream(src: BinaryIO, dst: BinaryIO, *, key: bytes, header: bytes,
                   expect_sentinel: bool = True) -> dict[str, Any]:
    """Read a pg_dump stream from src, write header + nonce + ciphertext + tag to dst.

    Returns {"dump_sha256", "dump_bytes"} of the plaintext dump (sentinel removed).
    Raises BackupError if the input is not a custom-format dump or (with
    expect_sentinel) does not end with DUMP_OK_SENTINEL."""
    nonce = os.urandom(NONCE_BYTES)
    enc = Cipher(algorithms.AES(key), modes.GCM(nonce)).encryptor()
    enc.authenticate_additional_data(header)
    dst.write(header)
    dst.write(nonce)

    digest = hashlib.sha256()
    hold = len(DUMP_OK_SENTINEL) if expect_sentinel else 0
    pending = b""
    total = 0
    checked_magic = False
    while True:
        chunk = src.read(CHUNK)
        if not chunk:
            break
        pending += chunk
        if not checked_magic and len(pending) >= len(PGDUMP_MAGIC):
            if not pending.startswith(PGDUMP_MAGIC):
                raise BackupError("input is not a pg_dump custom-format dump (did pg_dump fail?)")
            checked_magic = True
        if len(pending) > hold:
            out, pending = pending[:len(pending) - hold], pending[len(pending) - hold:]
            digest.update(out)
            total += len(out)
            dst.write(enc.update(out))

    if not checked_magic:
        raise BackupError("input is not a pg_dump custom-format dump (empty or too short)")
    if expect_sentinel:
        if pending != DUMP_OK_SENTINEL:
            raise BackupError("the dump did not finish (pg_dump failed or the pipe was cut)")
    else:
        digest.update(pending)
        total += len(pending)
        dst.write(enc.update(pending))
    if total <= len(PGDUMP_MAGIC):
        raise BackupError("input is not a pg_dump custom-format dump (empty or too short)")
    dst.write(enc.finalize())
    dst.write(enc.tag)
    return {"dump_sha256": digest.hexdigest(), "dump_bytes": total}


def read_header(f: BinaryIO) -> tuple[bytes, dict]:
    """Read and parse the magic line and header line; leaves f at the nonce."""
    magic = f.read(len(MAGIC))
    if magic != MAGIC:
        raise BackupError("not an AidFlow backup file (bad magic line)")
    line = f.readline(MAX_HEADER_BYTES)
    if not line.endswith(b"\n"):
        raise BackupError("backup header is missing or too long")
    try:
        header = json.loads(line)
    except ValueError:
        raise BackupError("backup header is not valid JSON") from None
    if not isinstance(header, dict) or header.get("format") != FORMAT_VERSION:
        raise BackupError("unsupported backup format version")
    return magic + line, header


def decrypt_stream(src: BinaryIO, dst: BinaryIO | None, *, key: bytes) -> dict[str, Any]:
    """Decrypt a seekable backup file. dst=None only checks (nothing is written).

    The tag is checked at the end: with a dst, bytes written before a failure are
    NOT authenticated, so restore.sh always runs a full check (verify) first and
    pg_restore goes into a throwaway scratch database.
    Returns {"dump_sha256", "dump_bytes", "header"}; raises BackupError."""
    aad, header = read_header(src)
    if header.get("key_version") != KEY_VERSION:
        raise BackupError(f"backup was made with key version {header.get('key_version')!r}; "
                          f"this build only has {KEY_VERSION}")
    nonce = src.read(NONCE_BYTES)
    start = src.tell()
    end = src.seek(0, os.SEEK_END)
    if len(nonce) != NONCE_BYTES or end - start < TAG_BYTES:
        raise BackupError("backup file is truncated")
    src.seek(end - TAG_BYTES)
    tag = src.read(TAG_BYTES)
    src.seek(start)

    dec = Cipher(algorithms.AES(key), modes.GCM(nonce, tag)).decryptor()
    dec.authenticate_additional_data(aad)
    digest = hashlib.sha256()
    remaining = end - TAG_BYTES - start
    total = 0
    while remaining > 0:
        chunk = src.read(min(CHUNK, remaining))
        if not chunk:
            raise BackupError("backup file is truncated")
        remaining -= len(chunk)
        out = dec.update(chunk)
        digest.update(out)
        total += len(out)
        if dst is not None:
            dst.write(out)
    try:
        dec.finalize()
    except InvalidTag:
        raise BackupError("decryption failed: the file was changed, or BACKUP_KEY is not the key "
                          "that made it") from None
    return {"dump_sha256": digest.hexdigest(), "dump_bytes": total, "header": header}


# ---------------------------------------------------------------------------
# database statistics (row counts, highest id, audit head)
# ---------------------------------------------------------------------------

def table_stats(db: Session) -> dict[str, dict[str, int | None]]:
    """{table: {"rows": n, "max_id": highest id or None}} for every table.

    On PostgreSQL the counts run in one REPEATABLE READ transaction, so they all
    describe the same moment. Call it at the start of a transaction (it commits)."""
    db.commit()
    conn = db.connection(execution_options=(
        {"isolation_level": "REPEATABLE READ"} if db.get_bind().dialect.name == "postgresql" else {}))
    insp = inspect(conn)
    out: dict[str, dict[str, int | None]] = {}
    for name in sorted(insp.get_table_names()):
        t = table(name)
        rows = conn.scalar(select(func.count()).select_from(t))
        cols = {c["name"] for c in insp.get_columns(name)}
        max_id = conn.scalar(select(func.max(column("id"))).select_from(t)) if "id" in cols else None
        out[name] = {"rows": int(rows), "max_id": None if max_id is None else int(max_id)}
    db.commit()
    return out


def audit_head(db: Session) -> dict[str, Any]:
    row = db.execute(select(AuditLog.id, AuditLog.entry_hash).order_by(AuditLog.id.desc()).limit(1)).first()
    return {"id": row[0], "entry_hash": row[1]} if row else {"id": None, "entry_hash": None}


def _total_rows(stats: dict) -> int:
    return sum(v["rows"] for v in stats.values())


# ---------------------------------------------------------------------------
# manifest
# ---------------------------------------------------------------------------

def manifest_path(filename: str, directory: Path | None = None) -> Path:
    return (directory or backup_dir()) / (check_filename(filename) + MANIFEST_SUFFIX)


def load_manifest(filename: str, directory: Path | None = None) -> dict | None:
    path = manifest_path(filename, directory)
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except ValueError:
        raise BackupError("manifest is not valid JSON") from None
    if not isinstance(data, dict) or data.get("filename") != filename:
        raise BackupError("manifest does not belong to this backup")
    return data


def _write_private(path: Path, data: bytes) -> None:
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())


# ---------------------------------------------------------------------------
# create
# ---------------------------------------------------------------------------

def create_backup(db: Session, source: BinaryIO, *, actor_id: int, directory: Path | None = None,
                  expect_sentinel: bool = True) -> dict[str, Any]:
    """Encrypt a pg_dump stream into a new backup file and record it.

    Writes <name>.partial first and renames it only when everything worked. Then
    counts rows (before this function writes anything to the database), writes the
    manifest, inserts a `backups` row and the backup_create audit entry.
    On failure: no file is left, a `failed` row and a failure audit entry are
    written, and BackupError is raised.
    Returns the manifest plus {"backup_id", "status"}."""
    directory = Path(directory or backup_dir())
    started = time.monotonic()
    created_at = datetime.now(timezone.utc)
    key = backup_key()  # fail before reading anything if the key is unusable
    directory.mkdir(parents=True, exist_ok=True)
    filename = new_filename(created_at, directory)
    final = directory / filename
    partial = directory / (filename + PARTIAL_SUFFIX)
    try:
        fd = os.open(partial, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as f:
            dump = encrypt_stream(source, f, key=key,
                                  header=make_header(filename=filename, created_at=created_at),
                                  expect_sentinel=expect_sentinel)
            f.flush()
            os.fsync(f.fileno())
        enc_sha = sha256_file(partial)
        enc_bytes = partial.stat().st_size
        # Counted after the dump and before our own writes (row + audit entry).
        stats = table_stats(db)
        head = audit_head(db)
        os.replace(partial, final)
    except BaseException as exc:
        partial.unlink(missing_ok=True)
        db.rollback()
        message = str(exc) if isinstance(exc, BackupError) else f"{type(exc).__name__} while writing the backup"
        row = Backup(filename=filename, key_version=KEY_VERSION, status="failed", error=message[:255],
                     created_by=actor_id, created_at=created_at,
                     completed_at=datetime.now(timezone.utc))
        db.add(row)
        db.commit()
        audit.record(db, "backup_create", actor_id=actor_id, target=f"backup:{row.id}",
                     outcome="failure", details={"filename": filename, "error": message[:255]})
        if isinstance(exc, BackupError):
            raise
        raise BackupError(message) from exc

    duration = round(time.monotonic() - started, 3)
    manifest = {
        "format": FORMAT_VERSION, "filename": filename, "key_version": KEY_VERSION,
        "created_at": _utc_text(created_at), "duration_seconds": duration,
        "encrypted_sha256": enc_sha, "encrypted_bytes": enc_bytes,
        "dump_sha256": dump["dump_sha256"], "dump_bytes": dump["dump_bytes"],
        "audit_head": head, "tables": stats, "total_rows": _total_rows(stats),
    }
    _write_private(directory / (filename + MANIFEST_SUFFIX),
                   json.dumps(manifest, indent=2, sort_keys=True).encode("utf-8"))
    row = Backup(filename=filename, sha256=enc_sha, size_bytes=enc_bytes, key_version=KEY_VERSION,
                 status="completed", created_by=actor_id, created_at=created_at,
                 completed_at=datetime.now(timezone.utc))
    db.add(row)
    db.commit()
    audit.record(db, "backup_create", actor_id=actor_id, target=f"backup:{row.id}", details={
        "filename": filename, "sha256": enc_sha, "size_bytes": enc_bytes,
        "dump_sha256": dump["dump_sha256"], "duration_seconds": duration,
        "audit_head_id": head["id"], "total_rows": manifest["total_rows"],
        "rows": {name: v["rows"] for name, v in stats.items()},
    })
    return {**manifest, "backup_id": row.id, "status": "completed"}


# ---------------------------------------------------------------------------
# verify (no database restore)
# ---------------------------------------------------------------------------

def _row_for(db: Session, filename: str) -> Backup | None:
    return db.scalar(select(Backup).where(Backup.filename == filename))


def _target(row: Backup | None, filename: str) -> str:
    return f"backup:{row.id}" if row is not None else f"backup:{filename}"


def verify_backup(db: Session, filename: str, *, actor_id: int | None,
                  directory: Path | None = None, record_audit: bool = True) -> dict[str, Any]:
    """Check one backup without restoring it: file hash, decryption + GCM tag, dump hash.

    The expected file hash comes from the `backups` row; if the row is missing (the
    live database is gone, a real disaster) it comes from the manifest, and
    `expected_from` says so. Writes backup_verify (success or failure, D9)."""
    directory = Path(directory or backup_dir())
    check_filename(filename)
    path = directory / filename
    row = _row_for(db, filename)
    result: dict[str, Any] = {"backup_id": row.id if row else None, "filename": filename,
                              "hash_match": False, "decrypts": False, "dump_hash_match": None,
                              "expected_from": None, "ok": False, "error": None}
    try:
        if row is not None and row.status != "completed":
            raise BackupError(f"backup status is {row.status!r}, not 'completed'")
        if not path.is_file():
            raise BackupError("backup file not found in the backup volume")
        manifest = load_manifest(filename, directory)
        if row is not None and row.sha256:
            expected, result["expected_from"] = row.sha256, "database"
        elif manifest is not None:
            expected, result["expected_from"] = manifest.get("encrypted_sha256"), "manifest"
        else:
            raise BackupError("no recorded hash: no backups row and no manifest")
        result["hash_match"] = sha256_file(path) == expected
        if not result["hash_match"]:
            raise BackupError("SHA-256 of the backup file does not match the recorded hash")
        with open(path, "rb") as f:
            dec = decrypt_stream(f, None, key=backup_key())
        result["decrypts"] = True
        if dec["header"].get("filename") != filename:
            raise BackupError("the file was renamed: its header names another backup")
        if manifest is not None:
            result["dump_hash_match"] = dec["dump_sha256"] == manifest.get("dump_sha256")
            if not result["dump_hash_match"]:
                raise BackupError("SHA-256 of the decrypted dump does not match the manifest")
        result["ok"] = True
    except BackupError as exc:
        result["error"] = str(exc)
    if record_audit:
        audit.record(db, "backup_verify", actor_id=actor_id, target=_target(row, filename),
                     outcome="success" if result["ok"] else "failure",
                     details={k: result[k] for k in ("filename", "hash_match", "decrypts",
                                                     "dump_hash_match", "expected_from", "error")})
    return result


def decrypt_to(filename: str, dst: BinaryIO, *, directory: Path | None = None) -> dict[str, Any]:
    """Stream the plaintext dump of one backup into dst (restore.sh pipes it to pg_restore)."""
    directory = Path(directory or backup_dir())
    path = directory / check_filename(filename)
    if not path.is_file():
        raise BackupError("backup file not found in the backup volume")
    with open(path, "rb") as f:
        return decrypt_stream(f, dst, key=backup_key())


# ---------------------------------------------------------------------------
# restore check (scratch database)
# ---------------------------------------------------------------------------

def _spot_check_beneficiary(scratch: Session) -> bool | None:
    """Can the lowest-id beneficiary's name be decrypted with FIELD_ENCRYPTION_KEY?

    None when there are no beneficiaries. The value itself is never returned or
    printed. A False here means the field key and the backup do not belong together."""
    from app.models.beneficiary import Beneficiary
    # The PostgreSQL concurrency test leaves rows holding a marker, not a ciphertext: skip them.
    token = scratch.scalar(select(Beneficiary.full_name_enc)
                           .where(Beneficiary.full_name_enc != "v1:placeholder")
                           .order_by(Beneficiary.id).limit(1))
    if token is None:
        return None
    try:
        crypto.decrypt_field(token, context="beneficiaries.full_name")
        return True
    except ValueError:
        return False


def compare_stats(expected: dict, actual: dict) -> dict[str, Any]:
    mismatched = []
    for name in sorted(set(expected) | set(actual)):
        e, a = expected.get(name), actual.get(name)
        if e is None or a is None or e.get("rows") != a.get("rows") or e.get("max_id") != a.get("max_id"):
            mismatched.append({"table": name, "expected": e, "restored": a})
    return {"tables_checked": len(set(expected) | set(actual)), "mismatched": mismatched}


def check_restore(db: Session, scratch: Session, filename: str, *, actor_id: int | None,
                  scratch_db: str, steps: dict[str, float] | None = None,
                  directory: Path | None = None, failed_step: str | None = None) -> dict[str, Any]:
    """Compare a scratch database restored from `filename` with the backup's manifest.

    Checks: every table's row count and highest id, the restored audit chain is
    intact and ends at the head recorded at backup time, and (spot check) a
    beneficiary field still decrypts with FIELD_ENCRYPTION_KEY. Also reports how
    much the live database has grown since the backup (the data a restore of this
    backup would lose now: RPO evidence for R-05/SEC-12).
    Writes backup_restore (details.mode = "scratch") in the LIVE database.
    With failed_step (pg_restore failed), only that failure is recorded."""
    started = time.monotonic()
    check_filename(filename)
    row = _row_for(db, filename)
    steps = dict(steps or {})
    result: dict[str, Any] = {"backup_id": row.id if row else None, "filename": filename,
                              "scratch_db": scratch_db, "ok": False, "error": None}
    try:
        if failed_step:
            raise BackupError(f"restore step '{failed_step}' failed")
        manifest = load_manifest(filename, directory)
        if manifest is None:
            raise BackupError("manifest not found: cannot compare row counts")
        restored = table_stats(scratch)
        cmp = compare_stats(manifest["tables"], restored)
        chain = audit.verify_chain(scratch)
        expected_head = (manifest.get("audit_head") or {}).get("entry_hash")
        live = table_stats(db)
        backup_time = datetime.strptime(manifest["created_at"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
        result.update({
            "tables_checked": cmp["tables_checked"],
            "mismatched_tables": cmp["mismatched"],
            "rows_expected": manifest["total_rows"],
            "rows_restored": _total_rows(restored),
            "audit_chain_valid": chain["valid"],
            "audit_rows_checked": chain["checked"],
            "audit_head_match": (chain["head_hash"] if chain["checked"] else None) == expected_head,
            "beneficiary_decrypts": _spot_check_beneficiary(scratch),
            "backup_created_at": manifest["created_at"],
            "backup_age_seconds": int((datetime.now(timezone.utc) - backup_time).total_seconds()),
            "rows_added_since_backup": {
                name: live[name]["rows"] - manifest["tables"].get(name, {}).get("rows", 0)
                for name in sorted(live)
                if live[name]["rows"] != manifest["tables"].get(name, {}).get("rows", 0)},
        })
        problems = []
        if cmp["mismatched"]:
            problems.append(f"{len(cmp['mismatched'])} table(s) differ from the manifest")
        if not chain["valid"]:
            problems.append(f"restored audit chain broken at id {chain['first_bad_id']}")
        elif not result["audit_head_match"]:
            problems.append("restored audit chain does not end at the head recorded at backup time")
        if result["beneficiary_decrypts"] is False:
            problems.append("a restored beneficiary field does not decrypt with FIELD_ENCRYPTION_KEY")
        if problems:
            raise BackupError("; ".join(problems))
        result["ok"] = True
    except BackupError as exc:
        result["error"] = str(exc)
    steps["check"] = round(time.monotonic() - started, 3)
    result["steps_seconds"] = steps
    result["total_seconds"] = round(sum(steps.values()), 3)
    audit.record(db, "backup_restore", actor_id=actor_id, target=_target(row, filename),
                 outcome="success" if result["ok"] else "failure", details={
                     "mode": "scratch", "scratch_db": scratch_db, "filename": filename,
                     "error": result["error"], "steps_seconds": steps,
                     "total_seconds": result["total_seconds"],
                     "rows_expected": result.get("rows_expected"),
                     "rows_restored": result.get("rows_restored"),
                     "mismatched_tables": [m["table"] for m in result.get("mismatched_tables", [])],
                     "audit_chain_valid": result.get("audit_chain_valid"),
                     "audit_head_match": result.get("audit_head_match"),
                 })
    return result


def latest_completed(db: Session) -> str | None:
    return db.scalar(select(Backup.filename).where(Backup.status == "completed")
                     .order_by(Backup.created_at.desc(), Backup.id.desc()).limit(1))
