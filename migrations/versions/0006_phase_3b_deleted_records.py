"""phase 3b deleted records

Revision ID: 0006
Revises: 0005
"""
from alembic import op
import sqlalchemy as sa

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "deleted_records",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("kind", sa.String(10), nullable=False),
        sa.Column("serial", sa.String(40), nullable=False),
        sa.Column("title", sa.String(120), nullable=False, server_default=""),
        sa.Column("snapshot", sa.Text(), nullable=False, server_default="{}"),
        sa.Column("reason", sa.String(300), nullable=False, server_default=""),
        sa.Column("deleted_by", sa.Integer(), sa.ForeignKey("users.id", name="fk_deleted_records_user"), nullable=False),
        sa.Column("deleted_on", sa.Date(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("deleted_records")
