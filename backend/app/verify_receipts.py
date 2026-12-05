"""Check every stored receipt against the SHA-256 taken at upload (SEC-06).

    python -m app.verify_receipts

Prints one line per receipt: OK, TAMPERED or FILE_MISSING, then a summary.
Exit code 0 if every receipt is OK, 1 if any problem was found.
Read-only: it changes no file and no database row.
"""
import sys

from app.services import receipts as svc

STATUS = {None: "OK", "HASH_MISMATCH": "TAMPERED", "FILE_MISSING": "FILE_MISSING"}


def run(db, out=None) -> int:
    out = out or sys.stdout
    problems = total = 0
    for receipt in db.scalars(svc.all_receipts_query()):
        total += 1
        result = svc.check_receipt(receipt)
        status = STATUS[result["reason"]]
        if status != "OK":
            problems += 1
        print(f"{status:<12} receipt={receipt.id} purchase={receipt.purchase_id} "
              f"stored_sha256={receipt.sha256}", file=out)
    print(f"{total} receipt(s) checked, {problems} problem(s)", file=out)
    return 1 if problems else 0


def main() -> int:
    from app.db.session import SessionLocal

    with SessionLocal() as db:
        return run(db)


if __name__ == "__main__":
    sys.exit(main())
