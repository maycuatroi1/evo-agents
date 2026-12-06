"""The machines of workers: workers.machine, and machine_samples, one row a machine, owner and minute."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import ARRAY

revision = "0278"
down_revision = "0277"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("workers", sa.Column("machine", sa.Text(), nullable=True))
    op.create_table(
        "machine_samples",
        sa.Column("machine", sa.Text(), nullable=False),
        sa.Column("owner_id", sa.BigInteger(), nullable=False),
        sa.Column("minute", sa.DateTime(timezone=True), nullable=False),
        sa.Column("heartbeats", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("worker_ids", ARRAY(sa.BigInteger()), nullable=False, server_default="{}"),
        sa.Column("cpu_pct", sa.Float(), nullable=True),
        sa.Column("load1", sa.Float(), nullable=True),
        sa.Column("pressure_pct", sa.Float(), nullable=True),
        sa.Column("memory_used_pct", sa.Float(), nullable=True),
        sa.Column("stall_pct", sa.Float(), nullable=True),
        sa.Column("disk_free_gb", sa.Float(), nullable=True),
        sa.ForeignKeyConstraint(["owner_id"], ["users.id"], ondelete="CASCADE", name="machine_samples_owner_id_fkey"),
        sa.PrimaryKeyConstraint("machine", "owner_id", "minute", name="machine_samples_pkey"),
    )
    op.create_index("machine_samples_minute_idx", "machine_samples", ["minute"])


def downgrade() -> None:
    op.drop_index("machine_samples_minute_idx", table_name="machine_samples")
    op.drop_table("machine_samples")
    op.drop_column("workers", "machine")
