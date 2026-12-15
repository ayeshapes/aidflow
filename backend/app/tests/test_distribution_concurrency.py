"""Parallel over-distribution (ticket S-02; the plan's extra test R-07).

25 threads each complete their OWN draft at the same moment. Every draft has two
lines: 1 unit of a plentiful item (100 on hand, lower id, so it is taken FIRST)
and 1 unit of a scarce item (10 on hand). Expected:

  * exactly 10 completions succeed, 15 get 409 STOCK_TOO_LOW;
  * scarce item ends at 0, plentiful item at 90: the 15 failed completions
    also gave back the plentiful unit they had already taken (one transaction);
  * exactly 10 OUT movements per item, all with reason "distribution";
  * the 15 failed drafts are still drafts.

Needs PostgreSQL (in-memory SQLite has one connection and cannot race), so it
is skipped unless DATABASE_URL is postgresql. Like test_inventory_concurrency.py
it LEAVES ROWS BEHIND (append-only ledger, no hard deletes): run it only on a
migrated DEVELOPMENT database. Names carry a random suffix (dconc-<hex>).

    docker compose run --rm backend pytest app/tests/test_distribution_concurrency.py -v -s
"""
import threading
import uuid

import pytest
from sqlalchemy import func, select

from app.core.config import settings
from app.core.errors import AppError
from app.models import Beneficiary, Distribution, DistributionItem, InventoryItem, StockMovement, User
from app.services import crypto, distributions

needs_postgres = pytest.mark.skipif(
    not settings.database_url.startswith("postgresql"),
    reason="needs PostgreSQL: set DATABASE_URL=postgresql+psycopg2://... (a migrated DEVELOPMENT database)",
)

SCARCE = 10
PLENTY = 100
THREADS = 25


def _tag() -> str:
    return uuid.uuid4().hex[:10]


def _item(db, qty: int) -> int:
    tag = _tag()
    item = InventoryItem(sku=f"DCONC-{tag}", name=f"Distribution concurrency {tag}", unit="pcs",
                         quantity_on_hand=qty)
    db.add(item)
    db.flush()
    return item.id


@needs_postgres
def test_parallel_completions_never_over_distribute():
    from app.db.session import SessionLocal, engine

    with SessionLocal() as db:
        # Not a bcrypt hash, so nobody can log in as this user.
        officer = User(username=f"dconc-{_tag()}", password_hash="not-a-login-hash", role="field",
                       is_active=True)
        db.add(officer)
        db.flush()
        ben = Beneficiary(household_size=1, region="Concurrency Test", status="active",
                          assigned_officer_id=officer.id, registered_by=officer.id,
                          full_name_enc=crypto.encrypt_field("Synthetic concurrency", context="beneficiaries.full_name"))
        db.add(ben)
        plenty_id = _item(db, PLENTY)   # lower id: processed first in every completion
        scarce_id = _item(db, SCARCE)
        db.flush()
        draft_ids = []
        for _ in range(THREADS):
            d = Distribution(beneficiary_id=ben.id, officer_id=officer.id, status="draft")
            db.add(d)
            db.flush()
            db.add_all([DistributionItem(distribution_id=d.id, item_id=plenty_id, quantity=1),
                        DistributionItem(distribution_id=d.id, item_id=scarce_id, quantity=1)])
            draft_ids.append(d.id)
        db.commit()
        officer_id = officer.id

    barrier = threading.Barrier(THREADS)
    lock = threading.Lock()
    ok: list[int] = []
    rejected: list[AppError] = []
    unexpected: list[BaseException] = []

    def complete(dis_id: int) -> None:
        db = SessionLocal()
        try:
            actor = db.get(User, officer_id)
            db.commit()  # release the read snapshot before the race
            barrier.wait(timeout=30)
            distributions.complete(db, dis_id, actor)
            with lock:
                ok.append(dis_id)
        except AppError as exc:
            with lock:
                rejected.append(exc)
        except BaseException as exc:  # noqa: BLE001  (reported below)
            with lock:
                unexpected.append(exc)
        finally:
            db.close()

    threads = [threading.Thread(target=complete, args=(d,)) for d in draft_ids]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=60)
    assert not any(t.is_alive() for t in threads), "a worker thread hung"

    assert unexpected == [], f"unexpected errors: {unexpected!r}"
    assert len(ok) == SCARCE
    assert len(rejected) == THREADS - SCARCE
    assert all(e.status_code == 409 and e.code == "STOCK_TOO_LOW" for e in rejected), \
        [(e.status_code, e.code) for e in rejected]

    with SessionLocal() as db:
        assert db.get(InventoryItem, scarce_id).quantity_on_hand == 0
        assert db.get(InventoryItem, plenty_id).quantity_on_hand == PLENTY - SCARCE
        for item_id in (plenty_id, scarce_id):
            outs = db.scalar(select(func.count()).select_from(StockMovement).where(
                StockMovement.item_id == item_id, StockMovement.movement_type == "OUT",
                StockMovement.reason == "distribution"))
            assert outs == SCARCE
        statuses = dict(db.execute(select(Distribution.status, func.count())
                                   .where(Distribution.id.in_(draft_ids))
                                   .group_by(Distribution.status)).all())
        assert statuses == {"completed": SCARCE, "draft": THREADS - SCARCE}
        print(f"\n[distribution_concurrency] dialect={engine.dialect.name} threads={THREADS} "
              f"completed={len(ok)} rejected_409={len(rejected)} scarce_final=0 "
              f"plenty_final={PLENTY - SCARCE} out_movements_per_item={SCARCE}")
