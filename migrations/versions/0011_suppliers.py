"""suppliers, buying on credit, supplier payments

Revision ID: 0011
Revises: 0010
"""
from alembic import op
import sqlalchemy as sa

revision = "0011"
down_revision = "0010"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "suppliers",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("name", sa.String(80), nullable=False, unique=True),
        sa.Column("phone", sa.String(30), nullable=False, server_default=""),
        sa.Column("note", sa.String(200), nullable=False, server_default=""),
        sa.Column("active", sa.Boolean(), nullable=False, server_default="1"),
        sa.Column("created_at", sa.DateTime(), nullable=False),
    )
    op.create_table(
        "supplier_payments",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("supplier_id", sa.Integer(), sa.ForeignKey("suppliers.id"), nullable=False, index=True),
        sa.Column("expense_id", sa.Integer(), sa.ForeignKey("expenses.id"), nullable=False, index=True),
        sa.Column("amount_kobo", sa.Integer(), nullable=False),
        sa.Column("method", sa.String(10), nullable=False, server_default="cash"),
        sa.Column("paid_on", sa.Date(), nullable=False),
        sa.Column("reference", sa.String(80), nullable=False, server_default=""),
        sa.Column("created_by", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
    )
    with op.batch_alter_table("expenses") as b:
        b.add_column(sa.Column("supplier_id", sa.Integer(), nullable=True))
        b.add_column(sa.Column("on_credit", sa.Boolean(), nullable=False, server_default="0"))
        b.create_foreign_key("fk_expenses_supplier", "suppliers", ["supplier_id"], ["id"])
        b.create_index("ix_expenses_supplier_id", ["supplier_id"])


def downgrade() -> None:
    with op.batch_alter_table("expenses") as b:
        b.drop_index("ix_expenses_supplier_id")
        b.drop_constraint("fk_expenses_supplier", type_="foreignkey")
        b.drop_column("on_credit")
        b.drop_column("supplier_id")
    op.drop_table("supplier_payments")
    op.drop_table("suppliers")
