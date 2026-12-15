"""Audit log: hash chain, verification (SEC-08), read and verify API, verify_audit CLI.

Tickets F-06 and W-02; decisions D5 (chain) and D9 (verify is POST, audited, 200).
Fixtures follow tests/test_permissions.py, but the engine is per test so every test
starts with an empty chain. Tampering is done with raw SQL, the way an attacker with
database access would do it, skipping services/audit.py entirely.
"""
import json
from datetime import datetime, timezone
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, func, select, text
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import seed, verify_audit
from app.core.config import settings
from app.core.security import create_access_token, hash_password
from app.db.base import Base
from app.db.session import get_db
from app.main import app
from app.models import User
from app.models.audit_log import AuditLog
from app.services import audit
from app.tests.matrix_report import ROLE_ORDER

A, W, F, U = "admin", "warehouse", "field", "auditor"
VIEW = {A, U}
CALLERS = [*ROLE_ORDER, "anonymous"]
PW = "correct-horse-battery-1"


# ---------- fixtures ----------

@pytest.fixture
def engine():
    eng = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    Base.metadata.create_all(eng)
    yield eng
    eng.dispose()


@pytest.fixture
def Session_(engine):
    return sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


@pytest.fixture
def users(Session_):
    out = {"anonymous": {"id": None, "headers": {}}}
    with Session_() as db:
        for role in ROLE_ORDER:
            user = User(username=f"audit-{role}", password_hash=hash_password(PW), role=role,
                        is_active=True)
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


def _write(Session_, n, **kw):
    """n chained rows through the real service; returns their ids."""
    ids = []
    with Session_() as db:
        for i in range(n):
            row = audit.record(db, kw.get("action", "item_create"), actor_id=kw.get("actor_id"),
                               target=f"item:{i + 1}", details={"sku": f"SKU-{i + 1}"})
            ids.append(row.id)
    return ids


def _rows(Session_):
    with Session_() as db:
        return db.scalars(select(AuditLog).order_by(AuditLog.id)).all()


def _verify(Session_, from_id=None, to_id=None):
    with Session_() as db:
        return audit.verify_chain(db, from_id, to_id)


def _sql(engine, stmt, **params):
    with engine.begin() as conn:
        conn.execute(text(stmt), params)


# ---------- record(): the chain ----------

def test_first_row_chains_from_genesis_and_each_row_from_the_previous(Session_):
    _write(Session_, 3)
    rows = _rows(Session_)
    assert rows[0].prev_hash == audit.GENESIS_HASH == "0" * 64
    assert rows[1].prev_hash == rows[0].entry_hash
    assert rows[2].prev_hash == rows[1].entry_hash
    assert len({r.entry_hash for r in rows}) == 3
    assert all(len(r.entry_hash) == 64 and int(r.entry_hash, 16) >= 0 for r in rows)


def test_entry_hash_is_sha256_of_prev_hash_plus_canonical_entry(Session_):
    import hashlib

    _write(Session_, 2)
    row = _rows(Session_)[1]
    ts = row.created_at if row.created_at.tzinfo else row.created_at.replace(tzinfo=timezone.utc)
    canonical = json.dumps({
        "action": row.action, "actor_id": row.actor_id,
        "created_at": ts.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ"),
        "details": row.details, "outcome": row.outcome, "target": row.target,
    }, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
    assert row.entry_hash == hashlib.sha256(row.prev_hash.encode() + canonical).hexdigest()


def test_record_commits_so_another_session_sees_the_row(Session_):
    with Session_() as db:
        audit.record(db, "login_failure", target="ghost", outcome="failure", details={"reason": "x"})
        # no commit here: record() did it
    with Session_() as other:
        row = other.scalar(select(AuditLog))
        assert (row.action, row.target, row.outcome, row.actor_id) == \
            ("login_failure", "ghost", "failure", None)
        assert row.details == {"reason": "x"}


def test_commit_false_leaves_the_transaction_to_the_caller(Session_):
    with Session_() as db:
        audit.record(db, "a_one", target="t", commit=False)
        audit.record(db, "a_two", target="t", commit=False)
        db.rollback()
    assert _rows(Session_) == []
    with Session_() as db:
        audit.record(db, "a_one", target="t", commit=False)
        audit.record(db, "a_two", target="t", commit=False)
        db.commit()
    rows = _rows(Session_)
    assert [r.action for r in rows] == ["a_one", "a_two"]
    assert rows[1].prev_hash == rows[0].entry_hash  # chained inside one transaction
    assert _verify(Session_)["valid"]


def test_details_are_stored_exactly_as_hashed(Session_):
    with Session_() as db:
        audit.record(db, "donation_create", target="donation:1",
                     details={"amount": Decimal("1250.00"), "when": datetime(2026, 12, 1, tzinfo=timezone.utc),
                              "n": 3, "note": "Zakat ✓"})
    row = _rows(Session_)[0]
    assert row.details == {"amount": "1250.00", "when": "2026-12-01 00:00:00+00:00", "n": 3, "note": "Zakat ✓"}
    assert _verify(Session_)["valid"]


def test_long_values_are_cut_to_the_column_size_and_none_target_is_empty(Session_):
    with Session_() as db:
        audit.record(db, "x" * 80, target="t" * 300)
        audit.record(db, "no_target")
    rows = _rows(Session_)
    assert len(rows[0].action) == 50 and len(rows[0].target) == 100
    assert rows[1].target == ""
    assert _verify(Session_)["valid"]


def test_unknown_outcome_is_refused_and_nothing_is_written(Session_):
    with Session_() as db:
        with pytest.raises(ValueError):
            audit.record(db, "x", target="t", outcome="maybe")
    assert _rows(Session_) == []


def test_record_keeps_the_frozen_call_shape():
    """AGENTS.md section 10: record(db, action, *, actor_id, target, outcome="success", details=None)."""
    import inspect

    params = inspect.signature(audit.record).parameters
    assert list(params)[:6] == ["db", "action", "actor_id", "target", "outcome", "details"]
    assert params["outcome"].default == "success" and params["details"].default is None
    assert all(params[p].kind is inspect.Parameter.KEYWORD_ONLY
               for p in ("actor_id", "target", "outcome", "details", "commit"))


# ---------- verify_chain() and SEC-08 ----------

def test_empty_chain_is_valid(Session_):
    assert _verify(Session_) == {"valid": True, "checked": 0, "first_bad_id": None,
                                 "head_hash": audit.GENESIS_HASH}


def test_intact_chain_verifies_and_reports_the_head(Session_):
    _write(Session_, 5)
    rows = _rows(Session_)
    assert _verify(Session_) == {"valid": True, "checked": 5, "first_bad_id": None,
                                 "head_hash": rows[-1].entry_hash}


@pytest.mark.parametrize("column, value", [
    ("details", '{"sku": "SKU-FAKE"}'),
    ("action", "item_update"),
    ("target", "item:999"),
    ("outcome", "failure"),
    ("actor_id", 1),
    ("created_at", "2020-01-01 00:00:00.000000"),
])
def test_sec08_altered_audit_row_fails_chain_verification(engine, Session_, users, column, value):
    """SEC-08: change one value in row 3 of 6 directly in the database."""
    ids = _write(Session_, 6, actor_id=users[A]["id"] if column != "actor_id" else None)
    assert _verify(Session_)["valid"]
    _sql(engine, f"UPDATE audit_logs SET {column} = :v WHERE id = :id", v=value, id=ids[2])

    result = _verify(Session_)
    assert result["valid"] is False
    assert result["first_bad_id"] == ids[2]
    assert result["checked"] == 3
    assert result["head_hash"] == _rows(Session_)[1].entry_hash  # last good row


def test_sec08_recomputing_the_altered_rows_own_hash_is_caught_at_the_next_row(engine, Session_):
    """An attacker who knows the formula fixes row 3's entry_hash; row 4 still points
    at the old one."""
    ids = _write(Session_, 5)
    rows = _rows(Session_)
    forged = audit.compute_hash(rows[2].prev_hash, audit.canonical_entry(
        created_at=rows[2].created_at, actor_id=None, action=rows[2].action, target=rows[2].target,
        outcome=rows[2].outcome, details={"sku": "SKU-FORGED"}))
    _sql(engine, "UPDATE audit_logs SET details = :d, entry_hash = :h WHERE id = :id",
         d='{"sku": "SKU-FORGED"}', h=forged, id=ids[2])
    result = _verify(Session_)
    assert (result["valid"], result["first_bad_id"]) == (False, ids[3])


def test_sec08_deleting_a_middle_row_is_detected(engine, Session_):
    ids = _write(Session_, 5)
    _sql(engine, "DELETE FROM audit_logs WHERE id = :id", id=ids[1])
    result = _verify(Session_)
    assert (result["valid"], result["first_bad_id"]) == (False, ids[2])


def test_sec08_swapping_two_rows_is_detected(engine, Session_):
    ids = _write(Session_, 4)
    _sql(engine, "UPDATE audit_logs SET id = -1 WHERE id = :a", a=ids[1])
    _sql(engine, "UPDATE audit_logs SET id = :a WHERE id = :b", a=ids[1], b=ids[2])
    _sql(engine, "UPDATE audit_logs SET id = :b WHERE id = -1", b=ids[2])
    result = _verify(Session_)
    assert (result["valid"], result["first_bad_id"]) == (False, ids[1])


def test_deleting_rows_from_the_end_is_not_visible_to_the_chain_alone(engine, Session_):
    """Documented limitation: a cut tail leaves a valid, shorter chain. The head hash
    kept outside the database (verify_audit --expect-head) is what catches it."""
    ids = _write(Session_, 4)
    _sql(engine, "DELETE FROM audit_logs WHERE id = :id", id=ids[-1])
    assert _verify(Session_)["valid"] is True


def test_a_range_is_checked_from_the_row_before_it(engine, Session_):
    ids = _write(Session_, 6)
    assert _verify(Session_, ids[2], ids[4])["checked"] == 3
    assert _verify(Session_, ids[2], ids[4])["valid"]
    _sql(engine, "UPDATE audit_logs SET target = 'x' WHERE id = :id", id=ids[5])
    assert _verify(Session_, ids[2], ids[4])["valid"]           # row 6 is outside the range
    assert _verify(Session_, ids[3])["first_bad_id"] == ids[5]  # open-ended range finds it
    _sql(engine, "UPDATE audit_logs SET target = 'x' WHERE id = :id", id=ids[1])
    # A range trusts the stored hash of the row just before it, so tampering BEFORE the
    # range is only found by a walk that includes that row (the default: whole chain).
    assert _verify(Session_, ids[2], ids[4])["valid"]
    assert _verify(Session_)["first_bad_id"] == ids[1]


# ---------- app.verify_audit (the script for SEC-08 evidence) ----------

def test_cli_ok_tampered_and_head_checks(engine, Session_, capsys):
    ids = _write(Session_, 4)
    assert verify_audit.main([], session_factory=Session_) == 0
    out = capsys.readouterr().out
    assert "OK - chain intact" in out and "rows checked : 4" in out
    head = _rows(Session_)[-1].entry_hash
    assert head in out

    _write(Session_, 1)  # new rows after the head was noted are fine
    assert verify_audit.main(["--expect-head", head.upper()], session_factory=Session_) == 0

    _sql(engine, "DELETE FROM audit_logs WHERE id >= :id", id=ids[-1])  # cut the tail
    assert verify_audit.main(["--expect-head", head], session_factory=Session_) == 1
    assert "HEAD MISSING" in capsys.readouterr().out

    _sql(engine, "UPDATE audit_logs SET outcome = 'failure' WHERE id = :id", id=ids[1])
    assert verify_audit.main([], session_factory=Session_) == 1
    assert f"TAMPERED - first broken row id = {ids[1]}" in capsys.readouterr().out


def test_cli_only_reads(Session_):
    _write(Session_, 2)
    verify_audit.main([], session_factory=Session_)
    assert len(_rows(Session_)) == 2


def test_cli_rejects_a_reversed_range(Session_):
    with pytest.raises(SystemExit) as e:
        verify_audit.main(["--from-id", "5", "--to-id", "2"], session_factory=Session_)
    assert e.value.code == 2


# ---------- GET /api/audit-logs ----------

@pytest.mark.parametrize("caller", CALLERS)
def test_list_permissions(client, users, caller):
    r = client.get("/api/audit-logs", headers=users[caller]["headers"])
    expected = 401 if caller == "anonymous" else (200 if caller in VIEW else 403)
    assert r.status_code == expected, r.text


def test_list_is_newest_first_with_every_field(client, users, Session_):
    _write(Session_, 3, actor_id=users[A]["id"])
    r = client.get("/api/audit-logs", headers=users[U]["headers"])
    body = r.json()
    assert body["total"] == 3 and body["page"] == 1
    assert [e["target"] for e in body["items"]] == ["item:3", "item:2", "item:1"]
    assert set(body["items"][0]) == {"id", "created_at", "actor_id", "action", "target", "outcome",
                                     "details", "prev_hash", "entry_hash"}
    assert body["items"][-1]["prev_hash"] == "0" * 64


def test_list_filters_and_paging(client, users, Session_):
    with Session_() as db:
        audit.record(db, "login_failure", target="ghost", outcome="failure")
        audit.record(db, "item_create", actor_id=users[A]["id"], target="item:1")
        audit.record(db, "item_create", actor_id=users[W]["id"], target="item:2")
    h = users[A]["headers"]
    get = lambda q: client.get(f"/api/audit-logs?{q}", headers=h).json()  # noqa: E731
    assert get("action=item_create")["total"] == 2
    assert get(f"actor_id={users[W]['id']}")["items"][0]["target"] == "item:2"
    assert get("outcome=failure")["items"][0]["action"] == "login_failure"
    assert get("target=item:1")["total"] == 1
    assert get("from=2000-01-01T00:00:00Z&to=2100-01-01T00:00:00Z")["total"] == 3
    assert get("from=2100-01-01T00:00:00Z")["total"] == 0
    page = get("page=2&page_size=2")
    assert page["total"] == 3 and len(page["items"]) == 1
    assert client.get("/api/audit-logs?outcome=maybe", headers=h).status_code == 422
    assert client.get("/api/audit-logs?from=yesterday", headers=h).status_code == 422


def test_there_is_no_route_that_changes_or_removes_audit_rows():
    for route in app.routes:
        path = getattr(route, "path", "")
        if path.startswith("/api/audit-logs"):
            assert route.methods <= {"GET", "POST", "HEAD"}
            if "POST" in route.methods:
                assert path == "/api/audit-logs/verify"


# ---------- POST /api/audit-logs/verify ----------

@pytest.mark.parametrize("caller", CALLERS)
def test_verify_permissions(client, users, caller):
    r = client.post("/api/audit-logs/verify", headers=users[caller]["headers"])
    expected = 401 if caller == "anonymous" else (200 if caller in VIEW else 403)
    assert r.status_code == expected, r.text


def test_verify_intact_chain_returns_200_and_is_audited_as_success(client, users, Session_):
    _write(Session_, 3)
    head = _rows(Session_)[-1].entry_hash
    r = client.post("/api/audit-logs/verify", headers=users[U]["headers"], json={})
    assert r.status_code == 200
    assert r.json() == {"valid": True, "checked": 3, "first_bad_id": None, "head_hash": head}
    last = _rows(Session_)[-1]
    assert (last.action, last.outcome, last.actor_id, last.target) == \
        ("audit_chain_verify", "success", users[U]["id"], "audit_log:chain")
    assert last.details["checked"] == 3 and last.prev_hash == head
    assert _verify(Session_)["valid"]  # the verify entry itself is chained


def test_sec08_verify_endpoint_reports_tampering_with_200_and_a_failure_entry(client, users, engine,
                                                                               Session_):
    ids = _write(Session_, 4)
    _sql(engine, "UPDATE audit_logs SET details = '{}' WHERE id = :id", id=ids[1])
    r = client.post("/api/audit-logs/verify", headers=users[A]["headers"])
    assert r.status_code == 200
    assert r.json()["valid"] is False and r.json()["first_bad_id"] == ids[1]
    last = _rows(Session_)[-1]
    assert (last.action, last.outcome) == ("audit_chain_verify", "failure")
    assert last.details["first_bad_id"] == ids[1]


def test_verify_range_and_validation(client, users, Session_):
    ids = _write(Session_, 4)
    h = users[A]["headers"]
    r = client.post("/api/audit-logs/verify", headers=h, json={"from_id": ids[1], "to_id": ids[2]})
    assert r.json()["checked"] == 2 and r.json()["valid"]
    assert client.post("/api/audit-logs/verify", headers=h, json={"from_id": 3, "to_id": 1}).status_code == 422
    assert client.post("/api/audit-logs/verify", headers=h, json={"from_id": 0}).status_code == 422
    assert client.post("/api/audit-logs/verify", headers=h, json={"repair": True}).status_code == 422


# ---------- the real endpoints write real, chained rows ----------

def test_login_failure_is_committed_even_though_the_request_fails(client, users, Session_):
    r = client.post("/api/auth/login", json={"username": "audit-field", "password": "wrong-password-xx"})
    assert r.status_code == 401
    rows = _rows(Session_)
    assert [(x.action, x.outcome, x.target) for x in rows] == [("login_failure", "failure", "audit-field")]
    assert "wrong-password-xx" not in json.dumps(rows[0].details)


def test_api_calls_build_one_valid_chain(client, users, Session_):
    client.post("/api/auth/login", json={"username": "audit-admin", "password": PW})
    client.post("/api/users", headers=users[A]["headers"],
                json={"username": "newbie", "password": "another-long-pass-1", "role": "field"})
    client.post("/api/auth/login", json={"username": "newbie", "password": "nope-nope-nope"})
    actions = [r.action for r in _rows(Session_)]
    assert actions == ["login_success", "user_create", "login_failure"]
    assert _verify(Session_)["valid"]
    assert all("another-long-pass-1" not in json.dumps(r.details) for r in _rows(Session_))


def test_seed_writes_its_audit_rows_in_its_one_transaction(Session_, monkeypatch):
    answers = iter([PW, PW])
    monkeypatch.setattr(seed.getpass, "getpass", lambda prompt="": next(answers))
    assert seed.main([], session_factory=Session_) == 0
    rows = _rows(Session_)
    assert [r.action for r in rows] == ["seed_user_create"] * 4
    assert _verify(Session_)["valid"]
    with Session_() as db:
        assert db.scalar(select(func.count()).select_from(User)) == 4


# ---------- concurrency (needs PostgreSQL) ----------
# Same pattern as test_inventory_concurrency.py. In-memory SQLite has one connection,
# so it cannot show a race; this test is skipped unless DATABASE_URL is PostgreSQL.
# WARNING: it LEAVES ROWS BEHIND (audit_logs is append-only): THREADS rows per run,
# action "conc_audit_test". Run it only on a migrated DEVELOPMENT database:
# It also verifies the WHOLE chain, so it fails on a database where the SEC-08 demo
# already altered a row: use a fresh one.
#     docker compose run --rm backend pytest app/tests/test_audit.py -v -k concurrent

ON_POSTGRES = settings.database_url.startswith("postgresql")
THREADS = 30


@pytest.mark.skipif(not ON_POSTGRES, reason="needs PostgreSQL: set DATABASE_URL to a migrated "
                                            "DEVELOPMENT database")
def test_concurrent_writers_never_chain_from_the_same_row():
    import threading
    import uuid

    from app.db.session import SessionLocal, engine

    tag = uuid.uuid4().hex[:10]
    barrier = threading.Barrier(THREADS)
    errors = []

    def worker(i):
        try:
            with SessionLocal() as db:
                barrier.wait(timeout=30)
                audit.record(db, "conc_audit_test", target=f"conc-{tag}-{i}", details={"i": i})
        except Exception as exc:  # pragma: no cover - reported below
            errors.append(repr(exc))

    engine.dispose()  # fresh pool sized for the threads below
    threads = [threading.Thread(target=worker, args=(i,)) for i in range(THREADS)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=60)
    assert errors == []

    with SessionLocal() as db:
        mine = db.scalars(select(AuditLog).where(AuditLog.target.like(f"conc-{tag}-%"))
                          .order_by(AuditLog.id)).all()
        assert len(mine) == THREADS
        # Every predecessor is used exactly once in the whole table: no fork in the chain.
        dup = db.execute(select(AuditLog.prev_hash).group_by(AuditLog.prev_hash)
                         .having(func.count() > 1)).all()
        assert dup == []
        result = audit.verify_chain(db)
    assert result["valid"], result
