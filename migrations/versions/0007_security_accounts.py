"""account security: temporary PINs, sign-in log, session activity

Revision ID: 0007
Revises: 0006
"""
from alembic import op
import sqlalchemy as sa

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("users") as b:
        b.add_column(sa.Column("must_change", sa.Boolean(), nullable=False, server_default=sa.false()))
    with op.batch_alter_table("login_sessions") as b:
        b.add_column(sa.Column("last_seen_at", sa.DateTime(), nullable=True))
    op.create_table(
        "security_events",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("at", sa.DateTime(), nullable=False),
        sa.Column("kind", sa.String(30), nullable=False),
        sa.Column("username", sa.String(40), nullable=False, server_default=""),
        sa.Column("ip", sa.String(64), nullable=False, server_default=""),
        sa.Column("actor_id", sa.Integer(), sa.ForeignKey("users.id", name="fk_security_events_actor"), nullable=True),
        sa.Column("detail", sa.String(200), nullable=False, server_default=""),
    )
    op.create_index("ix_security_events_at", "security_events", ["at"])
    op.create_index("ix_security_events_kind", "security_events", ["kind"])


def downgrade() -> None:
    op.drop_table("security_events")
    with op.batch_alter_table("login_sessions") as b:
        b.drop_column("last_seen_at")
    with op.batch_alter_table("users") as b:
        b.drop_column("must_change")
