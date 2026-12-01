"""The machines of workers: workers.machine, and machine_samples, one row a machine a minute.

Revision ID: 0278
Revises: 0277
Create Date: 2026-12-01

Plan worker-machine-health, step 1. workers takes machine, the key of its machine its daemon last sent in a heartbeat
(m- and 16 hex digits of the sha256 of its machine id), which groups the workers of one machine; NULL from a daemon
that sends none, whose workers the hub groups by hostname (``evo_agents.hub.machines``). The column allows NULL and has
no default, so adding it rewrites no row and the code before it runs on the schema after it.

machine_samples keeps what the heartbeats of each machine said in each minute (``evo_agents.hub.machine_samples``): the
heartbeats it got, the workers that sent them, and the newest CPU, memory and free disk; the daily
hub.prune_machine_samples deletes the rows older than EVO_HUB_WORKER_SAMPLE_DAYS. machine_samples_minute_idx serves
that delete.

Going back drops the table and the column; the samples are lost, nothing else.
"""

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
        sa.Column("minute", sa.DateTime(timezone=True), nullable=False),
        sa.Column("heartbeats", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("worker_ids", ARRAY(sa.BigInteger()), nullable=False, server_default="{}"),
        sa.Column("cpu_pct", sa.Float(), nullable=True),
        sa.Column("load1", sa.Float(), nullable=True),
        sa.Column("pressure_pct", sa.Float(), nullable=True),
        sa.Column("memory_used_pct", sa.Float(), nullable=True),
        sa.Column("stall_pct", sa.Float(), nullable=True),
        sa.Column("disk_free_gb", sa.Float(), nullable=True),
        sa.PrimaryKeyConstraint("machine", "minute", name="machine_samples_pkey"),
    )
    op.create_index("machine_samples_minute_idx", "machine_samples", ["minute"])


def downgrade() -> None:
    op.drop_index("machine_samples_minute_idx", table_name="machine_samples")
    op.drop_table("machine_samples")
    op.drop_column("workers", "machine")
