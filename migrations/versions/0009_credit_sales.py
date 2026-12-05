"""credit sales: customer credit limit, payments know their till

Revision ID: 0009
Revises: 0008
"""
from alembic import op
import sqlalchemy as sa

revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("customers") as b:
        b.add_column(sa.Column("credit_limit_kobo", sa.Integer(), nullable=False, server_default="0"))
    with op.batch_alter_table("payments") as b:
        b.add_column(sa.Column("shift_id", sa.Integer(), nullable=True))
        b.create_foreign_key("fk_payments_shift", "shifts", ["shift_id"], ["id"])
    op.execute("UPDATE payments SET shift_id = (SELECT shift_id FROM orders WHERE orders.id = payments.order_id)")


def downgrade() -> None:
    with op.batch_alter_table("payments") as b:
        b.drop_constraint("fk_payments_shift", type_="foreignkey")
        b.drop_column("shift_id")
    with op.batch_alter_table("customers") as b:
        b.drop_column("credit_limit_kobo")
