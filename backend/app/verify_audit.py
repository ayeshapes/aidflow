"""verify_audit: walk the audit hash chain and report the first broken row (SEC-08).

Run inside the backend container (the container mounts only ./backend):

    docker compose run --rm backend python -m app.verify_audit
    docker compose run --rm backend python -m app.verify_audit --from-id 100 --to-id 200
    docker compose run --rm backend python -m app.verify_audit --expect-head <hash>

Exit code 0 = chain intact, 1 = tampering found (or the expected head is gone),
2 = bad arguments. It only READS the database, so running it never
changes what it checks. (POST /api/audit-logs/verify does the same check over the
API and also writes an audit_chain_verify entry, decision D9.)

--expect-head: give the head hash printed by an earlier run (kept OUTSIDE the
database, for example in the evidence folder). Rows added since then are fine,
but that row must still be in the chain. If rows were deleted from the end, or
the whole chain was rebuilt with new hashes, it is gone and this is reported.
"""
import argparse
import sys

from sqlalchemy import select

from app.models.audit_log import AuditLog
from app.services import audit


def main(argv: list[str] | None = None, *, session_factory=None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.verify_audit",
                                     description="Verify the audit_logs SHA-256 hash chain.")
    parser.add_argument("--from-id", type=int, default=None, help="first row id to check (inclusive)")
    parser.add_argument("--to-id", type=int, default=None, help="last row id to check (inclusive)")
    parser.add_argument("--expect-head", default=None,
                        help="head hash from an earlier run; must still be in the chain")
    args = parser.parse_args(argv)
    if args.from_id is not None and args.to_id is not None and args.from_id > args.to_id:
        parser.error("--from-id must not be greater than --to-id")

    if session_factory is None:
        from app.db.session import SessionLocal  # imported late so tests never touch it
        session_factory = SessionLocal

    expected = args.expect_head.strip().lower() if args.expect_head else None
    with session_factory() as db:
        result = audit.verify_chain(db, args.from_id, args.to_id)
        head_present = expected is None or db.scalar(
            select(AuditLog.id).where(AuditLog.entry_hash == expected)) is not None

    print(f"rows checked : {result['checked']}")
    print(f"head hash    : {result['head_hash']}")
    if not result["valid"]:
        print(f"RESULT       : TAMPERED - first broken row id = {result['first_bad_id']}")
        return 1
    if not head_present:
        print("RESULT       : HEAD MISSING - the chain is internally consistent but the expected head "
              "is no longer in it (rows removed from the end, or the chain was rebuilt)")
        return 1
    print("RESULT       : OK - chain intact")
    return 0


if __name__ == "__main__":
    sys.exit(main())
