"""Tests for app/seed.py (python -m app.seed [--demo-data]).

getpass is monkeypatched. The test password is generated at run time with
secrets, so no password (or hash) is written into this file.
"""
import secrets

import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import seed
from app.core.security import verify_password
from app.db.base import Base
from app.models import Donor, InventoryItem, Supplier, User


@pytest.fixture
def session_factory():
    engine = create_engine(
        "sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False}
    )
    Base.metadata.create_all(engine)
    yield sessionmaker(bind=engine, autoflush=False)
    engine.dispose()


@pytest.fixture
def password():
    # 24 random URL-safe characters: satisfies the 12..72 byte policy.
    return secrets.token_urlsafe(18)


def _answer(monkeypatch, *answers):
    """Make getpass.getpass return `answers` in order; record each prompt."""
    prompts = []
    queue = list(answers)

    def fake_getpass(prompt="Password: "):
        prompts.append(prompt)
        if not queue:
            raise AssertionError("getpass called more times than expected")
        return queue.pop(0)

    monkeypatch.setattr(seed.getpass, "getpass", fake_getpass)
    return prompts


def _count(factory, model):
    with factory() as db:
        return db.scalar(select(func.count()).select_from(model))


def _snapshot(factory):
    """Every seeded row, as plain tuples, to prove a second run changes nothing."""
    with factory() as db:
        return (
            [(u.id, u.username, u.password_hash, u.role, u.is_active)
             for u in db.scalars(select(User).order_by(User.id))],
            [(d.id, d.display_name, d.donor_type, d.email, d.status, d.created_by)
             for d in db.scalars(select(Donor).order_by(Donor.id))],
            [(s.id, s.name, s.contact_name, s.status, s.created_by)
             for s in db.scalars(select(Supplier).order_by(Supplier.id))],
            [(i.id, i.sku, i.name, i.unit, i.quantity_on_hand, i.reorder_level, i.status)
             for i in db.scalars(select(InventoryItem).order_by(InventoryItem.id))],
        )


# --------------------------------------------------------------------------- users

def test_creates_one_active_user_per_role(monkeypatch, session_factory, password):
    _answer(monkeypatch, password, password)
    assert seed.main([], session_factory=session_factory) == 0

    with session_factory() as db:
        users = {u.username: u for u in db.scalars(select(User))}
    assert {name: u.role for name, u in users.items()} == {
        "admin1": "admin", "warehouse1": "warehouse", "field1": "field", "auditor1": "auditor",
    }
    for user in users.values():
        assert user.is_active
        # Stored as a bcrypt hash of the typed password, never the password itself.
        assert user.password_hash != password
        assert user.password_hash.startswith("$2")
        assert verify_password(password, user.password_hash)


def test_without_demo_flag_adds_no_demo_data(monkeypatch, session_factory, password):
    _answer(monkeypatch, password, password)
    seed.main([], session_factory=session_factory)
    assert _count(session_factory, Donor) == 0
    assert _count(session_factory, Supplier) == 0
    assert _count(session_factory, InventoryItem) == 0


def test_password_is_read_with_getpass_and_never_printed(
    monkeypatch, session_factory, password, capsys
):
    prompts = _answer(monkeypatch, password, password)
    seed.main([], session_factory=session_factory)
    assert len(prompts) == 2  # password + repeat, both hidden
    out = capsys.readouterr()
    assert password not in out.out + out.err
    with session_factory() as db:
        for h in db.scalars(select(User.password_hash)):
            assert h not in out.out + out.err


def test_password_mismatch_creates_nothing(monkeypatch, session_factory, password):
    _answer(monkeypatch, password, password + "x")
    assert seed.main([], session_factory=session_factory) == 1
    assert _count(session_factory, User) == 0


@pytest.mark.parametrize("bad", ["short", " " * 20, "a" * 73, "é" * 37])
def test_password_policy_is_enforced(monkeypatch, session_factory, bad, capsys):
    _answer(monkeypatch, bad, bad)
    assert seed.main([], session_factory=session_factory) == 1
    assert _count(session_factory, User) == 0
    out = capsys.readouterr().out
    assert "Invalid password" in out
    assert bad.strip() == "" or bad not in out  # the rejected value is not echoed


@pytest.mark.parametrize("exc", [EOFError, KeyboardInterrupt])
def test_cancel_at_prompt_creates_nothing(monkeypatch, session_factory, exc):
    def cancel(prompt=""):
        raise exc

    monkeypatch.setattr(seed.getpass, "getpass", cancel)
    assert seed.main([], session_factory=session_factory) == 1
    assert _count(session_factory, User) == 0


def test_policy_is_checked_with_validate_password_policy(monkeypatch, session_factory, password):
    calls = []
    real = seed.validate_password_policy

    def spy(value):
        calls.append(True)
        return real(value)

    monkeypatch.setattr(seed, "validate_password_policy", spy)
    _answer(monkeypatch, password, password)
    seed.main([], session_factory=session_factory)
    assert calls


def test_second_run_changes_nothing_and_does_not_prompt(monkeypatch, session_factory, password):
    _answer(monkeypatch, password, password)
    seed.main([], session_factory=session_factory)
    before = _snapshot(session_factory)

    prompts = _answer(monkeypatch)  # any getpass call would fail the test
    assert seed.main([], session_factory=session_factory) == 0
    assert prompts == []
    assert _snapshot(session_factory) == before


def test_existing_user_is_left_untouched(monkeypatch, session_factory, password):
    """A pre-existing account (any role, any password) is never overwritten."""
    other = secrets.token_urlsafe(18)
    _answer(monkeypatch, other, other)
    seed.main([], session_factory=session_factory)
    with session_factory() as db:
        field = db.scalar(select(User).where(User.username == "field1"))
        field.role = "auditor"
        field.is_active = False
        db.commit()
    before = _snapshot(session_factory)

    _answer(monkeypatch, password, password)
    seed.main([], session_factory=session_factory)
    assert _snapshot(session_factory) == before


def test_only_missing_users_are_created(monkeypatch, session_factory, password):
    _answer(monkeypatch, password, password)
    seed.main([], session_factory=session_factory)
    with session_factory() as db:
        kept = {u.username: u.password_hash for u in db.scalars(select(User))}
        db.delete(db.scalar(select(User).where(User.username == "auditor1")))  # test setup only
        db.commit()

    _answer(monkeypatch, password, password)
    assert seed.main([], session_factory=session_factory) == 0
    with session_factory() as db:
        now = {u.username: u.password_hash for u in db.scalars(select(User))}
    assert set(now) == set(kept)
    for name in ("admin1", "warehouse1", "field1"):
        assert now[name] == kept[name]


def test_each_created_user_is_audited_without_secrets(monkeypatch, session_factory, password):
    events = []
    monkeypatch.setattr(seed.audit, "record", lambda db, action, **kw: events.append((action, kw)))
    _answer(monkeypatch, password, password)
    seed.main([], session_factory=session_factory)

    created = [kw["target"] for action, kw in events if action == "seed_user_create"]
    assert sorted(created) == ["admin1", "auditor1", "field1", "warehouse1"]
    assert password not in repr(events)


# --------------------------------------------------------------------------- demo data

def test_demo_data_counts_and_zero_stock(monkeypatch, session_factory, password):
    _answer(monkeypatch, password, password)
    assert seed.main(["--demo-data"], session_factory=session_factory) == 0

    assert _count(session_factory, Donor) == 3
    assert _count(session_factory, Supplier) == 3
    assert _count(session_factory, InventoryItem) == 5
    with session_factory() as db:
        admin_id = db.scalar(select(User.id).where(User.username == "admin1"))
        for item in db.scalars(select(InventoryItem)):
            assert item.quantity_on_hand == 0
            assert isinstance(item.quantity_on_hand, int)
            assert item.status == "active"
        for row in [*db.scalars(select(Donor)), *db.scalars(select(Supplier))]:
            assert row.created_by == admin_id
            assert row.status == "active"


def test_demo_data_is_visibly_synthetic(monkeypatch, session_factory, password):
    _answer(monkeypatch, password, password)
    seed.main(["--demo-data"], session_factory=session_factory)
    with session_factory() as db:
        for donor in db.scalars(select(Donor)):
            assert "(synthetic)" in donor.display_name
            # Reserved example domain (RFC 2606) or nothing: never a real mailbox.
            assert donor.email is None or donor.email.endswith("@example.org")
            assert donor.phone is None
        for supplier in db.scalars(select(Supplier)):
            assert "(synthetic)" in supplier.name


def test_demo_data_second_run_changes_nothing(monkeypatch, session_factory, password):
    _answer(monkeypatch, password, password)
    seed.main(["--demo-data"], session_factory=session_factory)
    before = _snapshot(session_factory)

    _answer(monkeypatch)
    assert seed.main(["--demo-data"], session_factory=session_factory) == 0
    assert _snapshot(session_factory) == before


def test_demo_data_can_be_added_later(monkeypatch, session_factory, password):
    _answer(monkeypatch, password, password)
    seed.main([], session_factory=session_factory)
    users_before = _snapshot(session_factory)[0]

    _answer(monkeypatch)  # users exist, so no prompt
    assert seed.main(["--demo-data"], session_factory=session_factory) == 0
    assert _snapshot(session_factory)[0] == users_before
    assert _count(session_factory, InventoryItem) == 5


def test_demo_data_is_owned_by_current_admin1(monkeypatch, session_factory, password):
    """Demo rows record created_by=admin1. If admin1 was renamed away, a new admin1 is created and owns them."""
    _answer(monkeypatch, password, password)
    seed.main([], session_factory=session_factory)
    with session_factory() as db:
        db.scalar(select(User).where(User.username == "admin1")).username = "renamed"
        db.commit()

    _answer(monkeypatch, password, password)  # admin1 is "missing", so it is recreated
    assert seed.main(["--demo-data"], session_factory=session_factory) == 0
    with session_factory() as db:
        admin_id = db.scalar(select(User.id).where(User.username == "admin1"))
        assert {d.created_by for d in db.scalars(select(Donor))} == {admin_id}


def test_unknown_argument_is_rejected(session_factory):
    with pytest.raises(SystemExit) as exc:
        seed.main(["--password", "x"], session_factory=session_factory)
    assert exc.value.code == 2
