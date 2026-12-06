"""A worker's version lock, and the commit its daemon runs with what it found of updating itself to the tag nightly."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0048"
down_revision = "0047"
branch_labels = None
depends_on = None

OBJECT_NAME = "^([0-9a-f]{40}|[0-9a-f]{64})$"
CHECKS = ("workers_agent_commit_check", "workers_self_update_check")
COLUMNS = ("version_locked", "agent_commit", "self_update", "self_update_since")

col = sa.column


def upgrade() -> None:
    op.add_column("workers", sa.Column("version_locked", sa.Boolean(), nullable=False, server_default=sa.false()))
    op.add_column("workers", sa.Column("agent_commit", sa.Text(), nullable=True))
    op.add_column("workers", sa.Column("self_update", postgresql.JSONB(), nullable=True))
    op.add_column("workers", sa.Column("self_update_since", sa.DateTime(timezone=True), nullable=True))
    op.create_check_constraint(CHECKS[0], "workers", col("agent_commit").regexp_match(OBJECT_NAME))
    op.create_check_constraint(CHECKS[1], "workers", sa.func.jsonb_typeof(col("self_update")) == "object")


def downgrade() -> None:
    for name in CHECKS:
        op.drop_constraint(name, "workers", type_="check")
    for name in reversed(COLUMNS):
        op.drop_column("workers", name)
