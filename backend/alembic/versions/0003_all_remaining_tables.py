"""all remaining tables from documentation/database_schema.md

Creates donors, donations, suppliers, inventory_items, purchases,
purchase_items, receipts, stock_movements, beneficiaries, distributions,
distribution_items, certificates, acknowledgments, audit_logs and backups.

Every foreign key is ON DELETE RESTRICT (rows are switched off with status
columns, never deleted). Enumerations are VARCHAR + named CHECK, not database
ENUM types, so SQLite tests and PostgreSQL behave the same. No GRANT/REVOKE
here: the restricted application role is set up separately.

Revision ID: 0003
Revises: 0002
"""
from alembic import op
import sqlalchemy as sa

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None

# Copied, not imported: a migration must keep producing the same schema even if
# the model code changes later.
MOVEMENT_REASONS = (
    "'purchase_receipt', 'donation_receipt', 'distribution', "
    "'distribution_correction', 'adjustment_count', 'adjustment_damage'"
)
MAX_RECEIPT_BYTES = 5 * 1024 * 1024

# Created in this order (parents first) and dropped in reverse.
TABLES = [
    "donors", "donations", "suppliers", "inventory_items", "purchases", "purchase_items",
    "receipts", "stock_movements", "beneficiaries", "distributions", "distribution_items",
    "certificates", "acknowledgments", "audit_logs", "backups",
]


def _id() -> sa.Column:
    return sa.Column("id", sa.Integer(), primary_key=True)


def _ts(name: str, nullable: bool = False) -> sa.Column:
    return sa.Column(name, sa.DateTime(timezone=True), nullable=nullable)


def _fk(name: str, target: str, nullable: bool = False) -> sa.Column:
    return sa.Column(
        name, sa.Integer(), sa.ForeignKey(target, ondelete="RESTRICT"), nullable=nullable
    )


def _status(default: str) -> sa.Column:
    return sa.Column(
        "status", sa.String(10), nullable=False, server_default=sa.text(f"'{default}'")
    )


def _index(table: str, column: str) -> None:
    op.create_index(f"ix_{table}_{column}", table, [column])


def upgrade() -> None:
    op.create_table(
        "donors",
        _id(),
        sa.Column("donor_type", sa.String(20), nullable=False),
        sa.Column("display_name", sa.String(120), nullable=False),
        sa.Column("email", sa.String(254), nullable=True),
        sa.Column("phone", sa.String(30), nullable=True),
        _status("active"),
        _fk("created_by", "users.id"),
        _ts("created_at"),
        _ts("updated_at"),
        sa.CheckConstraint("donor_type IN ('individual', 'organization')",
                           name="ck_donors_donor_type"),
        sa.CheckConstraint("status IN ('active', 'inactive')", name="ck_donors_status"),
    )

    op.create_table(
        "donations",
        _id(),
        _fk("donor_id", "donors.id"),
        sa.Column("donation_type", sa.String(10), nullable=False),
        sa.Column("amount", sa.Numeric(12, 2), nullable=True),
        sa.Column("currency", sa.String(3), nullable=False, server_default=sa.text("'PKR'")),
        sa.Column("description", sa.String(500), nullable=True),
        sa.Column("received_on", sa.Date(), nullable=False),
        _status("recorded"),
        sa.Column("void_reason", sa.String(255), nullable=True),
        _fk("created_by", "users.id"),
        _ts("created_at"),
        _ts("updated_at"),
        sa.CheckConstraint("donation_type IN ('cash', 'in_kind')",
                           name="ck_donations_donation_type"),
        sa.CheckConstraint(
            "(donation_type = 'cash' AND amount IS NOT NULL AND amount > 0)"
            " OR (donation_type = 'in_kind' AND amount IS NULL)",
            name="ck_donations_amount",
        ),
        sa.CheckConstraint("status IN ('recorded', 'void')", name="ck_donations_status"),
        sa.CheckConstraint("status <> 'void' OR void_reason IS NOT NULL",
                           name="ck_donations_void_reason"),
    )
    _index("donations", "donor_id")

    op.create_table(
        "suppliers",
        _id(),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("contact_name", sa.String(120), nullable=True),
        sa.Column("contact_phone", sa.String(30), nullable=True),
        sa.Column("address", sa.String(255), nullable=True),
        _status("active"),
        _fk("created_by", "users.id"),
        _ts("created_at"),
        _ts("updated_at"),
        sa.UniqueConstraint("name", name="uq_suppliers_name"),
        sa.CheckConstraint("status IN ('active', 'inactive')", name="ck_suppliers_status"),
    )

    op.create_table(
        "inventory_items",
        _id(),
        sa.Column("sku", sa.String(40), nullable=False),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("unit", sa.String(20), nullable=False),
        sa.Column("quantity_on_hand", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("reorder_level", sa.Integer(), nullable=False, server_default=sa.text("0")),
        _status("active"),
        _ts("created_at"),
        _ts("updated_at"),
        sa.UniqueConstraint("sku", name="uq_inventory_items_sku"),
        sa.CheckConstraint("quantity_on_hand >= 0", name="ck_inventory_items_quantity_on_hand"),
        sa.CheckConstraint("reorder_level >= 0", name="ck_inventory_items_reorder_level"),
        sa.CheckConstraint("status IN ('active', 'inactive')", name="ck_inventory_items_status"),
    )

    op.create_table(
        "purchases",
        _id(),
        _fk("supplier_id", "suppliers.id"),
        sa.Column("reference_no", sa.String(40), nullable=False),
        _status("draft"),
        sa.Column("total_amount", sa.Numeric(12, 2), nullable=False, server_default=sa.text("0")),
        sa.Column("ordered_on", sa.Date(), nullable=True),
        _ts("received_at", nullable=True),
        _fk("received_by", "users.id", nullable=True),
        _fk("created_by", "users.id"),
        _ts("created_at"),
        _ts("updated_at"),
        sa.UniqueConstraint("reference_no", name="uq_purchases_reference_no"),
        sa.CheckConstraint("status IN ('draft', 'ordered', 'received', 'cancelled')",
                           name="ck_purchases_status"),
        sa.CheckConstraint("total_amount >= 0", name="ck_purchases_total_amount"),
    )
    _index("purchases", "supplier_id")

    op.create_table(
        "purchase_items",
        _id(),
        _fk("purchase_id", "purchases.id"),
        _fk("item_id", "inventory_items.id"),
        sa.Column("quantity", sa.Integer(), nullable=False),
        sa.Column("unit_price", sa.Numeric(12, 2), nullable=False),
        _ts("created_at"),
        sa.UniqueConstraint("purchase_id", "item_id",
                            name="uq_purchase_items_purchase_id_item_id"),
        sa.CheckConstraint("quantity > 0", name="ck_purchase_items_quantity"),
        sa.CheckConstraint("unit_price >= 0", name="ck_purchase_items_unit_price"),
    )
    _index("purchase_items", "item_id")

    op.create_table(
        "receipts",
        _id(),
        _fk("purchase_id", "purchases.id"),
        sa.Column("stored_filename", sa.String(64), nullable=False),
        sa.Column("original_filename", sa.String(255), nullable=False),
        sa.Column("content_type", sa.String(30), nullable=False),
        sa.Column("size_bytes", sa.Integer(), nullable=False),
        sa.Column("sha256", sa.String(64), nullable=False),
        _fk("uploaded_by", "users.id"),
        _ts("uploaded_at"),
        _ts("created_at"),
        sa.UniqueConstraint("stored_filename", name="uq_receipts_stored_filename"),
        sa.CheckConstraint("content_type IN ('application/pdf', 'image/png', 'image/jpeg')",
                           name="ck_receipts_content_type"),
        sa.CheckConstraint(f"size_bytes > 0 AND size_bytes <= {MAX_RECEIPT_BYTES}",
                           name="ck_receipts_size_bytes"),
    )
    _index("receipts", "purchase_id")

    op.create_table(
        "stock_movements",
        _id(),
        _fk("item_id", "inventory_items.id"),
        sa.Column("movement_type", sa.String(3), nullable=False),
        sa.Column("quantity", sa.Integer(), nullable=False),
        sa.Column("reason", sa.String(30), nullable=False),
        sa.Column("reference_id", sa.Integer(), nullable=True),
        sa.Column("note", sa.String(255), nullable=True),
        _fk("user_id", "users.id"),
        _ts("created_at"),
        sa.CheckConstraint("movement_type IN ('IN', 'OUT')",
                           name="ck_stock_movements_movement_type"),
        sa.CheckConstraint("quantity > 0", name="ck_stock_movements_quantity"),
        sa.CheckConstraint(f"reason IN ({MOVEMENT_REASONS})", name="ck_stock_movements_reason"),
    )
    _index("stock_movements", "item_id")
    _index("stock_movements", "created_at")

    op.create_table(
        "beneficiaries",
        _id(),
        sa.Column("full_name_enc", sa.Text(), nullable=False),
        sa.Column("national_id_enc", sa.Text(), nullable=True),
        sa.Column("phone_enc", sa.Text(), nullable=True),
        sa.Column("address_enc", sa.Text(), nullable=True),
        sa.Column("household_size", sa.Integer(), nullable=False, server_default=sa.text("1")),
        sa.Column("region", sa.String(60), nullable=False),
        _status("active"),
        _fk("assigned_officer_id", "users.id", nullable=True),
        _fk("registered_by", "users.id"),
        _ts("created_at"),
        _ts("updated_at"),
        sa.CheckConstraint("household_size >= 1", name="ck_beneficiaries_household_size"),
        sa.CheckConstraint("status IN ('active', 'inactive')", name="ck_beneficiaries_status"),
    )
    _index("beneficiaries", "assigned_officer_id")

    op.create_table(
        "distributions",
        _id(),
        _fk("beneficiary_id", "beneficiaries.id"),
        _fk("officer_id", "users.id"),
        _status("draft"),
        _ts("created_at"),
        _ts("signed_at", nullable=True),
        _ts("cancelled_at", nullable=True),
        sa.CheckConstraint("status IN ('draft', 'signed', 'cancelled')",
                           name="ck_distributions_status"),
    )
    _index("distributions", "beneficiary_id")
    _index("distributions", "officer_id")

    op.create_table(
        "distribution_items",
        _id(),
        _fk("distribution_id", "distributions.id"),
        _fk("item_id", "inventory_items.id"),
        sa.Column("quantity", sa.Integer(), nullable=False),
        _ts("created_at"),
        sa.UniqueConstraint("distribution_id", "item_id",
                            name="uq_distribution_items_distribution_id_item_id"),
        sa.CheckConstraint("quantity > 0", name="ck_distribution_items_quantity"),
    )
    _index("distribution_items", "item_id")

    op.create_table(
        "certificates",
        _id(),
        sa.Column("serial", sa.String(64), nullable=False),
        _fk("user_id", "users.id"),
        sa.Column("subject_cn", sa.String(120), nullable=False),
        sa.Column("certificate_pem", sa.Text(), nullable=False),
        sa.Column("fingerprint_sha256", sa.String(64), nullable=False),
        _status("active"),
        _ts("not_before"),
        _ts("not_after"),
        _ts("issued_at"),
        _ts("revoked_at", nullable=True),
        _fk("revoked_by", "users.id", nullable=True),
        sa.Column("revocation_reason", sa.String(40), nullable=True),
        _ts("created_at"),
        sa.UniqueConstraint("serial", name="uq_certificates_serial"),
        sa.UniqueConstraint("fingerprint_sha256", name="uq_certificates_fingerprint_sha256"),
        sa.CheckConstraint("status IN ('active', 'revoked')", name="ck_certificates_status"),
        sa.CheckConstraint("not_after > not_before", name="ck_certificates_validity"),
        sa.CheckConstraint("status <> 'revoked' OR revocation_reason IS NOT NULL",
                           name="ck_certificates_revocation_reason"),
    )
    _index("certificates", "user_id")

    op.create_table(
        "acknowledgments",
        _id(),
        _fk("distribution_id", "distributions.id"),
        sa.Column("version", sa.Integer(), nullable=False),
        _fk("supersedes_id", "acknowledgments.id", nullable=True),
        sa.Column("payload", sa.Text(), nullable=False),
        sa.Column("payload_sha256", sa.String(64), nullable=False),
        sa.Column("signature", sa.Text(), nullable=False),
        _fk("certificate_id", "certificates.id"),
        _fk("signed_by", "users.id"),
        sa.Column("correction_reason", sa.String(255), nullable=True),
        _ts("signed_at"),
        _ts("created_at"),
        sa.UniqueConstraint("distribution_id", "version",
                            name="uq_acknowledgments_distribution_id_version"),
        sa.CheckConstraint("version >= 1", name="ck_acknowledgments_version"),
        sa.CheckConstraint(
            "(version = 1 AND supersedes_id IS NULL)"
            " OR (version > 1 AND supersedes_id IS NOT NULL)",
            name="ck_acknowledgments_supersedes",
        ),
        sa.CheckConstraint("version = 1 OR correction_reason IS NOT NULL",
                           name="ck_acknowledgments_correction_reason"),
    )
    _index("acknowledgments", "certificate_id")

    op.create_table(
        "audit_logs",
        _id(),
        _ts("created_at"),
        _fk("actor_id", "users.id", nullable=True),
        sa.Column("action", sa.String(50), nullable=False),
        sa.Column("target", sa.String(100), nullable=False),
        sa.Column("outcome", sa.String(10), nullable=False),
        sa.Column("details", sa.JSON(), nullable=True),
        sa.Column("prev_hash", sa.String(64), nullable=False),
        sa.Column("entry_hash", sa.String(64), nullable=False),
        sa.UniqueConstraint("entry_hash", name="uq_audit_logs_entry_hash"),
        sa.CheckConstraint("outcome IN ('success', 'failure', 'denied')",
                           name="ck_audit_logs_outcome"),
    )
    _index("audit_logs", "actor_id")

    op.create_table(
        "backups",
        _id(),
        sa.Column("filename", sa.String(100), nullable=False),
        sa.Column("sha256", sa.String(64), nullable=True),
        sa.Column("size_bytes", sa.BigInteger(), nullable=True),
        sa.Column("key_version", sa.String(10), nullable=False),
        _status("running"),
        sa.Column("error", sa.String(255), nullable=True),
        _fk("created_by", "users.id"),
        _ts("created_at"),
        _ts("completed_at", nullable=True),
        sa.UniqueConstraint("filename", name="uq_backups_filename"),
        sa.CheckConstraint("status IN ('running', 'completed', 'failed')",
                           name="ck_backups_status"),
        sa.CheckConstraint(
            "status <> 'completed' OR (sha256 IS NOT NULL AND size_bytes IS NOT NULL)",
            name="ck_backups_completed_fields",
        ),
    )


def downgrade() -> None:
    # Children before parents; dropping a table also drops its indexes and
    # constraints. users and token_denylist (0001/0002) are untouched.
    for table in reversed(TABLES):
        op.drop_table(table)
