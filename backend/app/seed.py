"""Seed a development database: one user per role, plus optional demo data.

    docker compose run --rm backend python -m app.seed [--demo-data]

Users created (only those that do not exist yet):
    admin1 (admin), warehouse1 (warehouse), field1 (field), auditor1 (auditor)

All four get the SAME password, typed twice at a hidden prompt (getpass). It is
checked with the API's password policy and stored only as a bcrypt hash. It is
never read from a file, an argument or an environment variable, so it cannot
end up in Git, shell history or `ps` output.

--demo-data also adds 3 donors, 3 suppliers and 5 inventory items. All names
are obviously synthetic, emails use the reserved example.org domain, and every
item starts with zero stock (stock only ever changes through stock movements).

Idempotent: anything that already exists is left exactly as it is (an existing
user's password, role and status are NOT changed). Running it twice creates no
duplicates; if every user exists, it does not even ask for a password.
"""
import argparse
import getpass
import sys

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.security import hash_password
from app.models import Donor, InventoryItem, Role, Supplier, User
from app.schemas.user import validate_password_policy
from app.services import audit

SEED_USERS: tuple[tuple[str, Role], ...] = (
    ("admin1", Role.admin),
    ("warehouse1", Role.warehouse),
    ("field1", Role.field),
    ("auditor1", Role.auditor),
)
DEMO_OWNER = "admin1"  # created_by for demo donors and suppliers

# Synthetic data only. "(synthetic)" in every name makes that obvious in the UI.
DEMO_DONORS: tuple[dict, ...] = (
    {"donor_type": "individual", "display_name": "Demo Donor A (synthetic)",
     "email": "donor.a@example.org"},
    {"donor_type": "individual", "display_name": "Demo Donor B (synthetic)",
     "email": "donor.b@example.org"},
    {"donor_type": "organization", "display_name": "Demo Foundation (synthetic)",
     "email": "foundation@example.org"},
)
DEMO_SUPPLIERS: tuple[dict, ...] = (
    {"name": "Demo Grain Traders (synthetic)", "contact_name": "Demo Contact One"},
    {"name": "Demo Medical Supply (synthetic)", "contact_name": "Demo Contact Two"},
    {"name": "Demo Shelter Goods (synthetic)", "contact_name": "Demo Contact Three"},
)
DEMO_ITEMS: tuple[dict, ...] = (
    {"sku": "DEMO-RICE-25KG", "name": "Rice, 25 kg bag", "unit": "bag", "reorder_level": 20},
    {"sku": "DEMO-FLOUR-10KG", "name": "Wheat flour, 10 kg bag", "unit": "bag", "reorder_level": 20},
    {"sku": "DEMO-WATER-6L", "name": "Drinking water, 6 L", "unit": "bottle", "reorder_level": 50},
    {"sku": "DEMO-BLANKET", "name": "Blanket, wool", "unit": "piece", "reorder_level": 10},
    {"sku": "DEMO-HYGIENE-KIT", "name": "Hygiene kit", "unit": "kit", "reorder_level": 15},
)


def _ask_password() -> str | None:
    """Hidden prompt, typed twice, checked against the API policy.
    Returns None (after printing why) on any problem. Never echoes the value."""
    try:
        password = getpass.getpass("Password for the seed users: ")
        try:
            validate_password_policy(password)
        except ValueError as exc:
            print(f"Invalid password: {exc}")  # the policy message never contains the value
            return None
        if password != getpass.getpass("Repeat password: "):
            print("Passwords do not match.")
            return None
    except (EOFError, KeyboardInterrupt):  # Ctrl-D / Ctrl-C at the prompt
        print("\nCancelled; nothing was created.")
        return None
    return password


def _seed_users(db: Session) -> bool:
    existing = set(db.scalars(select(User.username).where(
        User.username.in_([name for name, _ in SEED_USERS]))))
    missing = [(name, role) for name, role in SEED_USERS if name not in existing]
    for name in sorted(existing):
        print(f"User '{name}' already exists; left unchanged.")
    if not missing:
        return True

    password = _ask_password()
    if password is None:
        return False
    for name, role in missing:
        db.add(User(username=name, password_hash=hash_password(password),
                    role=role.value, is_active=True))
        db.flush()
        # No password or hash in details.
        audit.record(db, "seed_user_create", actor_id=None, target=name,
                     details={"role": role.value}, commit=False)
        print(f"User '{name}' ({role.value}) created.")
    return True


def _seed_demo_data(db: Session) -> None:
    owner_id = db.scalar(select(User.id).where(User.username == DEMO_OWNER))

    for spec in DEMO_DONORS:
        # donors.display_name has no UNIQUE constraint, so match on it here.
        if db.scalar(select(Donor.id).where(Donor.display_name == spec["display_name"])):
            continue
        db.add(Donor(**spec, status="active", created_by=owner_id))
        db.flush()
        audit.record(db, "seed_donor_create", actor_id=None, target=spec["display_name"], commit=False)

    for spec in DEMO_SUPPLIERS:
        if db.scalar(select(Supplier.id).where(Supplier.name == spec["name"])):
            continue
        db.add(Supplier(**spec, status="active", created_by=owner_id))
        db.flush()
        audit.record(db, "seed_supplier_create", actor_id=None, target=spec["name"], commit=False)

    for spec in DEMO_ITEMS:
        if db.scalar(select(InventoryItem.id).where(InventoryItem.sku == spec["sku"])):
            continue
        # Zero stock: quantity_on_hand changes only through services/stock.apply_movement.
        db.add(InventoryItem(**spec, quantity_on_hand=0, status="active"))
        db.flush()
        audit.record(db, "seed_inventory_item_create", actor_id=None, target=spec["sku"], commit=False)
    print("Demo data present: 3 donors, 3 suppliers, 5 inventory items (zero stock).")


def main(argv: list[str] | None = None, *, session_factory=None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m app.seed",
        description="Create admin1, warehouse1, field1 and auditor1 (password asked at a hidden prompt).",
    )
    parser.add_argument("--demo-data", action="store_true",
                        help="also add 3 donors, 3 suppliers and 5 inventory items (synthetic)")
    args = parser.parse_args(argv)

    if session_factory is None:
        from app.db.session import SessionLocal  # imported late so tests never touch it
        session_factory = SessionLocal

    # One transaction: either everything this run adds is committed, or nothing.
    with session_factory() as db:
        if not _seed_users(db):
            db.rollback()
            return 1
        if args.demo_data:
            _seed_demo_data(db)
        db.commit()
    print("Seeding done.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
