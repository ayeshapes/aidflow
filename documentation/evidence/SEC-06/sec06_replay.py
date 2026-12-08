"""SEC-06 in-process replay (synthetic data only). Produced app_replay.txt.

Run from backend/ with a throwaway SQLite file and receipt folder, e.g.:
  PYTHONPATH=$PWD DATABASE_URL=sqlite:////tmp/sec06/sec06.db RECEIPT_DIR=/tmp/sec06/receipts \
  JWT_SECRET=<32+ chars test value> FIELD_ENCRYPTION_KEY=$(openssl rand -base64 32) BACKUP_KEY=x \
  python ../documentation/evidence/SEC-06/sec06_replay.py
then: python -m app.verify_receipts ; echo "exit code: $?"
"""
import json, os, sys
from decimal import Decimal
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from app.db.base import Base
from app.main import app
from app.models import User, Supplier, Purchase, Receipt
from app.core.security import create_access_token
from app.db.session import engine as app_engine

Base.metadata.create_all(app_engine)
S = sessionmaker(bind=app_engine)
with S() as db:
    users = {}
    for role in ("warehouse", "auditor"):
        u = User(username=f"sec06-{role}", password_hash="not-used", role=role, is_active=True)
        db.add(u); db.flush(); users[role] = u
    s = Supplier(name="Synthetic Supplier", status="active", created_by=users["warehouse"].id)
    db.add(s); db.flush()
    p = Purchase(supplier_id=s.id, reference_no="PO-SEC06", status="ordered",
                 total_amount=Decimal("10.00"), created_by=users["warehouse"].id)
    db.add(p); db.commit()
    pid = p.id
    hdr = {r: {"Authorization": "Bearer " + create_access_token(u.id, u.role)[0]} for r, u in users.items()}

c = TestClient(app)
def show(label, r):
    print(f"# {label}\nHTTP {r.status_code}\n{json.dumps(r.json())}\n")

pdf = b"%PDF-1.4\n% synthetic SEC-06 receipt, total 10.00\n%%EOF\n"
r = c.post(f"/api/purchases/{pid}/receipts", files={"file": ("../../invoice.pdf", pdf, "application/pdf")}, headers=hdr["warehouse"])
show("SEC-06 upload (filename ../../invoice.pdf)", r)
rid = r.json()["id"]
show("SEC-06 verify before tampering", c.get(f"/api/receipts/{rid}/verify", headers=hdr["auditor"]))
with S() as db:
    name = db.get(Receipt, rid).stored_filename
path = os.path.join(os.environ["RECEIPT_DIR"], name)
print(f"# files in RECEIPT_DIR: {sorted(os.listdir(os.environ['RECEIPT_DIR']))}")
data = open(path, "rb").read().replace(b"10.00", b"99.00")
open(path, "wb").write(data)
print("# tampered: changed '10.00' to '99.00' in the stored file\n")
show("SEC-06 verify after tampering", c.get(f"/api/receipts/{rid}/verify", headers=hdr["auditor"]))
show("SEC-06 upload text/html renamed .pdf", c.post(f"/api/purchases/{pid}/receipts", files={"file": ("x.pdf", b"<html>", "text/html")}, headers=hdr["warehouse"]))
show("SEC-06 upload HTML declared as application/pdf", c.post(f"/api/purchases/{pid}/receipts", files={"file": ("x.pdf", b"<html><script>1</script>", "application/pdf")}, headers=hdr["warehouse"]))
