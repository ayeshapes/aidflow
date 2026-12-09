"""SEC-08 replay against a real PostgreSQL database (synthetic data only). Produced app_replay.txt.

Run from backend/ on a migrated DEVELOPMENT database (it writes users and audit rows), e.g.:
  PYTHONPATH=$PWD DATABASE_URL=postgresql+psycopg2://user@host/aidflow_dev \
  JWT_SECRET=<32+ chars test value> FIELD_ENCRYPTION_KEY=$(openssl rand -base64 32) BACKUP_KEY=x \
  python ../documentation/evidence/SEC-08/sec08_replay.py
Steps: real API calls write chained rows -> verify (valid) -> one raw SQL UPDATE on a
middle row -> verify again over the API (first_bad_id) and with python -m app.verify_audit.
"""
import json
import subprocess
import sys
import uuid

from fastapi.testclient import TestClient
from sqlalchemy import text

from app.core.security import create_access_token, hash_password
from app.db.session import SessionLocal, engine
from app.main import app
from app.models import User

tag = uuid.uuid4().hex[:6]
with SessionLocal() as db:
    admin = User(username=f"sec08-admin-{tag}", password_hash=hash_password("Synthetic-pass-123"),
                 role="admin", is_active=True)
    auditor = User(username=f"sec08-auditor-{tag}", password_hash="not-used", role="auditor",
                   is_active=True)
    db.add_all([admin, auditor])
    db.commit()
    admin_name, auditor_id = admin.username, auditor.id

c = TestClient(app)
show = lambda title, r: print(f"# {title}\nHTTP {r.status_code}\n{json.dumps(r.json())}\n")  # noqa: E731

tok = c.post("/api/auth/login", json={"username": admin_name, "password": "Synthetic-pass-123"}).json()["access_token"]
h = {"Authorization": f"Bearer {tok}"}
c.post("/api/auth/login", json={"username": admin_name, "password": "wrong-password-xx"})
c.post("/api/users", headers=h, json={"username": f"sec08-field-{tag}", "password": "Synthetic-pass-456",
                                       "role": "field"})
au = {"Authorization": f"Bearer {create_access_token(auditor_id, 'auditor')[0]}"}

r = c.get("/api/audit-logs?page_size=3", headers=au)
show("SEC-08 newest 3 audit rows (auditor)", r)
victim = r.json()["items"][1]["id"]   # the failed login, a row in the middle of the chain

show("SEC-08 verify before tampering (auditor)", c.post("/api/audit-logs/verify", headers=au))

with engine.begin() as conn:
    conn.execute(text("UPDATE audit_logs SET outcome = 'success', details = '{\"reason\": \"ok\"}' "
                      "WHERE id = :id"), {"id": victim})
print(f"# tampered: raw SQL UPDATE audit_logs SET outcome='success' ... WHERE id = {victim}\n")

show("SEC-08 verify after tampering (auditor)", c.post("/api/audit-logs/verify", headers=au))

print("$ python -m app.verify_audit")
p = subprocess.run([sys.executable, "-m", "app.verify_audit"], capture_output=True, text=True)
print(p.stdout + f"exit code: {p.returncode}")
