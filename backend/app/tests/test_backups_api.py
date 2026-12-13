"""Backup API (I-04). The PostgreSQL tools are replaced here; the encryption, rows and audit
entries are the real W-04 service (SQLite)."""
import io

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.config import settings
from app.core.security import create_access_token
from app.db.base import Base
from app.db.session import get_db
from app.main import app
from app.models import User
from app.services import backup_api


class FakeProc:
    def __init__(self, out=b"", code=0):
        self.stdout, self.code = io.BytesIO(out), code

    def wait(self):
        return self.code

    def poll(self):
        return self.code


@pytest.fixture
def api(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "backup_dir", str(tmp_path))
    monkeypatch.setattr(settings, "backup_key", "ab" * 32)
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine, autoflush=False)
    with Session() as db:
        user = User(username="admin_t", password_hash="x", role="admin", is_active=True)
        db.add(user)
        db.commit()
        token = create_access_token(user.id, user.role)[0]

    def override():
        with Session() as db:
            yield db

    app.dependency_overrides[get_db] = override
    yield TestClient(app, headers={"Authorization": f"Bearer {token}"})
    app.dependency_overrides.clear()


def dump(monkeypatch, out=b"PGDMP-synthetic-dump", code=0):
    monkeypatch.setattr(backup_api, "_popen", lambda args, **kw: FakeProc(out, code))


def test_create_list_verify(api, monkeypatch):
    dump(monkeypatch)
    created = api.post("/api/backups")
    assert created.status_code == 201 and created.json()["status"] == "completed", created.text
    assert api.get("/api/backups").json()["total"] == 1
    assert api.post(f"/api/backups/{created.json()['id']}/verify").json()["ok"] is True


def test_failed_pg_dump_is_recorded_as_failed(api, monkeypatch):
    dump(monkeypatch, code=1)
    r = api.post("/api/backups")
    assert r.status_code == 201 and r.json()["status"] == "failed" and r.json()["sha256"] is None


def test_restore_refusals(api, monkeypatch, tmp_path):
    dump(monkeypatch)
    row = api.post("/api/backups").json()
    url = f"/api/backups/{row['id']}/restore"
    assert api.post("/api/backups/999/restore", json={"confirm": "x"}).status_code == 404
    assert api.post(url, json={"confirm": "wrong"}).json()["error"]["code"] == "CONFIRM_MISMATCH"
    (tmp_path / row["filename"]).write_bytes(b"changed")
    r = api.post(url, json={"confirm": row["filename"]})
    assert r.status_code == 422 and r.json()["error"]["code"] == "INTEGRITY_FAILED", r.text


def test_bad_key_answers_503_and_records_nothing(api, monkeypatch):
    monkeypatch.setattr(settings, "backup_key", "CHANGE_ME")
    assert api.post("/api/backups").status_code == 503
    assert api.get("/api/backups").json()["total"] == 0
