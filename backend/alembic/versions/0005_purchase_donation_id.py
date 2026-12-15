"""purchases: add the optional donation_id link (ticket P1-01, open question Q13)

A purchase can now say which donation paid for it. The column is nullable (most
purchases are not linked), the foreign key is ON DELETE RESTRICT like every other
one, and the service refuses a void or missing donation with 422.

batch_alter_table rebuilds the table on SQLite (which cannot add a foreign key
to an existing table) and issues plain ALTER TABLE statements on PostgreSQL.

Revision ID: 0005
Revises: 0004
"""
from alembic import op
import sqlalchemy as sa

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None

FK_NAME = "fk_purchases_donation_id_donations"
INDEX_NAME = "ix_purchases_donation_id"


def upgrade() -> None:
    with op.batch_alter_table("purchases") as batch:
        batch.add_column(sa.Column("donation_id", sa.Integer(), nullable=True))
        batch.create_foreign_key(FK_NAME, "donations", ["donation_id"], ["id"], ondelete="RESTRICT")
        batch.create_index(INDEX_NAME, ["donation_id"])


def downgrade() -> None:
    with op.batch_alter_table("purchases") as batch:
        batch.drop_index(INDEX_NAME)
        batch.drop_constraint(FK_NAME, type_="foreignkey")
        batch.drop_column("donation_id")
