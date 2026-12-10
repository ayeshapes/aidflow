"""SEC-05 in-process replay (synthetic data only). Produced app_replay.txt.

Run from backend/ with a throwaway SQLite file, e.g. in Git Bash:
  mkdir -p /tmp/sec05
  PYTHONPATH=$PWD DATABASE_URL=sqlite:////tmp/sec05/sec05.db \
  JWT_SECRET=<32+ chars test value> FIELD_ENCRYPTION_KEY=$(openssl rand -base64 32) BACKUP_KEY=x \
  python ../documentation/evidence/SEC-05/sec05_replay.py
"""
import base64, json, logging
from fastapi.testclient import TestClient
from sqlalchemy import select, text
from sqlalchemy.orm import sessionmaker
from app.core.security import create_access_token
from app.db.base import Base
from app.db.session import engine
from app.main import app
from app.models import AuditLog, User
from app.services import audit

logging.basicConfig(format="LOG %(levelname)s %(name)s: %(message)s", level=logging.ERROR)
Base.metadata.create_all(engine)
S = sessionmaker(bind=engine)
with S() as db:
    officer = User(username="sec05-field", password_hash="not-used", role="field", is_active=True)
    db.add(officer); db.commit()
    hdr = {"Authorization": "Bearer " + create_access_token(officer.id, officer.role)[0]}

c = TestClient(app, raise_server_exceptions=False)
def show(label, r):
    print(f"# {label}\nHTTP {r.status_code}\n{json.dumps(r.json())}\n")

person = {"full_name": "Synthetic Sec Five Person", "national_id": "00000-0000000-5",
          "phone": "+92 300 0000005", "address": "House 5, Synthetic Street", "household_size": 4,
          "region": "Test Region SEC05"}
r = c.post("/api/beneficiaries", headers=hdr, json=person); show("SEC-05 register (field officer)", r)
bid = r.json()["id"]
with engine.connect() as conn:
    tok = conn.execute(text("SELECT phone_enc FROM beneficiaries WHERE id=:i"), {"i": bid}).scalar_one()
print(f"# stored phone_enc before tampering\n{tok}\n")
blob = bytearray(base64.b64decode(tok[3:])); blob[12] ^= 0x01
bad = "v1:" + base64.b64encode(bytes(blob)).decode()
with engine.begin() as conn:
    conn.execute(text("UPDATE beneficiaries SET phone_enc=:v WHERE id=:i"), {"v": bad, "i": bid})
print(f"# tampered: flipped one bit of the first ciphertext byte with raw SQL\n{bad}\n")
show("SEC-05 read after tampering (field officer)", c.get(f"/api/beneficiaries/{bid}", headers=hdr))
show("SEC-05 list after tampering (field officer)", c.get("/api/beneficiaries", headers=hdr))
with S() as db:
    row = db.scalars(select(AuditLog).order_by(AuditLog.id.desc())).first()
    print(f"# newest audit_logs row\naction={row.action} outcome={row.outcome} target={row.target} details={row.details}")
    print(f"# audit chain: {audit.verify_chain(db)}\n")
with engine.begin() as conn:
    conn.execute(text("UPDATE beneficiaries SET phone_enc=:v WHERE id=:i"), {"v": tok, "i": bid})
print("# original token put back")
r = c.get(f"/api/beneficiaries/{bid}", headers=hdr)
print(f"# SEC-05 read after restoring\nHTTP {r.status_code} phone={r.json()['phone']}")
