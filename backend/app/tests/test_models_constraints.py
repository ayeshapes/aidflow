"""Database-level integrity for the tables added in migration 0003.

Every rule here is enforced by the database itself (CHECK, UNIQUE, FOREIGN KEY
... ON DELETE RESTRICT), so a buggy service or a hand-written SQL statement
still cannot store a negative stock level, a duplicate receipt file name or an
orphaned row. The tests use in-memory SQLite with foreign keys switched on;
the same constraints are created on PostgreSQL by alembic/versions/0003.

The last test runs the real migration chain (0001 -> 0003 -> 0002 -> 0003) on
a temporary SQLite file and checks that the migrated schema matches the models.
"""
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

import pytest
from sqlalchemy import Numeric, create_engine, event, inspect, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db.base import Base
from app.models import (
    Acknowledgment,
    AuditLog,
    Backup,
    Beneficiary,
    Certificate,
    Distribution,
    DistributionItem,
    Donation,
    Donor,
    InventoryItem,
    Purchase,
    PurchaseItem,
    Receipt,
    StockMovement,
    Supplier,
    User,
)

NEW_TABLES = [
    "donors", "donations", "suppliers", "inventory_items", "purchases", "purchase_items",
    "receipts", "stock_movements", "beneficiaries", "distributions", "distribution_items",
    "certificates", "acknowledgments", "audit_logs", "backups",
]
HEX64 = "a" * 64
NOW = datetime(2026, 1, 1, tzinfo=timezone.utc)


# ---------- fixtures ----------

def _sqlite_engine(url="sqlite://", **kw):
    eng = create_engine(url, **kw)

    # SQLite ignores foreign keys unless this is switched on per connection.
    @event.listens_for(eng, "connect")
    def _fk_on(dbapi_conn, _record):
        dbapi_conn.execute("PRAGMA foreign_keys=ON")

    return eng


@pytest.fixture()
def db():
    eng = _sqlite_engine(poolclass=StaticPool, connect_args={"check_same_thread": False})
    Base.metadata.create_all(eng)
    with sessionmaker(bind=eng, autoflush=False)() as session:
        yield session
    eng.dispose()


def _seed(db):
    """One valid, fully linked row in every table. Returns them by table name."""
    rows = {}
    admin = User(username="seed-admin", password_hash="not-used", role="admin")
    officer = User(username="seed-field", password_hash="not-used", role="field")
    db.add_all([admin, officer])
    db.flush()
    rows["users"] = admin
    rows["donors"] = Donor(donor_type="individual", display_name="Test Donor 1", created_by=admin.id)
    rows["suppliers"] = Supplier(name="Synthetic Supplies Ltd", created_by=admin.id)
    rows["inventory_items"] = InventoryItem(sku="RICE-5KG", name="Rice 5 kg", unit="bag",
                                            quantity_on_hand=10)
    rows["beneficiaries"] = Beneficiary(full_name_enc="v1:AAAA", region="Test Region",
                                        assigned_officer_id=officer.id, registered_by=admin.id)
    rows["certificates"] = Certificate(
        serial="0a1b", user_id=officer.id, subject_cn="seed-field",
        certificate_pem="-----BEGIN CERTIFICATE-----\nTEST\n-----END CERTIFICATE-----",
        fingerprint_sha256=HEX64, not_before=NOW, not_after=NOW + timedelta(days=365),
        issued_at=NOW,
    )
    rows["audit_logs"] = AuditLog(actor_id=admin.id, action="seed", target="seed:1", outcome="success",
                                  prev_hash="0" * 64, entry_hash=HEX64)
    rows["backups"] = Backup(filename="backup-seed.enc", key_version="v1", created_by=admin.id)
    db.add_all(list(rows.values())[1:])
    db.flush()
    rows["donations"] = Donation(donor_id=rows["donors"].id, donation_type="cash",
                                 amount=Decimal("100.00"), received_on=date(2026, 1, 1),
                                 created_by=admin.id)
    rows["purchases"] = Purchase(supplier_id=rows["suppliers"].id, reference_no="PO-0001",
                                 created_by=admin.id)
    rows["stock_movements"] = StockMovement(item_id=rows["inventory_items"].id,
                                            movement_type="IN", quantity=10,
                                            reason="adjustment_count", user_id=admin.id)
    rows["distributions"] = Distribution(beneficiary_id=rows["beneficiaries"].id,
                                         officer_id=officer.id)
    db.add_all([rows[t] for t in ("donations", "purchases", "stock_movements", "distributions")])
    db.flush()
    rows["purchase_items"] = PurchaseItem(purchase_id=rows["purchases"].id,
                                          item_id=rows["inventory_items"].id, quantity=5,
                                          unit_price=Decimal("2.50"))
    rows["receipts"] = Receipt(purchase_id=rows["purchases"].id, stored_filename="ab12.pdf",
                               original_filename="receipt.pdf", content_type="application/pdf",
                               size_bytes=1024, sha256=HEX64, uploaded_by=admin.id,
                               uploaded_at=NOW)
    rows["distribution_items"] = DistributionItem(distribution_id=rows["distributions"].id,
                                                  item_id=rows["inventory_items"].id, quantity=1)
    rows["acknowledgments"] = Acknowledgment(
        distribution_id=rows["distributions"].id, version=1, payload="{}",
        payload_sha256=HEX64, signature="c2ln", certificate_id=rows["certificates"].id,
        signed_by=officer.id, signed_at=NOW,
    )
    db.add_all([rows[t] for t in ("purchase_items", "receipts", "distribution_items",
                                  "acknowledgments")])
    db.flush()
    return rows


def _expect_refused(db, fragment):
    with pytest.raises(IntegrityError) as exc:
        db.flush()
    db.rollback()
    assert fragment in str(exc.value.orig), str(exc.value.orig)


def test_seed_rows_are_valid(db):
    _seed(db)
    db.commit()
    for table in NEW_TABLES:
        assert db.execute(text(f"SELECT COUNT(*) FROM {table}")).scalar_one() == 1


def test_money_is_stored_as_decimal(db):
    rows = _seed(db)
    db.commit()
    db.expire_all()
    assert db.get(Donation, rows["donations"].id).amount == Decimal("100.00")
    assert isinstance(db.get(PurchaseItem, rows["purchase_items"].id).unit_price, Decimal)


# ---------- CHECK constraints: each one refuses a bad row ----------

# (table whose seed row is changed, column changes, constraint name expected in the error)
CHECK_CASES = [
    ("donors", {"donor_type": "robot"}, "ck_donors_donor_type"),
    ("donors", {"status": "deleted"}, "ck_donors_status"),
    ("donations", {"donation_type": "crypto"}, "ck_donations_donation_type"),
    ("donations", {"amount": Decimal("0.00")}, "ck_donations_amount"),
    ("donations", {"amount": Decimal("-5.00")}, "ck_donations_amount"),
    ("donations", {"amount": None}, "ck_donations_amount"),
    ("donations", {"donation_type": "in_kind"}, "ck_donations_amount"),  # in_kind keeps amount
    ("donations", {"status": "deleted"}, "ck_donations_status"),
    ("donations", {"status": "void"}, "ck_donations_void_reason"),  # void without a reason
    ("suppliers", {"status": "deleted"}, "ck_suppliers_status"),
    ("purchases", {"status": "lost"}, "ck_purchases_status"),
    ("purchases", {"total_amount": Decimal("-0.01")}, "ck_purchases_total_amount"),
    ("purchase_items", {"quantity": 0}, "ck_purchase_items_quantity"),
    ("purchase_items", {"unit_price": Decimal("-1.00")}, "ck_purchase_items_unit_price"),
    ("receipts", {"content_type": "text/html"}, "ck_receipts_content_type"),
    ("receipts", {"size_bytes": 0}, "ck_receipts_size_bytes"),
    ("receipts", {"size_bytes": 5 * 1024 * 1024 + 1}, "ck_receipts_size_bytes"),
    ("inventory_items", {"quantity_on_hand": -1}, "ck_inventory_items_quantity_on_hand"),
    ("inventory_items", {"reorder_level": -1}, "ck_inventory_items_reorder_level"),
    ("inventory_items", {"status": "deleted"}, "ck_inventory_items_status"),
    ("stock_movements", {"movement_type": "SIDEWAYS"}, "ck_stock_movements_movement_type"),
    ("stock_movements", {"quantity": 0}, "ck_stock_movements_quantity"),
    ("stock_movements", {"quantity": -3}, "ck_stock_movements_quantity"),
    ("stock_movements", {"reason": "theft"}, "ck_stock_movements_reason"),
    ("beneficiaries", {"household_size": 0}, "ck_beneficiaries_household_size"),
    ("beneficiaries", {"status": "deleted"}, "ck_beneficiaries_status"),
    ("distributions", {"status": "lost"}, "ck_distributions_status"),
    ("distribution_items", {"quantity": 0}, "ck_distribution_items_quantity"),
    ("acknowledgments", {"version": 0}, "ck_acknowledgments_version"),
    ("acknowledgments", {"version": 2, "correction_reason": "typo"},
     "ck_acknowledgments_supersedes"),  # version 2 must point at version 1
    ("certificates", {"status": "lost"}, "ck_certificates_status"),
    ("certificates", {"not_after": NOW - timedelta(days=1)}, "ck_certificates_validity"),
    ("certificates", {"status": "revoked"}, "ck_certificates_revocation_reason"),
    ("audit_logs", {"outcome": "maybe"}, "ck_audit_logs_outcome"),
    ("backups", {"status": "paused"}, "ck_backups_status"),
    ("backups", {"status": "completed"}, "ck_backups_completed_fields"),  # no hash/size
]


@pytest.mark.parametrize("table,changes,constraint", CHECK_CASES,
                         ids=[f"{c[2]}-{i}" for i, c in enumerate(CHECK_CASES)])
def test_check_constraint_refuses_bad_row(db, table, changes, constraint):
    rows = _seed(db)
    db.commit()
    row = rows[table]
    for column, value in changes.items():
        setattr(row, column, value)
    _expect_refused(db, constraint)


def test_acknowledgment_correction_needs_reason(db):
    rows = _seed(db)
    v1 = rows["acknowledgments"]
    db.add(Acknowledgment(distribution_id=v1.distribution_id, version=2, supersedes_id=v1.id,
                          payload="{}", payload_sha256=HEX64, signature="c2ln",
                          certificate_id=v1.certificate_id, signed_by=v1.signed_by,
                          signed_at=NOW))
    _expect_refused(db, "ck_acknowledgments_correction_reason")


def test_valid_status_changes_are_accepted(db):
    """The conditional CHECKs allow the legitimate versions of the same rows."""
    rows = _seed(db)
    rows["donations"].status, rows["donations"].void_reason = "void", "entered twice"
    rows["certificates"].status, rows["certificates"].revocation_reason = "revoked", "lost"
    rows["backups"].status, rows["backups"].sha256, rows["backups"].size_bytes = (
        "completed", HEX64, 6 * 1024 ** 3)  # > 2**31, needs BIGINT
    v1 = rows["acknowledgments"]
    db.add_all([
        Donation(donor_id=rows["donors"].id, donation_type="in_kind", amount=None,
                 description="20 blankets", received_on=date(2026, 1, 2),
                 created_by=rows["users"].id),
        Acknowledgment(distribution_id=v1.distribution_id, version=2, supersedes_id=v1.id,
                       payload="{}", payload_sha256=HEX64, signature="c2ln",
                       certificate_id=v1.certificate_id, signed_by=v1.signed_by,
                       correction_reason="quantity typo", signed_at=NOW),
    ])
    db.commit()


# ---------- UNIQUE constraints: each one refuses a duplicate ----------

def _dupe(rows, table, **changes):
    """A copy of the seed row of `table` (same values), with `changes` applied."""
    src = rows[table]
    model = type(src)
    values = {c.key: getattr(src, c.key) for c in model.__table__.columns if c.key != "id"}
    values.update(changes)
    return model(**values)


# (table, changes that keep every OTHER unique column distinct, error fragment)
UNIQUE_CASES = [
    ("suppliers", {}, "suppliers.name"),
    ("purchases", {}, "purchases.reference_no"),
    ("purchase_items", {}, "purchase_items.purchase_id, purchase_items.item_id"),
    ("receipts", {}, "receipts.stored_filename"),
    ("inventory_items", {}, "inventory_items.sku"),
    ("distribution_items", {}, "distribution_items.distribution_id, distribution_items.item_id"),
    ("acknowledgments", {}, "acknowledgments.distribution_id, acknowledgments.version"),
    ("certificates", {"fingerprint_sha256": "b" * 64}, "certificates.serial"),
    ("certificates", {"serial": "ffff"}, "certificates.fingerprint_sha256"),
    ("audit_logs", {}, "audit_logs.entry_hash"),
    ("backups", {}, "backups.filename"),
]


@pytest.mark.parametrize("table,changes,fragment", UNIQUE_CASES,
                         ids=[c[2] for c in UNIQUE_CASES])
def test_unique_constraint_refuses_duplicate(db, table, changes, fragment):
    rows = _seed(db)
    db.commit()
    db.add(_dupe(rows, table, **changes))
    _expect_refused(db, f"UNIQUE constraint failed: {fragment}")


# ---------- FOREIGN KEY ... ON DELETE RESTRICT ----------

PARENTS = ["users", "donors", "suppliers", "purchases", "inventory_items", "beneficiaries",
           "distributions", "certificates", "acknowledgments"]


@pytest.mark.parametrize("parent", PARENTS)
def test_fk_restrict_refuses_deleting_a_parent(db, parent):
    rows = _seed(db)
    if parent == "acknowledgments":  # self-reference: version 2 supersedes version 1
        v1 = rows["acknowledgments"]
        db.add(Acknowledgment(distribution_id=v1.distribution_id, version=2,
                              supersedes_id=v1.id, payload="{}", payload_sha256=HEX64,
                              signature="c2ln", certificate_id=v1.certificate_id,
                              signed_by=v1.signed_by, correction_reason="fix", signed_at=NOW))
    db.commit()
    parent_id = rows[parent].id
    with pytest.raises(IntegrityError) as exc:
        # Plain SQL on purpose: the database must refuse even without the ORM.
        db.execute(text(f"DELETE FROM {parent} WHERE id = :id"), {"id": parent_id})
        db.flush()
    db.rollback()
    assert "FOREIGN KEY constraint failed" in str(exc.value.orig)
    assert db.execute(text(f"SELECT COUNT(*) FROM {parent} WHERE id = :id"),
                      {"id": parent_id}).scalar_one() == 1


def test_fk_rejects_unknown_parent(db):
    _seed(db)
    db.add(Donation(donor_id=999, donation_type="cash", amount=Decimal("1.00"),
                    received_on=date(2026, 1, 1), created_by=1))
    _expect_refused(db, "FOREIGN KEY constraint failed")


# ---------- table-wide rules read from the metadata ----------

def test_every_new_table_is_registered():
    assert set(NEW_TABLES) <= set(Base.metadata.tables)


@pytest.mark.parametrize("table", NEW_TABLES)
def test_table_rules(table):
    t = Base.metadata.tables[table]
    assert "created_at" in t.c, f"{table} has no created_at"
    assert not t.c.created_at.nullable
    for fk in t.foreign_keys:
        assert fk.ondelete == "RESTRICT", f"{table}.{fk.parent.name} must be ON DELETE RESTRICT"
    for col in t.columns:
        if isinstance(col.type, Numeric):
            assert (col.type.precision, col.type.scale) == (12, 2), f"{table}.{col.name}"
    for constraint in t.constraints:
        if constraint.__class__.__name__ in ("CheckConstraint", "UniqueConstraint"):
            assert constraint.name, f"{table} has an unnamed constraint"


# ---------- the migration produces the same schema as the models ----------

def _schema(eng):
    insp = inspect(eng)
    out = {}
    for table in NEW_TABLES:
        out[table] = {
            "columns": {c["name"]: c["nullable"] for c in insp.get_columns(table)},
            "checks": {c["name"] for c in insp.get_check_constraints(table)},
            "uniques": {u["name"] for u in insp.get_unique_constraints(table)},
            "fks": {(tuple(f["constrained_columns"]), f["referred_table"],
                     (f.get("options") or {}).get("ondelete")) for f in insp.get_foreign_keys(table)},
            "indexes": {i["name"] for i in insp.get_indexes(table)},
        }
    return out


def test_migration_matches_models_and_downgrades(tmp_path, monkeypatch):
    from alembic import command
    from alembic.config import Config

    from app.core.config import settings

    backend = Path(__file__).resolve().parents[2]
    url = f"sqlite:///{tmp_path / 'migrated.db'}"
    monkeypatch.setattr(settings, "database_url", url)
    cfg = Config(str(backend / "alembic.ini"))
    cfg.set_main_option("script_location", str(backend / "alembic"))

    command.upgrade(cfg, "head")
    migrated = _sqlite_engine(url)
    from_models = _sqlite_engine("sqlite://", poolclass=StaticPool)
    Base.metadata.create_all(from_models)
    assert _schema(migrated) == _schema(from_models)
    migrated.dispose()

    command.downgrade(cfg, "0002")
    eng = _sqlite_engine(url)
    remaining = set(inspect(eng).get_table_names())
    eng.dispose()
    assert remaining.isdisjoint(NEW_TABLES)
    assert {"users", "token_denylist"} <= remaining

    command.upgrade(cfg, "head")  # and back up again
    eng = _sqlite_engine(url)
    assert set(NEW_TABLES) <= set(inspect(eng).get_table_names())
    eng.dispose()
