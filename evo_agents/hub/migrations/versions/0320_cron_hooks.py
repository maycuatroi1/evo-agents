"""Signed inbound webhooks of agent cron jobs: cron_hooks, cron_hook_deliveries and cron_fires.hook."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0320"
down_revision = "0319"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("cron_fires", sa.Column("hook", sa.Boolean(), nullable=False, server_default=sa.false()))
    op.create_table(
        "cron_hooks",
        sa.Column("job_id", sa.BigInteger(), nullable=False),
        sa.Column("hook_id", sa.Text(), nullable=False),
        sa.Column("sealed_secret", JSONB(), nullable=False),
        sa.Column("created_by", sa.BigInteger(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("rotated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.PrimaryKeyConstraint("job_id", name="cron_hooks_pkey"),
        sa.UniqueConstraint("hook_id", name="cron_hooks_hook_id_key"),
        sa.ForeignKeyConstraint(["job_id"], ["cron_jobs.id"], ondelete="CASCADE", name="cron_hooks_job_id_fkey"),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"], ondelete="SET NULL", name="cron_hooks_created_by_fkey"),
    )
    op.create_table(
        "cron_hook_deliveries",
        sa.Column("job_id", sa.BigInteger(), nullable=False),
        sa.Column("signature", sa.Text(), nullable=False),
        sa.Column("delivery", sa.Text(), nullable=False),
        sa.Column("received_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.PrimaryKeyConstraint("job_id", "signature", name="cron_hook_deliveries_pkey"),
        sa.UniqueConstraint("job_id", "delivery", name="cron_hook_deliveries_job_id_delivery_key"),
        sa.ForeignKeyConstraint(
            ["job_id"], ["cron_jobs.id"], ondelete="CASCADE", name="cron_hook_deliveries_job_id_fkey"
        ),
    )
    op.create_index("cron_hook_deliveries_received_idx", "cron_hook_deliveries", ["job_id", "received_at"])


def downgrade() -> None:
    op.drop_index("cron_hook_deliveries_received_idx", table_name="cron_hook_deliveries")
    op.drop_table("cron_hook_deliveries")
    op.drop_table("cron_hooks")
    op.drop_column("cron_fires", "hook")
