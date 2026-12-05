"""expenses can cover a period of days

Revision ID: 0008
Revises: 0007
"""
from alembic import op
import sqlalchemy as sa

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("expenses") as b:
        b.add_column(sa.Column("covers_days", sa.Integer(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("expenses") as b:
        b.drop_column("covers_days")
