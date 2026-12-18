# Shared helpers for the live evidence scripts. Run INSIDE the backend container (stdin), so they use
# the real PostgreSQL connection (DATABASE_URL = the aidflow_app role) and the real FIELD_ENCRYPTION_KEY.
# Synthetic data only. Tokens are minted in-process and are never printed.
import json, time
from fastapi.testclient import TestClient
from sqlalchemy import text, select
from sqlalchemy.orm import sessionmaker
from app.core.security import create_access_token
from app.db.session import engine
from app.main import app
from app.models import User, AuditLog
from app.services import audit

S = sessionmaker(bind=engine)
TS = time.strftime("%H%M%S")
c = TestClient(app, raise_server_exceptions=False)
results = []

def make_user(role, tag):
    with S() as db:
        u = User(username=f"{tag}-{TS}", password_hash="not-a-login-hash", role=role, is_active=True)
        db.add(u); db.commit()
        return u.id, {"Authorization": "Bearer " + create_access_token(u.id, u.role)[0]}

def retire(*ids):
    with S() as db:
        for i in ids:
            u = db.get(User, i); u.is_active = False
        db.commit()
    print(f"# throwaway users deactivated: {list(ids)}")

def show(label, r):
    try: body = json.dumps(r.json())
    except Exception: body = r.text[:200]
    print(f"# {label}\nHTTP {r.status_code}\n{body}\n")

def check(name, expected, actual, ok):
    results.append(ok)
    print(f"CHECK {'PASS' if ok else 'FAIL'}: {name}\n   expected: {expected}\n   actual:   {actual}\n")

def finish(sid):
    p, f = results.count(True), results.count(False)
    print(f"RESULT {sid}: {p} passed, {f} failed -> {'PASS' if f == 0 else 'FAIL'}")
    print(f"Database: {engine.url.render_as_string(hide_password=True)}  (in-process API calls inside the backend container; not through nginx)")
