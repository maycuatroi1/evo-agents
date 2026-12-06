"""The shared KG pool of the hub."""

import sqlalchemy as sa
from alembic import op

revision = "0205"
down_revision = "0204"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("worker_pools", sa.Column("kg_shared", sa.Boolean(), nullable=False, server_default=sa.false()))
    op.create_check_constraint(
        "worker_pools_kg_shared_check",
        "worker_pools",
        sa.or_(~sa.column("kg_shared"), sa.column("agent_id").is_(None)),
    )
    op.create_index(
        "worker_pools_kg_shared_key",
        "worker_pools",
        ["kg_shared"],
        unique=True,
        postgresql_where=sa.column("kg_shared"),
    )


def downgrade() -> None:
    op.drop_index("worker_pools_kg_shared_key", table_name="worker_pools")
    op.drop_constraint("worker_pools_kg_shared_check", "worker_pools", type_="check")
    op.drop_column("worker_pools", "kg_shared")
