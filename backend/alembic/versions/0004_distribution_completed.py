"""distributions: add the 'completed' status (ticket S-02)

The Implementation Plan (section 3.4) gives a distribution the lifecycle
draft -> completed -> signed. Completing it writes the OUT stock movements
(S-02); signing the acknowledgment comes later (S-03). Migration 0003 only
allowed draft, signed and cancelled, so this adds:

  * 'completed' to ck_distributions_status
  * completed_at  (when the stock left the warehouse)
  * cancel_reason (why a draft was cancelled; kept on the row, never put in
    the audit log because officers type it freely)

batch_alter_table rebuilds the table on SQLite (which cannot alter a CHECK)
and issues plain ALTER TABLE statements on PostgreSQL.

Revision ID: 0004
Revises: 0003
"""
from alembic import op
import sqlalchemy as sa

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None

OLD_STATUSES = "status IN ('draft', 'signed', 'cancelled')"
NEW_STATUSES = "status IN ('draft', 'completed', 'signed', 'cancelled')"


def upgrade() -> None:
    with op.batch_alter_table("distributions") as batch:
        batch.add_column(sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True))
        batch.add_column(sa.Column("cancel_reason", sa.String(255), nullable=True))
        batch.drop_constraint("ck_distributions_status", type_="check")
        batch.create_check_constraint("ck_distributions_status", NEW_STATUSES)


def downgrade() -> None:
    # Refuses (CHECK violation) while any row is 'completed': there is no safe
    # way to turn a completed distribution back into one of the old statuses.
    with op.batch_alter_table("distributions") as batch:
        batch.drop_constraint("ck_distributions_status", type_="check")
        batch.create_check_constraint("ck_distributions_status", OLD_STATUSES)
        batch.drop_column("cancel_reason")
        batch.drop_column("completed_at")
