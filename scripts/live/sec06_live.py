print("# SEC-06 live: a changed receipt file is detected by SHA-256, then the file is restored")
import os, hashlib
from decimal import Decimal
from app.core.config import settings
from app.models import Supplier, Purchase, Receipt
w_id, W = make_user("warehouse", "sec06-w"); a_id, AU = make_user("auditor", "sec06-a")
with S() as db:
    s = Supplier(name=f"Synthetic Supplier {TS}", status="active", created_by=w_id); db.add(s); db.flush()
    p = Purchase(supplier_id=s.id, reference_no=f"PO-SEC06-{TS}", status="ordered", total_amount=Decimal("10.00"), created_by=w_id)
    db.add(p); db.commit(); pid = p.id
pdf = b"%PDF-1.4\n% synthetic SEC-06 receipt, total 10.00\n%%EOF\n"
r = c.post(f"/api/purchases/{pid}/receipts", files={"file": ("../../invoice.pdf", pdf, "application/pdf")}, headers=W); show("upload (filename ../../invoice.pdf)", r)
rid = r.json()["id"]
with S() as db: name = db.get(Receipt, rid).stored_filename
path = os.path.join(settings.receipt_dir, name)
check("stored name is server-generated (no ../ or invoice)", "no path chars", name, "/" not in name and ".." not in name and "invoice" not in name)
v0 = c.get(f"/api/receipts/{rid}/verify", headers=AU); show("verify before tampering", v0)
check("verify before tampering", "HTTP 200 match", f"{v0.status_code} {v0.text[:80]}", v0.status_code == 200 and "true" in v0.text.lower())
orig = open(path, "rb").read(); print(f"# original file sha256: {hashlib.sha256(orig).hexdigest()}\n")
try:
    open(path, "wb").write(orig.replace(b"10.00", b"99.00")); print("# tampered: changed '10.00' to '99.00' in the stored file\n")
    v1 = c.get(f"/api/receipts/{rid}/verify", headers=AU); show("verify after tampering", v1)
    check("tampering detected", "HTTP 200 with a mismatch (false)", f"{v1.status_code} {v1.text[:80]}", v1.status_code == 200 and "false" in v1.text.lower())
finally:
    open(path, "wb").write(orig); print("# original file copied back")
check("file sha256 equals the original after restore", hashlib.sha256(orig).hexdigest(), hashlib.sha256(open(path, "rb").read()).hexdigest(), open(path, "rb").read() == orig)
v2 = c.get(f"/api/receipts/{rid}/verify", headers=AU); show("verify after restoring", v2)
check("verify matches again", "HTTP 200 match", v2.status_code, v2.status_code == 200 and "true" in v2.text.lower())
h1 = c.post(f"/api/purchases/{pid}/receipts", files={"file": ("x.pdf", b"<html><script>1</script>", "application/pdf")}, headers=W); show("upload HTML declared as pdf", h1)
check("HTML disguised as PDF is rejected", "HTTP 4xx", h1.status_code, 400 <= h1.status_code < 500)
retire(w_id, a_id); finish("SEC-06")
