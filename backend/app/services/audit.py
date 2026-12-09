"""Hash-chained, append-only audit log (tickets F-06, W-02; decisions D5, D9).

Callers use it like this (the signature is frozen, AGENTS.md section 10):

    audit.record(db, "login_failure", actor_id=None, target="alice", outcome="failure")

HOW THE CHAIN WORKS
  Every row stores prev_hash (the entry_hash of the row before it; 64 zeros for
  the very first row) and

      entry_hash = SHA-256( prev_hash + canonical_entry )

  canonical_entry is compact JSON with sorted keys (UTF-8) of created_at, actor_id,
  action, target, outcome and details. Changing any of those values in any row,
  deleting a row from the middle, or re-ordering rows breaks the chain from that
  row on, and verify_chain() reports the first bad id (SEC-08).

  The row id is NOT hashed: the hash is computed before the INSERT, and the
  application database role must never UPDATE audit_logs. Chain order is id order
  because the next id is drawn while the lock below is held.

LOCKING (two requests must never chain from the same predecessor)
  On PostgreSQL, record() first takes pg_advisory_xact_lock(AUDIT_LOCK_KEY). The lock
  is held until the transaction ends, so the read of the last row, the INSERT and
  the COMMIT happen one writer at a time. SQLite (the unit-test database) has a
  single writer anyway, so no lock is needed there.

TRANSACTIONS
  record() COMMITS by default. Routers call it after the service has committed the
  business change, and a "failure" record (for example a failed login) must be
  committed even though the request then returns an error. Code that wants the
  audit rows in its own single transaction (app.seed) passes commit=False and
  commits once itself; the lock is then held until that commit.
  If the audit write fails, the session is rolled back and the error is raised:
  a change that cannot be audited is reported as a server error, never ignored.

RULES
  * never put passwords, tokens, password hashes, keys or PII in `details`;
  * details must be JSON-like. Values JSON cannot hold (dates, Decimals) are stored
    as their str(); the stored value is exactly what was hashed.

KNOWN LIMITATION (documentation/audit_chain.md): someone with full control of the
database can rewrite every row from the tampered one onwards and recompute the
hashes. Keep a copy of the head hash (verify output) outside the database to
detect that, and the append-only database role to make it harder.
"""
from __future__ import annotations

import hashlib
import json
import logging
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.models.audit_log import AuditLog

logger = logging.getLogger("aidflow.audit")

GENESIS_HASH = "0" * 64
# Any fixed 64-bit number; it only has to be the same in every backend process.
AUDIT_LOCK_KEY = 4_190_331_802
OUTCOMES = ("success", "failure", "denied")
MAX_ACTION = 50   # column sizes in models/audit_log.py
MAX_TARGET = 100


def _utc_text(value: datetime) -> str:
    """One text form for a timestamp, whatever the database hands back.

    SQLite returns naive datetimes; they are stored as UTC, so naive means UTC."""
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def _json_safe(details: dict | None) -> dict | None:
    """Round-trip through JSON so the stored value is exactly the hashed value."""
    if details is None:
        return None
    return json.loads(json.dumps(details, default=str, ensure_ascii=False))


def canonical_entry(*, created_at: datetime, actor_id: int | None, action: str, target: str,
                    outcome: str, details: dict | None) -> bytes:
    """The bytes that are hashed for one row (sorted keys, no whitespace, UTF-8)."""
    body = {
        "action": action,
        "actor_id": actor_id,
        "created_at": _utc_text(created_at),
        "details": details,
        "outcome": outcome,
        "target": target,
    }
    return json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def compute_hash(prev_hash: str, entry: bytes) -> str:
    return hashlib.sha256(prev_hash.encode("ascii") + entry).hexdigest()


def row_hash(row: AuditLog, prev_hash: str) -> str:
    """Recompute what entry_hash should be for a stored row."""
    return compute_hash(prev_hash, canonical_entry(
        created_at=row.created_at, actor_id=row.actor_id, action=row.action,
        target=row.target, outcome=row.outcome, details=row.details,
    ))


def _lock_chain(db: Session) -> None:
    if db.get_bind().dialect.name == "postgresql":
        db.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": AUDIT_LOCK_KEY})


def _head_hash(db: Session) -> str:
    last = db.scalar(select(AuditLog.entry_hash).order_by(AuditLog.id.desc()).limit(1))
    return last or GENESIS_HASH


def record(
    db: Session,
    action: str,
    *,
    actor_id: int | None = None,
    target: str | None = None,
    outcome: str = "success",
    details: dict | None = None,
    commit: bool = True,
) -> AuditLog:
    """Append one chained row to audit_logs (and commit, unless commit=False)."""
    if outcome not in OUTCOMES:
        raise ValueError(f"outcome must be one of {OUTCOMES}")
    action = action[:MAX_ACTION]
    target = (target or "")[:MAX_TARGET]
    details = _json_safe(details)
    created_at = datetime.now(timezone.utc)
    try:
        _lock_chain(db)
        prev_hash = _head_hash(db)
        entry_hash = compute_hash(prev_hash, canonical_entry(
            created_at=created_at, actor_id=actor_id, action=action, target=target,
            outcome=outcome, details=details,
        ))
        row = AuditLog(created_at=created_at, actor_id=actor_id, action=action, target=target,
                       outcome=outcome, details=details, prev_hash=prev_hash, entry_hash=entry_hash)
        db.add(row)
        db.flush()
        if commit:
            db.commit()
    except Exception:
        db.rollback()
        raise
    # Same line the Week 1 stub wrote, so container logs keep showing events.
    logger.info(
        "audit action=%s actor_id=%s target=%s outcome=%s details=%s",
        action, actor_id, target, outcome, details or {},
    )
    return row


def verify_chain(db: Session, from_id: int | None = None, to_id: int | None = None) -> dict[str, Any]:
    """Walk the chain in id order and report the first row that does not fit.

    Returns {"valid", "checked", "first_bad_id", "head_hash"}:
      valid         True when every checked row links to the one before it and its
                    entry_hash matches its contents;
      checked       number of rows examined (the walk stops at the first bad row);
      first_bad_id  id of the first altered, re-linked or out-of-place row, else None;
      head_hash     entry_hash of the last good row checked (keep it outside the
                    database: comparing it later detects rows cut off the end).
    A range (from_id / to_id, inclusive) starts from the row just before from_id.
    """
    expected_prev = GENESIS_HASH
    if from_id is not None:
        before = db.scalar(select(AuditLog.entry_hash).where(AuditLog.id < from_id)
                           .order_by(AuditLog.id.desc()).limit(1))
        expected_prev = before or GENESIS_HASH

    stmt = select(AuditLog).order_by(AuditLog.id)
    if from_id is not None:
        stmt = stmt.where(AuditLog.id >= from_id)
    if to_id is not None:
        stmt = stmt.where(AuditLog.id <= to_id)

    checked = 0
    head = expected_prev
    # yield_per keeps memory flat on a long chain.
    for row in db.scalars(stmt.execution_options(yield_per=500)):
        checked += 1
        if row.prev_hash != expected_prev or row_hash(row, expected_prev) != row.entry_hash:
            return {"valid": False, "checked": checked, "first_bad_id": row.id, "head_hash": head}
        expected_prev = head = row.entry_hash
    return {"valid": True, "checked": checked, "first_bad_id": None, "head_hash": head}


def audit_logs_query(*, action: str | None = None, actor_id: int | None = None,
                     target: str | None = None, outcome: str | None = None,
                     date_from: datetime | None = None, date_to: datetime | None = None):
    """GET /audit-logs: newest first, every filter optional and exact (dates inclusive)."""
    stmt = select(AuditLog)
    if action is not None:
        stmt = stmt.where(AuditLog.action == action)
    if actor_id is not None:
        stmt = stmt.where(AuditLog.actor_id == actor_id)
    if target is not None:
        stmt = stmt.where(AuditLog.target == target)
    if outcome is not None:
        stmt = stmt.where(AuditLog.outcome == outcome)
    if date_from is not None:
        stmt = stmt.where(AuditLog.created_at >= date_from)
    if date_to is not None:
        stmt = stmt.where(AuditLog.created_at <= date_to)
    return stmt.order_by(AuditLog.id.desc())
