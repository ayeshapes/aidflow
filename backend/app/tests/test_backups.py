"""Encrypted backups and restore checks (ticket W-04; decision D16 as revised; SEC-12 groundwork).

Runs on SQLite with fake pg_dump streams: the file format, AES-256-GCM, both hashes,
the backups row, the manifest, the audit entries and the scratch comparison are all
tested here. The real pg_dump -> encrypt -> pg_restore round trip needs the Docker
stack and is run by scripts/restore.sh (evidence: documentation/evidence/W-04/).
"""
import io
import json
import os
import stat
from pathlib import Path

import pytest
from sqlalchemy import create_engine, func, select, text
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import backup as cli
from app.core.config import settings
from app.core.security import hash_password
from app.db.base import Base
from app.models import Beneficiary, User
from app.models.audit_log import AuditLog
from app.models.backup import Backup
from app.services import audit, backups, crypto
from app.services.backups import BackupError, DUMP_OK_SENTINEL

KEY_HEX = "11" * 32
OTHER_KEY_HEX = "22" * 32
DUMP = b"PGDMP" + bytes(range(256)) * 50 + b"end-of-fake-dump"


def piped(dump: bytes = DUMP) -> io.BytesIO:
    """What backup.sh sends: the dump, then the OK sentinel."""
    return io.BytesIO(dump + DUMP_OK_SENTINEL)


class Chunky(io.RawIOBase):
    """A pipe that hands out a few bytes per read, like a real one can."""
    def __init__(self, data: bytes, size: int = 7):
        self.data, self.size = data, size

    def readable(self):
        return True

    def read(self, n=-1):
        out, self.data = self.data[:self.size], self.data[self.size:]
        return out


# ---------- fixtures ----------

@pytest.fixture(autouse=True)
def backup_settings(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "backup_key", KEY_HEX)
    monkeypatch.setattr(settings, "backup_dir", str(tmp_path / "backups"))
    return tmp_path / "backups"


def _engine():
    eng = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    Base.metadata.create_all(eng)
    return eng


@pytest.fixture
def engine():
    eng = _engine()
    yield eng
    eng.dispose()


@pytest.fixture
def Session_(engine):
    return sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


@pytest.fixture
def users(Session_):
    out = {}
    with Session_() as db:
        for role in ("admin", "warehouse", "field", "auditor"):
            u = User(username=f"bk-{role}", password_hash=hash_password("correct-horse-battery-1"),
                     role=role, is_active=True)
            db.add(u)
            db.commit()
            out[role] = u.id
        inactive = User(username="bk-old-admin", password_hash=hash_password("correct-horse-battery-1"),
                        role="admin", is_active=False)
        db.add(inactive)
        db.commit()
    return out


@pytest.fixture
def data(Session_, users):
    """A few audited rows and encrypted beneficiaries, like a small live database."""
    with Session_() as db:
        for i in range(3):
            b = Beneficiary(full_name_enc=crypto.encrypt_field(f"Synthetic {i}", context="beneficiaries.full_name"),
                            region="Test", registered_by=users["field"], assigned_officer_id=users["field"])
            db.add(b)
            db.commit()
            audit.record(db, "beneficiary_register", actor_id=users["field"], target=f"beneficiary:{b.id}")
    return users


def make_backup(Session_, actor_id, stream=None):
    with Session_() as db:
        return backups.create_backup(db, stream or piped(), actor_id=actor_id)


def copy_db(src_engine):
    """A 'scratch database' with exactly the same rows (what pg_restore produces)."""
    dst = _engine()
    with src_engine.connect() as s, dst.begin() as d:
        for t in Base.metadata.sorted_tables:
            rows = [dict(r._mapping) for r in s.execute(t.select())]
            if rows:
                d.execute(t.insert(), rows)
    return dst


# ---------- key ----------

def test_key_is_64_hex_characters():
    assert backups.decode_backup_key(KEY_HEX) == bytes.fromhex(KEY_HEX)
    assert backups.decode_backup_key("  " + KEY_HEX.upper() + "\n") == bytes.fromhex(KEY_HEX)


@pytest.mark.parametrize("bad", ["", None, "test-only-key", "11" * 31, "11" * 33, "zz" * 32,
                                 "ERERERERERERERERERERERERERERERERERERERERERE="])
def test_bad_key_is_refused_without_echoing_it(bad):
    with pytest.raises(BackupError) as exc:
        backups.decode_backup_key(bad)
    assert "openssl rand -hex 32" in str(exc.value)
    if bad:
        assert bad.strip() not in str(exc.value)


def test_bad_key_refuses_before_reading_the_dump(Session_, users, monkeypatch):
    monkeypatch.setattr(settings, "backup_key", "CHANGE_ME")
    stream = piped()
    with Session_() as db, pytest.raises(BackupError):
        backups.create_backup(db, stream, actor_id=users["admin"])
    assert stream.tell() == 0


# ---------- file format and AES-256-GCM ----------

def _encrypt(dump=DUMP, key=KEY_HEX, name="aidflow_20261209T101500Z.pgdump.enc", sentinel=True):
    from datetime import datetime, timezone
    out = io.BytesIO()
    header = backups.make_header(filename=name, created_at=datetime(2026, 12, 9, 10, 15, tzinfo=timezone.utc))
    src = io.BytesIO(dump + (DUMP_OK_SENTINEL if sentinel else b""))
    info = backups.encrypt_stream(src, out, key=bytes.fromhex(key), header=header, expect_sentinel=sentinel)
    return out.getvalue(), info


def _decrypt(blob, key=KEY_HEX):
    out = io.BytesIO()
    info = backups.decrypt_stream(io.BytesIO(blob), out, key=bytes.fromhex(key))
    return out.getvalue(), info


def test_round_trip_strips_the_sentinel_and_hashes_the_dump():
    import hashlib
    blob, info = _encrypt()
    assert info == {"dump_sha256": hashlib.sha256(DUMP).hexdigest(), "dump_bytes": len(DUMP)}
    plain, dinfo = _decrypt(blob)
    assert plain == DUMP
    assert dinfo["dump_sha256"] == info["dump_sha256"]
    assert dinfo["header"]["filename"] == "aidflow_20261209T101500Z.pgdump.enc"


def test_file_layout_and_no_plaintext_inside():
    blob, _ = _encrypt()
    assert blob.startswith(backups.MAGIC)
    header_line = blob[len(backups.MAGIC):].split(b"\n", 1)[0]
    header = json.loads(header_line)
    assert header == {"alg": "AES-256-GCM", "context": "backups", "created_at": "2026-12-09T10:15:00Z",
                      "filename": "aidflow_20261209T101500Z.pgdump.enc", "format": 1, "key_version": "v1"}
    body_len = len(blob) - len(backups.MAGIC) - len(header_line) - 1
    assert body_len == backups.NONCE_BYTES + len(DUMP) + backups.TAG_BYTES
    assert b"PGDMP" not in blob and b"end-of-fake-dump" not in blob


def test_same_dump_twice_gives_different_files():
    assert _encrypt()[0] != _encrypt()[0]  # random nonce


def test_tiny_reads_from_a_pipe_work():
    from datetime import datetime, timezone
    out = io.BytesIO()
    header = backups.make_header(filename="aidflow_20261209T101500Z.pgdump.enc",
                                 created_at=datetime.now(timezone.utc))
    info = backups.encrypt_stream(Chunky(DUMP + DUMP_OK_SENTINEL), out, key=bytes.fromhex(KEY_HEX),
                                  header=header)
    assert info["dump_bytes"] == len(DUMP)
    assert _decrypt(out.getvalue())[0] == DUMP


@pytest.mark.parametrize("stream,msg", [
    (DUMP, "did not finish"),                                   # pg_dump failed: no sentinel
    (DUMP[:1000], "did not finish"),                            # pipe cut half way
    (DUMP + DUMP_OK_SENTINEL[:-1], "did not finish"),
    (b"", "not a pg_dump"),
    (DUMP_OK_SENTINEL, "not a pg_dump"),
    (b"-- PostgreSQL database dump\nSELECT 1;" + DUMP_OK_SENTINEL, "not a pg_dump"),  # plain format
    (b"pg_dump: error: connection failed\n", "not a pg_dump"),
])
def test_incomplete_or_wrong_input_is_refused(stream, msg):
    from datetime import datetime, timezone
    header = backups.make_header(filename="aidflow_20261209T101500Z.pgdump.enc",
                                 created_at=datetime.now(timezone.utc))
    with pytest.raises(BackupError, match=msg):
        backups.encrypt_stream(io.BytesIO(stream), io.BytesIO(), key=bytes.fromhex(KEY_HEX), header=header)


@pytest.mark.parametrize("where", ["header", "nonce", "body", "tag"])
def test_any_changed_byte_fails_decryption(where):
    blob = bytearray(_encrypt()[0])
    header_end = blob.index(b"\n", len(backups.MAGIC)) + 1
    pos = {"header": header_end - 5, "nonce": header_end + 3,
           "body": header_end + 12 + 500, "tag": len(blob) - 3}[where]
    blob[pos] ^= 0x01
    with pytest.raises(BackupError):
        _decrypt(bytes(blob))


def test_renaming_inside_the_header_fails_decryption():
    blob = _encrypt()[0]
    forged = blob.replace(b"aidflow_20261209T101500Z", b"aidflow_20261209T101501Z", 1)
    with pytest.raises(BackupError, match="decryption failed"):
        _decrypt(forged)


def test_wrong_key_and_truncation_fail():
    blob = _encrypt()[0]
    with pytest.raises(BackupError, match="decryption failed"):
        _decrypt(blob, key=OTHER_KEY_HEX)
    with pytest.raises(BackupError):
        _decrypt(blob[:-20])
    with pytest.raises(BackupError, match="truncated"):
        _decrypt(blob[:blob.index(b"\n", len(backups.MAGIC)) + 5])
    with pytest.raises(BackupError, match="magic"):
        _decrypt(b"PGDMP" + blob)


def test_unknown_format_or_key_version_is_refused():
    blob = _encrypt()[0]
    with pytest.raises(BackupError, match="format"):
        _decrypt(blob.replace(b'"format":1', b'"format":2', 1))
    with pytest.raises(BackupError, match="key version"):
        _decrypt(blob.replace(b'"key_version":"v1"', b'"key_version":"v9"', 1))


@pytest.mark.parametrize("name", [
    "../etc/passwd", "/data/backups/aidflow_20261209T101500Z.pgdump.enc",
    "aidflow_20261209T101500Z.pgdump.enc.json", "aidflow_20261209T101500Z.pgdump.enc/",
    "aidflow_2026120T101500Z.pgdump.enc", "x.pgdump.enc", "", "aidflow_20261209T101500Z.pgdump.enc\n",
])
def test_only_server_generated_names_are_accepted(name):
    with pytest.raises(BackupError):
        backups.check_filename(name)


def test_valid_names():
    for name in ("aidflow_20261209T101500Z.pgdump.enc", "aidflow_20261209T101500Z-2.pgdump.enc"):
        assert backups.check_filename(name) == name


@pytest.mark.parametrize("name", ["aidflow", "x", "Bad", "a-b", "a;drop", "1abc", "a" * 64, ""])
def test_scratch_db_name_rules(name):
    with pytest.raises(BackupError):
        backups.check_scratch_db(name, "aidflow")


# ---------- create ----------

def test_create_writes_file_manifest_row_and_audit(Session_, data, backup_settings):
    result = make_backup(Session_, data["admin"])
    path = backup_settings / result["filename"]
    assert path.is_file() and not list(backup_settings.glob("*.partial"))
    assert result["encrypted_sha256"] == backups.sha256_file(path)
    assert result["encrypted_bytes"] == path.stat().st_size
    if os.name == "posix":
        assert stat.S_IMODE(path.stat().st_mode) == 0o600
        assert stat.S_IMODE((backup_settings / (result["filename"] + ".json")).stat().st_mode) == 0o600

    manifest = json.loads((backup_settings / (result["filename"] + ".json")).read_text())
    assert manifest["dump_sha256"] == result["dump_sha256"]
    assert manifest["tables"]["beneficiaries"] == {"rows": 3, "max_id": 3}
    # counted before the backup's own row and audit entry were written
    assert manifest["tables"]["backups"]["rows"] == 0
    assert manifest["tables"]["audit_logs"]["rows"] == 3
    assert manifest["audit_head"]["id"] == 3
    text_ = json.dumps(manifest)
    assert KEY_HEX not in text_ and "Synthetic" not in text_

    with Session_() as db:
        row = db.scalar(select(Backup))
        assert (row.filename, row.status, row.sha256, row.size_bytes, row.key_version, row.created_by) == (
            result["filename"], "completed", result["encrypted_sha256"], result["encrypted_bytes"], "v1",
            data["admin"])
        assert row.completed_at is not None and row.error is None
        entry = db.scalar(select(AuditLog).order_by(AuditLog.id.desc()))
        assert (entry.action, entry.outcome, entry.target, entry.actor_id) == (
            "backup_create", "success", f"backup:{row.id}", data["admin"])
        assert entry.details["sha256"] == row.sha256
        assert entry.details["rows"]["beneficiaries"] == 3
        assert KEY_HEX not in json.dumps(entry.details)
        assert audit.verify_chain(db)["valid"]


def test_failed_dump_leaves_no_file_and_records_failure(Session_, users, backup_settings):
    with Session_() as db, pytest.raises(BackupError, match="did not finish"):
        backups.create_backup(db, io.BytesIO(DUMP), actor_id=users["admin"])
    assert list(backup_settings.iterdir()) == []
    with Session_() as db:
        row = db.scalar(select(Backup))
        assert row.status == "failed" and row.sha256 is None and "did not finish" in row.error
        entry = db.scalar(select(AuditLog).order_by(AuditLog.id.desc()))
        assert (entry.action, entry.outcome, entry.target) == ("backup_create", "failure", f"backup:{row.id}")


def test_two_backups_in_the_same_second_get_different_names(Session_, users, monkeypatch):
    from datetime import datetime, timezone
    fixed = datetime(2026, 12, 9, 10, 15, tzinfo=timezone.utc)

    class FixedDT(datetime):
        @classmethod
        def now(cls, tz=None):
            return fixed

    monkeypatch.setattr(backups, "datetime", FixedDT)
    a = make_backup(Session_, users["admin"])["filename"]
    b = make_backup(Session_, users["admin"])["filename"]
    assert a == "aidflow_20261209T101500Z.pgdump.enc"
    assert b == "aidflow_20261209T101500Z-1.pgdump.enc"


# ---------- verify ----------

def test_verify_ok_and_audited(Session_, data):
    name = make_backup(Session_, data["admin"])["filename"]
    with Session_() as db:
        result = backups.verify_backup(db, name, actor_id=data["admin"])
        assert result["ok"] and result["hash_match"] and result["decrypts"] and result["dump_hash_match"]
        assert result["expected_from"] == "database"
        entry = db.scalar(select(AuditLog).order_by(AuditLog.id.desc()))
        assert (entry.action, entry.outcome) == ("backup_verify", "success")


def test_verify_detects_a_changed_file(Session_, data, backup_settings):
    name = make_backup(Session_, data["admin"])["filename"]
    path = backup_settings / name
    blob = bytearray(path.read_bytes())
    blob[-100] ^= 1
    path.write_bytes(bytes(blob))
    with Session_() as db:
        result = backups.verify_backup(db, name, actor_id=data["admin"])
        assert not result["ok"] and not result["hash_match"] and not result["decrypts"]
        assert "does not match" in result["error"]
        entry = db.scalar(select(AuditLog).order_by(AuditLog.id.desc()))
        assert (entry.action, entry.outcome) == ("backup_verify", "failure")


def test_verify_without_database_row_uses_the_manifest(Session_, data, backup_settings):
    """Disaster case: the live database (and its backups row) is gone."""
    name = make_backup(Session_, data["admin"])["filename"]
    fresh = sessionmaker(bind=_engine(), autoflush=False)
    with fresh() as db:
        result = backups.verify_backup(db, name, actor_id=None)
        assert result["ok"] and result["expected_from"] == "manifest" and result["backup_id"] is None
        assert db.scalar(select(AuditLog.target)) == f"backup:{name}"


def test_verify_with_wrong_key_fails(Session_, data, monkeypatch):
    name = make_backup(Session_, data["admin"])["filename"]
    monkeypatch.setattr(settings, "backup_key", OTHER_KEY_HEX)
    with Session_() as db:
        result = backups.verify_backup(db, name, actor_id=data["admin"])
    assert result["hash_match"] and not result["decrypts"] and not result["ok"]


def test_verify_refuses_failed_or_missing(Session_, users, backup_settings):
    with Session_() as db:
        with pytest.raises(BackupError):
            backups.create_backup(db, io.BytesIO(b"nope"), actor_id=users["admin"])
        failed = db.scalar(select(Backup.filename))
        assert "not 'completed'" in backups.verify_backup(db, failed, actor_id=users["admin"])["error"]
        missing = backups.verify_backup(db, "aidflow_20200101T000000Z.pgdump.enc", actor_id=users["admin"])
        assert not missing["ok"] and "not found" in missing["error"]


def test_decrypt_to_gives_back_the_dump(Session_, data):
    name = make_backup(Session_, data["admin"])["filename"]
    out = io.BytesIO()
    backups.decrypt_to(name, out)
    assert out.getvalue() == DUMP


# ---------- restore check ----------

def test_check_restore_matches_an_identical_copy(engine, Session_, data):
    name = make_backup(Session_, data["admin"])["filename"]
    # the scratch copy is made from the backup moment: drop the backup's own writes
    scratch_engine = copy_db(engine)
    with scratch_engine.begin() as c:
        c.execute(text("DELETE FROM audit_logs WHERE id > 3"))
        c.execute(text("DELETE FROM backups"))
    with Session_() as db, sessionmaker(bind=scratch_engine)() as scratch:
        result = backups.check_restore(db, scratch, name, actor_id=data["admin"], scratch_db="scratch_x",
                                       steps={"pg_restore": 1.5})
    assert result["ok"], result["error"]
    assert result["mismatched_tables"] == [] and result["rows_expected"] == result["rows_restored"]
    assert result["audit_chain_valid"] and result["audit_head_match"] and result["beneficiary_decrypts"]
    # the live database has the backup row + 1 audit entry more than the backup
    assert result["rows_added_since_backup"] == {"audit_logs": 1, "backups": 1}
    assert set(result["steps_seconds"]) == {"pg_restore", "check"}
    with Session_() as db:
        entry = db.scalar(select(AuditLog).order_by(AuditLog.id.desc()))
        assert (entry.action, entry.outcome) == ("backup_restore", "success")
        assert entry.details["mode"] == "scratch" and entry.details["steps_seconds"]["pg_restore"] == 1.5
    scratch_engine.dispose()


def test_check_restore_reports_missing_rows_and_broken_chain(engine, Session_, data):
    name = make_backup(Session_, data["admin"])["filename"]
    scratch_engine = copy_db(engine)
    with scratch_engine.begin() as c:
        c.execute(text("DELETE FROM audit_logs WHERE id > 3"))
        c.execute(text("DELETE FROM backups"))
        c.execute(text("DELETE FROM beneficiaries WHERE id = 2"))
        c.execute(text("UPDATE audit_logs SET target = 'x' WHERE id = 2"))
    with Session_() as db, sessionmaker(bind=scratch_engine)() as scratch:
        result = backups.check_restore(db, scratch, name, actor_id=data["admin"], scratch_db="scratch_x")
    assert not result["ok"]
    assert [m["table"] for m in result["mismatched_tables"]] == ["beneficiaries"]
    assert result["audit_chain_valid"] is False
    assert "differ" in result["error"] and "broken at id 2" in result["error"]
    with Session_() as db:
        entry = db.scalar(select(AuditLog).order_by(AuditLog.id.desc()))
        assert (entry.action, entry.outcome) == ("backup_restore", "failure")
        assert entry.details["mismatched_tables"] == ["beneficiaries"]
    scratch_engine.dispose()


def test_check_restore_flags_a_cut_audit_chain(engine, Session_, data):
    name = make_backup(Session_, data["admin"])["filename"]
    scratch_engine = copy_db(engine)
    with scratch_engine.begin() as c:
        c.execute(text("DELETE FROM audit_logs WHERE id > 2"))   # head row cut off
        c.execute(text("DELETE FROM backups"))
    with Session_() as db, sessionmaker(bind=scratch_engine)() as scratch:
        result = backups.check_restore(db, scratch, name, actor_id=data["admin"], scratch_db="scratch_x")
    assert not result["ok"] and result["audit_chain_valid"] and not result["audit_head_match"]
    scratch_engine.dispose()


def test_check_restore_spots_a_field_key_mismatch(engine, Session_, data, monkeypatch):
    name = make_backup(Session_, data["admin"])["filename"]
    scratch_engine = copy_db(engine)
    with scratch_engine.begin() as c:
        c.execute(text("DELETE FROM audit_logs WHERE id > 3"))
        c.execute(text("DELETE FROM backups"))
    monkeypatch.setattr(settings, "field_encryption_key", "AgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgI=")
    with Session_() as db, sessionmaker(bind=scratch_engine)() as scratch:
        result = backups.check_restore(db, scratch, name, actor_id=data["admin"], scratch_db="scratch_x")
    assert result["beneficiary_decrypts"] is False and not result["ok"]
    scratch_engine.dispose()


def test_check_restore_records_a_failed_step(Session_, data):
    name = make_backup(Session_, data["admin"])["filename"]
    with Session_() as db:
        result = backups.check_restore(db, None, name, actor_id=data["admin"], scratch_db="scratch_x",
                                       failed_step="pg_restore", steps={"pg_restore": 0.4})
        assert not result["ok"] and "pg_restore" in result["error"]
        entry = db.scalar(select(AuditLog).order_by(AuditLog.id.desc()))
        assert (entry.action, entry.outcome) == ("backup_restore", "failure")


def test_latest_completed_skips_failed(Session_, users):
    first = make_backup(Session_, users["admin"])["filename"]
    with Session_() as db:
        with pytest.raises(BackupError):
            backups.create_backup(db, io.BytesIO(b"x"), actor_id=users["admin"])
        assert backups.latest_completed(db) == first


# ---------- CLI (python -m app.backup) ----------

class Out(io.BytesIO):
    def __init__(self, tty=False):
        super().__init__()
        self._tty = tty

    def isatty(self):
        return self._tty


def run_cli(Session_, argv, stdin=b"", tty=False, scratch_factory=None):
    out = Out(tty)
    code = cli.main(argv, session_factory=Session_, stdin=io.BytesIO(stdin), stdout=out,
                    scratch_factory=scratch_factory)
    return code, out.getvalue()


def test_cli_create_verify_list_latest(Session_, users, capsys):
    code, _ = run_cli(Session_, ["create", "--actor", "bk-admin"], stdin=DUMP + DUMP_OK_SENTINEL)
    assert code == 0
    printed = capsys.readouterr().out
    assert "RESULT         : OK" in printed and KEY_HEX not in printed
    with Session_() as db:
        name = db.scalar(select(Backup.filename))
    assert run_cli(Session_, ["verify", "--actor", "bk-admin", name])[0] == 0
    assert "OK - backup verified" in capsys.readouterr().out
    assert run_cli(Session_, ["latest"])[0] == 0
    assert capsys.readouterr().out.strip() == name
    assert run_cli(Session_, ["list", "--json"])[0] == 0
    listed = json.loads(capsys.readouterr().out)["backups"]
    assert listed[0]["filename"] == name and listed[0]["file_present"] is True


def test_cli_create_failure_exit_1(Session_, users, capsys):
    assert run_cli(Session_, ["create", "--actor", "bk-admin"], stdin=DUMP)[0] == 1
    assert "did not finish" in capsys.readouterr().err


@pytest.mark.parametrize("actor", ["bk-warehouse", "bk-field", "bk-auditor", "bk-old-admin", "nobody"])
def test_cli_actor_must_hold_manage_backups(Session_, users, actor, capsys):
    stdin = DUMP + DUMP_OK_SENTINEL
    assert run_cli(Session_, ["create", "--actor", actor], stdin=stdin)[0] == 2
    assert "manage_backups" in capsys.readouterr().err
    with Session_() as db:
        assert db.scalar(select(func.count()).select_from(Backup)) == 0


def test_cli_decrypt_refuses_a_terminal_and_streams_to_a_pipe(Session_, users):
    run_cli(Session_, ["create", "--actor", "bk-admin"], stdin=DUMP + DUMP_OK_SENTINEL)
    with Session_() as db:
        name = db.scalar(select(Backup.filename))
    assert run_cli(Session_, ["decrypt", name], tty=True) == (2, b"")
    assert run_cli(Session_, ["decrypt", name]) == (0, DUMP)


def test_cli_rejects_bad_file_and_scratch_names(Session_, users, capsys):
    assert run_cli(Session_, ["verify", "--actor", "bk-admin", "../x"])[0] == 2
    assert run_cli(Session_, ["decrypt", "../x"])[0] == 1
    run_cli(Session_, ["create", "--actor", "bk-admin"], stdin=DUMP + DUMP_OK_SENTINEL)
    with Session_() as db:
        name = db.scalar(select(Backup.filename))
    for bad in ["Bad-Name", "x"]:
        assert run_cli(Session_, ["check", "--actor", "bk-admin", "--scratch-db", bad, name])[0] == 2


def test_cli_check_and_json(engine, Session_, data, capsys):
    run_cli(Session_, ["create", "--actor", "bk-admin"], stdin=DUMP + DUMP_OK_SENTINEL)
    capsys.readouterr()
    with Session_() as db:
        name = db.scalar(select(Backup.filename))
    scratch_engine = copy_db(engine)
    with scratch_engine.begin() as c:
        c.execute(text("DELETE FROM audit_logs WHERE id > 3"))
        c.execute(text("DELETE FROM backups"))
    factory = sessionmaker(bind=scratch_engine)
    code, _ = run_cli(Session_, ["check", "--actor", "bk-admin", "--scratch-db", "aidflow_restore_check",
                                 "--step", "verify=1.25", "--step", "pg_restore=2", "--json", name],
                      scratch_factory=factory)
    assert code == 0
    result = json.loads(capsys.readouterr().out)
    assert result["ok"] and result["steps_seconds"]["verify"] == 1.25 and "check" in result["steps_seconds"]
    with scratch_engine.begin() as c:
        c.execute(text("DELETE FROM beneficiaries WHERE id = 1"))
    code, _ = run_cli(Session_, ["check", "--actor", "bk-admin", "--scratch-db", "aidflow_restore_check", name],
                      scratch_factory=factory)
    assert code == 1
    assert "DIFFERS beneficiaries" in capsys.readouterr().out
    scratch_engine.dispose()


def test_cli_check_refuses_the_live_database(Session_, users, monkeypatch, capsys):
    monkeypatch.setattr(settings, "database_url", "postgresql+psycopg2://u:p@db:5432/aidflow")
    run_cli(Session_, ["create", "--actor", "bk-admin"], stdin=DUMP + DUMP_OK_SENTINEL)
    with Session_() as db:
        name = db.scalar(select(Backup.filename))
    assert run_cli(Session_, ["check", "--actor", "bk-admin", "--scratch-db", "aidflow", name])[0] == 2
    assert "live database" in capsys.readouterr().err


def test_bad_step_value(Session_, users):
    with pytest.raises(SystemExit):
        cli._steps(["verify=abc"])


def test_settings_default_backup_dir():
    from app.core.config import Settings
    assert Settings.model_fields["backup_dir"].default == "/data/backups"


def test_spot_check_skips_test_placeholder_rows(Session_, users):
    from app.models.beneficiary import Beneficiary

    with Session_() as db:
        for token in ("v1:placeholder", crypto.encrypt_field("Synthetic", context="beneficiaries.full_name")):
            db.add(Beneficiary(full_name_enc=token, region="Test Region", household_size=1,
                               registered_by=next(iter(users.values()))))
            db.commit()
        assert backups._spot_check_beneficiary(db) is True
