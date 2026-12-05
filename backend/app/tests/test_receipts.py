"""Supplier receipts (SEC-06): upload with type/size checks, SHA-256 at upload,
verify detects tampering, download is a nosniff attachment, and the
`python -m app.verify_receipts` script reports every receipt.

settings.receipt_dir is monkeypatched to tmp_path, so no test touches /data.
Fixtures follow tests/test_permissions.py.
"""
import hashlib
import io
import itertools
import os
import subprocess
import sys
from decimal import Decimal
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import verify_receipts
from app.core.config import settings
from app.core.security import create_access_token
from app.db.base import Base
from app.db.session import get_db
from app.main import app
from app.models import Purchase, Receipt, Supplier, User
from app.models.receipt import MAX_RECEIPT_BYTES
from app.services import audit
from app.services import receipts as receipts_svc
from app.tests.matrix_report import ROLE_ORDER

PREFIX = "rcpt"
A, W, F, U = "admin", "warehouse", "field", "auditor"
MANAGE = {W}          # manage_procurement
VIEW = {A, W, U}      # view_purchases
VERIFY = {A, W, U}    # verify_receipt_hash
CALLERS = [*ROLE_ORDER, "anonymous"]
_n = itertools.count(1)

PDF = b"%PDF-1.4\n% synthetic test receipt\n%%EOF\n"
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32
JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 32
BACKEND_DIR = Path(__file__).resolve().parents[2]


# ---------- fixtures (copied from test_permissions.py) ----------

@pytest.fixture(scope="module")
def engine():
    eng = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    Base.metadata.create_all(eng)
    yield eng
    eng.dispose()


@pytest.fixture(scope="module")
def Session_(engine):
    return sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


@pytest.fixture(scope="module")
def users(Session_):
    """role -> {"id", "headers"}; "anonymous" has no headers."""
    out = {"anonymous": {"id": None, "headers": {}}}
    with Session_() as db:
        for role in ROLE_ORDER:
            user = User(username=f"{PREFIX}-{role}", password_hash="not-used", role=role, is_active=True)
            db.add(user)
            db.commit()
            token, _ = create_access_token(user.id, user.role)
            out[role] = {"id": user.id, "headers": {"Authorization": f"Bearer {token}"}}
    return out


@pytest.fixture
def client(engine):
    def override():
        with sessionmaker(bind=engine, autoflush=False)() as s:
            yield s

    app.dependency_overrides[get_db] = override
    yield TestClient(app)
    app.dependency_overrides.clear()


@pytest.fixture
def audit_spy(monkeypatch):
    calls = []

    def spy(db, action, **kwargs):
        calls.append({"action": action, **kwargs})

    monkeypatch.setattr(audit, "record", spy)
    return calls


@pytest.fixture(autouse=True)
def rdir(tmp_path, monkeypatch):
    folder = tmp_path / "receipts"
    monkeypatch.setattr(settings, "receipt_dir", str(folder))
    return folder


def files_in(folder: Path) -> list[Path]:
    return sorted(folder.iterdir()) if folder.exists() else []


def make_purchase(Session_, users, status="ordered") -> int:
    with Session_() as db:
        s = Supplier(name=f"R Supplier {next(_n)}", status="active", created_by=users[W]["id"])
        db.add(s)
        db.flush()
        p = Purchase(supplier_id=s.id, reference_no=f"PO-R{next(_n)}", status=status,
                     total_amount=Decimal("10.00"), created_by=users[W]["id"])
        db.add(p)
        db.commit()
        return p.id


def upload(client, users, purchase_id, content=PDF, name="invoice.pdf",
           ctype="application/pdf", role=W):
    return client.post(
        f"/api/purchases/{purchase_id}/receipts",
        files={"file": (name, content, ctype)},
        headers=users[role]["headers"],
    )


def make_receipt(client, users, Session_, content=PDF, **kw) -> dict:
    r = upload(client, users, make_purchase(Session_, users), content=content, **kw)
    assert r.status_code == 201, r.text
    return r.json()


def stored_file(Session_, rdir, receipt_id) -> Path:
    with Session_() as db:
        return rdir / db.get(Receipt, receipt_id).stored_filename


def expected_status(caller, allowed, ok_status):
    if caller == "anonymous":
        return 401
    return ok_status if caller in allowed else 403


# ---------- permissions: every endpoint x every role + no token ----------

@pytest.mark.parametrize("caller", CALLERS)
def test_upload_permissions(client, users, Session_, audit_spy, rdir, caller):
    pid = make_purchase(Session_, users)
    r = upload(client, users, pid, role=caller)
    expected = expected_status(caller, MANAGE, 201)
    assert r.status_code == expected, r.text
    if expected == 201:
        assert [c["action"] for c in audit_spy] == ["receipt_upload"]
        assert len(files_in(rdir)) == 1
    else:
        assert audit_spy == []
        assert files_in(rdir) == []  # denied callers never write a file


@pytest.mark.parametrize("caller", CALLERS)
def test_verify_permissions(client, users, Session_, audit_spy, caller):
    rid = make_receipt(client, users, Session_)["id"]
    audit_spy.clear()
    r = client.get(f"/api/receipts/{rid}/verify", headers=users[caller]["headers"])
    expected = expected_status(caller, VERIFY, 200)
    assert r.status_code == expected, r.text
    if expected == 200:
        assert [c["action"] for c in audit_spy] == ["receipt_verify"]
    else:
        assert audit_spy == []


@pytest.mark.parametrize("caller", CALLERS)
def test_download_permissions(client, users, Session_, audit_spy, caller):
    rid = make_receipt(client, users, Session_)["id"]
    audit_spy.clear()
    r = client.get(f"/api/receipts/{rid}/file", headers=users[caller]["headers"])
    assert r.status_code == expected_status(caller, VIEW, 200), r.text
    assert audit_spy == []  # a read writes no audit entry


# ---------- upload: valid files ----------

@pytest.mark.parametrize("content,name,ctype,ext", [
    (PDF, "invoice.pdf", "application/pdf", ".pdf"),
    (PNG, "scan.png", "image/png", ".png"),
    (JPEG, "photo.jpeg", "image/jpeg", ".jpg"),
])
def test_valid_upload_stores_hash_size_uploader(client, users, Session_, audit_spy, rdir,
                                                content, name, ctype, ext):
    pid = make_purchase(Session_, users)
    r = upload(client, users, pid, content=content, name=name, ctype=ctype)
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["purchase_id"] == pid
    assert body["sha256"] == hashlib.sha256(content).hexdigest()
    assert body["size_bytes"] == len(content)
    assert body["uploaded_by"] == users[W]["id"]
    assert body["original_filename"] == name
    assert body["content_type"] == ctype
    assert "stored_filename" not in body  # the on-disk name is never exposed
    [path] = files_in(rdir)
    assert path.read_bytes() == content
    assert path.suffix == ext and len(path.stem) == 32 and int(path.stem, 16) >= 0
    assert path.name != name
    [call] = audit_spy
    assert call["action"] == "receipt_upload"
    assert call["actor_id"] == users[W]["id"]
    assert call["target"] == f"receipt:{body['id']}"
    assert call["details"]["sha256"] == body["sha256"]


def test_draft_and_received_purchases_accept_receipts(client, users, Session_, audit_spy):
    for status in ("draft", "received"):
        r = upload(client, users, make_purchase(Session_, users, status=status))
        assert r.status_code == 201, r.text


def test_content_type_with_parameters_is_accepted(client, users, Session_, audit_spy):
    r = upload(client, users, make_purchase(Session_, users), ctype="application/pdf; x=1")
    assert r.status_code == 201, r.text
    assert r.json()["content_type"] == "application/pdf"


def test_two_uploads_get_different_stored_names(client, users, Session_, audit_spy, rdir):
    pid = make_purchase(Session_, users)
    assert upload(client, users, pid).status_code == 201
    assert upload(client, users, pid).status_code == 201
    names = [p.name for p in files_in(rdir)]
    assert len(set(names)) == 2


def test_file_of_exactly_5_mb_is_accepted(client, users, Session_, audit_spy):
    content = PDF + b"0" * (MAX_RECEIPT_BYTES - len(PDF))
    r = upload(client, users, make_purchase(Session_, users), content=content)
    assert r.status_code == 201, r.text
    assert r.json()["size_bytes"] == MAX_RECEIPT_BYTES


# ---------- upload: client filename is display-only ----------

@pytest.mark.parametrize("name,shown", [
    ("../../x.pdf", "x.pdf"),
    ("..\\..\\x.pdf", "x.pdf"),
    ("/etc/passwd", "passwd"),
    ("   ", "receipt"),
    ("../", "receipt"),
    ("a" * 300 + ".pdf", "a" * 120),
])
def test_path_like_filename_never_reaches_disk(client, users, Session_, audit_spy, rdir, tmp_path,
                                               name, shown):
    r = upload(client, users, make_purchase(Session_, users), name=name)
    assert r.status_code == 201, r.text
    assert r.json()["original_filename"] == shown
    [path] = files_in(rdir)
    assert path.parent == rdir
    assert "x.pdf" not in path.name and path.name != "passwd"
    assert not (tmp_path / "x.pdf").exists()
    assert not (rdir.parent.parent / "x.pdf").exists()


def test_display_name_unit():
    assert receipts_svc.display_name(None) == "receipt"
    assert receipts_svc.display_name("") == "receipt"
    assert receipts_svc.display_name("a/b\\c\x00.pdf") == "c.pdf"


# ---------- upload: rejections (and no partial file left behind) ----------

@pytest.mark.parametrize("ctype", ["text/plain", "image/gif", "application/octet-stream",
                                   "text/html", "image/svg+xml"])
def test_disallowed_content_type_is_415(client, users, Session_, audit_spy, rdir, ctype):
    r = upload(client, users, make_purchase(Session_, users), ctype=ctype, name="x.pdf")
    assert r.status_code == 415, r.text
    assert r.json()["error"]["code"] == "FILE_TYPE_NOT_ALLOWED"
    assert audit_spy == [] and files_in(rdir) == []


@pytest.mark.parametrize("content,ctype", [
    (b"<html><script>alert(1)</script></html>", "application/pdf"),
    (PNG, "application/pdf"),
    (PDF, "image/png"),
    (PDF, "image/jpeg"),
    (b"%PD", "application/pdf"),           # shorter than any signature
    (b"MZ\x90\x00" + b"\x00" * 40, "image/jpeg"),
])
def test_content_not_matching_type_is_400(client, users, Session_, audit_spy, rdir, content, ctype):
    r = upload(client, users, make_purchase(Session_, users), content=content, ctype=ctype)
    assert r.status_code == 400, r.text
    assert r.json()["error"]["code"] == "FILE_CONTENT_MISMATCH"
    assert audit_spy == [] and files_in(rdir) == []


def test_too_large_is_413_and_partial_file_deleted(client, users, Session_, audit_spy, rdir):
    content = PDF + b"0" * (MAX_RECEIPT_BYTES + 1 - len(PDF))
    r = upload(client, users, make_purchase(Session_, users), content=content)
    assert r.status_code == 413, r.text
    assert r.json()["error"]["code"] == "FILE_TOO_LARGE"
    assert audit_spy == [] and files_in(rdir) == []


def test_too_large_stops_reading_early(Session_, users, rdir):
    """The limit is enforced while streaming: reading stops just past 5 MB."""

    class Endless(io.RawIOBase):
        read_bytes = 0

        def read(self, n=-1):
            chunk = (PDF + b"0" * n)[:n] if self.read_bytes == 0 else b"0" * n
            self.read_bytes += len(chunk)
            return chunk

    src = Endless()
    pid = make_purchase(Session_, users)
    with Session_() as db:
        actor = db.get(User, users[W]["id"])
        with pytest.raises(receipts_svc.AppError) as exc:
            receipts_svc.upload_receipt(db, pid, src=src, content_type="application/pdf",
                                        client_filename="x.pdf", actor=actor)
    assert exc.value.status_code == 413
    assert src.read_bytes <= MAX_RECEIPT_BYTES + receipts_svc.CHUNK_SIZE
    assert files_in(rdir) == []


def test_empty_file_is_400(client, users, Session_, audit_spy, rdir):
    r = upload(client, users, make_purchase(Session_, users), content=b"")
    assert r.status_code == 400, r.text
    assert r.json()["error"]["code"] == "EMPTY_FILE"
    assert audit_spy == [] and files_in(rdir) == []


def test_missing_file_field_is_422(client, users, Session_, audit_spy, rdir):
    pid = make_purchase(Session_, users)
    r = client.post(f"/api/purchases/{pid}/receipts", data={"other": "x"},
                    headers=users[W]["headers"])
    assert r.status_code == 422, r.text
    assert r.json()["error"]["code"] == "VALIDATION_ERROR"
    assert audit_spy == [] and files_in(rdir) == []


def test_cancelled_purchase_is_409(client, users, Session_, audit_spy, rdir):
    r = upload(client, users, make_purchase(Session_, users, status="cancelled"))
    assert r.status_code == 409, r.text
    assert r.json()["error"]["code"] == "INVALID_STATE"
    assert audit_spy == [] and files_in(rdir) == []


def test_unknown_purchase_is_404(client, users, audit_spy, rdir):
    r = upload(client, users, 999999)
    assert r.status_code == 404, r.text
    assert audit_spy == [] and files_in(rdir) == []


def test_database_failure_deletes_written_file(client, users, Session_, audit_spy, rdir,
                                               monkeypatch):
    pid = make_purchase(Session_, users)

    def boom(self):
        raise RuntimeError("db down")

    monkeypatch.setattr("sqlalchemy.orm.Session.commit", boom)
    with pytest.raises(RuntimeError):
        upload(client, users, pid)
    assert files_in(rdir) == []
    assert audit_spy == []


# ---------- verify ----------

def test_verify_untouched_file_is_valid(client, users, Session_, audit_spy):
    rec = make_receipt(client, users, Session_)
    audit_spy.clear()
    r = client.get(f"/api/receipts/{rec['id']}/verify", headers=users[U]["headers"])
    assert r.status_code == 200, r.text
    assert r.json() == {"receipt_id": rec["id"], "valid": True, "stored_sha256": rec["sha256"],
                        "computed_sha256": rec["sha256"], "reason": None}
    [call] = audit_spy
    assert call["action"] == "receipt_verify" and call["outcome"] == "success"
    assert call["actor_id"] == users[U]["id"]


def test_tampered_file_fails_verify_and_audits_failure(client, users, Session_, audit_spy, rdir):
    rec = make_receipt(client, users, Session_)
    path = stored_file(Session_, rdir, rec["id"])
    path.write_bytes(PDF.replace(b"synthetic", b"SYNTHETIC"))  # same size, one word changed
    audit_spy.clear()
    r = client.get(f"/api/receipts/{rec['id']}/verify", headers=users[A]["headers"])
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["valid"] is False
    assert body["reason"] == "HASH_MISMATCH"
    assert body["stored_sha256"] == rec["sha256"]
    assert body["computed_sha256"] == hashlib.sha256(path.read_bytes()).hexdigest()
    assert body["computed_sha256"] != body["stored_sha256"]
    [call] = audit_spy
    assert call["action"] == "receipt_verify"
    assert call["outcome"] == "failure"
    assert call["target"] == f"receipt:{rec['id']}"


def test_missing_file_verify_reports_file_missing(client, users, Session_, audit_spy, rdir):
    rec = make_receipt(client, users, Session_)
    stored_file(Session_, rdir, rec["id"]).unlink()
    audit_spy.clear()
    r = client.get(f"/api/receipts/{rec['id']}/verify", headers=users[W]["headers"])
    assert r.status_code == 200, r.text
    assert r.json() == {"receipt_id": rec["id"], "valid": False, "stored_sha256": rec["sha256"],
                        "computed_sha256": None, "reason": "FILE_MISSING"}
    assert [c["outcome"] for c in audit_spy] == ["failure"]


def test_verify_unknown_receipt_is_404(client, users, audit_spy):
    r = client.get("/api/receipts/999999/verify", headers=users[A]["headers"])
    assert r.status_code == 404
    assert audit_spy == []


def test_verify_never_follows_a_tampered_stored_filename(client, users, Session_, audit_spy,
                                                        rdir, tmp_path):
    """A row edited to point outside receipt_dir is reported as FILE_MISSING;
    the path is never opened."""
    outside = tmp_path / "outside.pdf"
    outside.write_bytes(PDF)
    rec = make_receipt(client, users, Session_)
    with Session_() as db:
        row = db.get(Receipt, rec["id"])
        good_name = row.stored_filename
        row.stored_filename = "../outside.pdf"
        db.commit()
    try:
        r = client.get(f"/api/receipts/{rec['id']}/verify", headers=users[A]["headers"])
        assert r.status_code == 200, r.text
        assert r.json()["valid"] is False and r.json()["reason"] == "FILE_MISSING"
        r = client.get(f"/api/receipts/{rec['id']}/file", headers=users[A]["headers"])
        assert r.status_code == 404
    finally:
        with Session_() as db:
            db.get(Receipt, rec["id"]).stored_filename = good_name
            db.commit()


# ---------- download ----------

def test_download_is_attachment_with_nosniff(client, users, Session_, audit_spy):
    rec = make_receipt(client, users, Session_, content=PNG, name="../scan.png", ctype="image/png")
    r = client.get(f"/api/receipts/{rec['id']}/file", headers=users[U]["headers"])
    assert r.status_code == 200
    assert r.content == PNG
    assert r.headers["content-type"] == "image/png"
    assert r.headers["x-content-type-options"] == "nosniff"
    assert r.headers["content-disposition"].startswith("attachment")
    assert 'filename="scan.png"' in r.headers["content-disposition"]


def test_download_missing_file_is_404(client, users, Session_, audit_spy, rdir):
    rec = make_receipt(client, users, Session_)
    stored_file(Session_, rdir, rec["id"]).unlink()
    r = client.get(f"/api/receipts/{rec['id']}/file", headers=users[A]["headers"])
    assert r.status_code == 404
    assert r.json()["error"]["code"] == "FILE_MISSING"


def test_download_unknown_receipt_is_404(client, users, audit_spy):
    r = client.get("/api/receipts/999999/file", headers=users[A]["headers"])
    assert r.status_code == 404


@pytest.mark.parametrize("method", ["DELETE", "PUT", "PATCH"])
def test_no_delete_or_edit_routes(client, users, Session_, audit_spy, method):
    rec = make_receipt(client, users, Session_)
    r = client.request(method, f"/api/receipts/{rec['id']}", headers=users[W]["headers"])
    assert r.status_code in (404, 405)


# ---------- verify_receipts script ----------

@pytest.fixture
def fresh(users):
    """A separate empty database, so receipts from other tests (whose files
    lived in other tmp dirs) do not show up in the script's report."""
    eng = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    Base.metadata.create_all(eng)
    S = sessionmaker(bind=eng, autoflush=False, expire_on_commit=False)
    with S() as db:
        for role in ROLE_ORDER:  # same ids as the module users, so tokens still work
            db.add(User(id=users[role]["id"], username=f"{PREFIX}-{role}",
                        password_hash="not-used", role=role, is_active=True))
        db.commit()

    def override():
        with S() as s:
            yield s

    app.dependency_overrides[get_db] = override
    yield TestClient(app), S
    app.dependency_overrides.clear()
    eng.dispose()


def test_script_run_reports_each_status_and_exit_code(fresh, users, audit_spy, rdir):
    client, Session_ = fresh
    ok = make_receipt(client, users, Session_)
    with Session_() as db:
        out = io.StringIO()
        assert verify_receipts.run(db, out) == 0
    assert f"OK           receipt={ok['id']}" in out.getvalue()

    tampered = make_receipt(client, users, Session_)
    missing = make_receipt(client, users, Session_)
    stored_file(Session_, rdir, tampered["id"]).write_bytes(PDF + b"x")
    stored_file(Session_, rdir, missing["id"]).unlink()
    with Session_() as db:
        out = io.StringIO()
        assert verify_receipts.run(db, out) == 1
    text = out.getvalue()
    assert f"TAMPERED     receipt={tampered['id']}" in text
    assert f"FILE_MISSING receipt={missing['id']}" in text
    assert f"OK           receipt={ok['id']}" in text


def _script_db(tmp_path: Path, rdir: Path, tamper: bool) -> str:
    """A file-based SQLite DB with one receipt, for running the real module."""
    url = f"sqlite:///{tmp_path / 'script.db'}"
    eng = create_engine(url)
    Base.metadata.create_all(eng)
    rdir.mkdir(parents=True, exist_ok=True)
    name = "0" * 32 + ".pdf"
    (rdir / name).write_bytes(PDF)
    with sessionmaker(bind=eng)() as db:
        u = User(username="script-w", password_hash="not-used", role=W, is_active=True)
        db.add(u)
        db.flush()
        s = Supplier(name="Script Supplier", status="active", created_by=u.id)
        db.add(s)
        db.flush()
        p = Purchase(supplier_id=s.id, reference_no="PO-SCRIPT", status="ordered",
                     total_amount=Decimal("1.00"), created_by=u.id)
        db.add(p)
        db.flush()
        db.add(Receipt(purchase_id=p.id, stored_filename=name, original_filename="a.pdf",
                       content_type="application/pdf", size_bytes=len(PDF),
                       sha256=hashlib.sha256(PDF).hexdigest(), uploaded_by=u.id))
        db.commit()
    eng.dispose()
    if tamper:
        (rdir / name).write_bytes(PDF + b"changed")
    return url


@pytest.mark.parametrize("tamper,code,word", [(False, 0, "OK"), (True, 1, "TAMPERED")])
def test_script_module_exit_code(tmp_path, rdir, tamper, code, word):
    url = _script_db(tmp_path, rdir, tamper)
    env = {**os.environ, "DATABASE_URL": url, "RECEIPT_DIR": str(rdir)}
    proc = subprocess.run([sys.executable, "-m", "app.verify_receipts"], cwd=BACKEND_DIR,
                          env=env, capture_output=True, text=True, timeout=60)
    assert proc.returncode == code, proc.stdout + proc.stderr
    assert proc.stdout.startswith(word)
    assert "1 receipt(s) checked" in proc.stdout
