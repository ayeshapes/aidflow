"""Stock can never go negative, even with parallel requests (AGENTS.md section 9).

Two layers keep inventory_items.quantity_on_hand >= 0:

1. The database CHECK ck_inventory_items_quantity_on_hand (last line of
   defence). Test A proves it refuses a direct UPDATE to -1, even one that
   skips services/stock.py entirely.
2. services/stock.apply_movement does OUT as ONE conditional UPDATE
   (... WHERE quantity_on_hand >= :q). Test B proves that under real
   concurrency: an item with 10 units, 25 threads each taking 1 unit through
   app.db.session.SessionLocal. Exactly 10 succeed, 15 get 409 STOCK_TOO_LOW,
   final stock is 0 and exactly 10 OUT movements exist.

Test B needs PostgreSQL. In-memory SQLite (the default test database) has one
connection and serialises everything, so it cannot show a race; the test is
skipped unless settings.database_url starts with "postgresql".

WARNING: Test B LEAVES ROWS BEHIND. It writes to the database in DATABASE_URL
(not a throwaway engine) and commits: one users row, one inventory_items row
and 10 stock_movements rows per run. stock_movements is append-only and there
are no hard deletes in this project, so the test does not clean up. Run it ONLY
on a development database that has been migrated (alembic upgrade head), never
on a database with data you want to keep. Names carry a random suffix
(conc-<hex>) so repeated runs never collide and the rows are easy to recognise.

How to run (see documentation/evidence/stock_concurrency.md):
    docker compose run --rm backend pytest app/tests/test_inventory_concurrency.py -v
"""
import threading
import uuid

import pytest
from sqlalchemy import create_engine, func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.config import settings
from app.core.errors import AppError
from app.db.base import Base
from app.models import InventoryItem, StockMovement, User
from app.services import stock

ON_POSTGRES = settings.database_url.startswith("postgresql")
needs_postgres = pytest.mark.skipif(
    not ON_POSTGRES,
    reason="needs PostgreSQL: set DATABASE_URL=postgresql+psycopg2://... (a migrated DEVELOPMENT database)",
)

START_QTY = 10
THREADS = 25


def _tag() -> str:
    """Unique suffix so test rows never collide with each other or with real ones."""
    return uuid.uuid4().hex[:10]


def _make_user(db) -> int:
    """A real users row, because stock_movements.user_id is a foreign key.
    The password_hash is not a bcrypt hash, so nobody can log in as it."""
    user = User(username=f"conc-{_tag()}", password_hash="not-a-login-hash", role="warehouse",
                is_active=True)
    db.add(user)
    db.flush()
    return user.id


def _make_item(db, qty: int) -> int:
    tag = _tag()
    item = InventoryItem(sku=f"CONC-{tag}", name=f"Concurrency test item {tag}", unit="pcs",
                         quantity_on_hand=qty)
    db.add(item)
    db.flush()
    return item.id


def _assert_check_refuses_negative(Session_) -> None:
    with Session_() as db:
        item_id = _make_item(db, qty=0)
        db.commit()

    with Session_() as db:
        with pytest.raises(IntegrityError) as caught:
            db.execute(update(InventoryItem).where(InventoryItem.id == item_id)
                       .values(quantity_on_hand=-1))
            db.commit()
        db.rollback()
        # The failure names the CHECK constraint, not some other error.
        assert "ck_inventory_items_quantity_on_hand" in str(caught.value) or \
            "CHECK constraint failed" in str(caught.value)

    with Session_() as db:
        assert db.get(InventoryItem, item_id).quantity_on_hand == 0


# ---------- Test A: the CHECK constraint ----------

def test_a_check_constraint_refuses_direct_update_to_minus_one_sqlite():
    """Runs everywhere, on its own in-memory SQLite engine."""
    engine = create_engine("sqlite://", poolclass=StaticPool,
                           connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    try:
        _assert_check_refuses_negative(sessionmaker(bind=engine, autoflush=False,
                                                    expire_on_commit=False))
    finally:
        engine.dispose()


@needs_postgres
def test_a_check_constraint_refuses_direct_update_to_minus_one_postgres():
    """Same check on the real database (the constraint created by migration 0003).
    Leaves one inventory_items row behind (see module docstring)."""
    from app.db.session import SessionLocal

    _assert_check_refuses_negative(SessionLocal)


# ---------- Test B: 25 parallel OUTs against 10 units ----------

@needs_postgres
def test_b_parallel_outs_never_take_stock_below_zero():
    from app.db.session import SessionLocal, engine

    with SessionLocal() as db:
        user_id = _make_user(db)
        item_id = _make_item(db, qty=START_QTY)
        db.commit()

    # Every thread waits here so all OUTs fire together. A session takes its
    # pool connection lazily (at the first execute), so waiting holds no
    # connection and cannot deadlock on the pool (default 5 + 10 overflow).
    barrier = threading.Barrier(THREADS)
    lock = threading.Lock()
    successes: list[int] = []
    rejected: list[AppError] = []
    unexpected: list[BaseException] = []

    def take_one(n: int) -> None:
        db = SessionLocal()
        try:
            barrier.wait(timeout=30)
            stock.apply_movement(db, item_id, "OUT", 1, reason="adjustment_damage",
                                 user_id=user_id, note=f"concurrency test thread {n}")
            db.commit()
            with lock:
                successes.append(n)
        except AppError as exc:
            db.rollback()
            with lock:
                rejected.append(exc)
        except BaseException as exc:  # noqa: BLE001  (reported by the asserts below)
            db.rollback()
            with lock:
                unexpected.append(exc)
        finally:
            db.close()

    threads = [threading.Thread(target=take_one, args=(n,)) for n in range(THREADS)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=60)
    assert not any(t.is_alive() for t in threads), "a worker thread hung"

    assert unexpected == [], f"unexpected errors: {unexpected!r}"
    assert len(successes) == START_QTY
    assert len(rejected) == THREADS - START_QTY
    assert all(e.status_code == 409 and e.code == "STOCK_TOO_LOW" for e in rejected), \
        [(e.status_code, e.code) for e in rejected]

    with SessionLocal() as db:
        assert db.get(InventoryItem, item_id).quantity_on_hand == 0
        # Ledger agrees with the counter: exactly one OUT row per success, none for failures.
        outs = db.scalar(select(func.count()).select_from(StockMovement).where(
            StockMovement.item_id == item_id, StockMovement.movement_type == "OUT"))
        assert outs == START_QTY
        # Printed with -s, so the evidence file can quote the real numbers.
        print(f"\n[stock_concurrency] dialect={engine.dialect.name} item_id={item_id} "
              f"start={START_QTY} threads={THREADS} succeeded={len(successes)} "
              f"rejected_409={len(rejected)} final_quantity_on_hand=0 out_movements={outs}")
