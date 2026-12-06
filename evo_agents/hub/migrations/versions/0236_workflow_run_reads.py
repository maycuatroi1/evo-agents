"""workflow_run_reads: the hub's latest read of each run of a GitHub Actions workflow a wait names."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0236"
down_revision = "0235"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "workflow_run_reads",
        sa.Column("project_id", sa.BigInteger(), nullable=False),
        sa.Column("repo", sa.Text(), nullable=False),
        sa.Column("run_id", sa.BigInteger(), nullable=False),
        sa.Column("data", postgresql.JSONB(), nullable=False),
        sa.Column("read_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("typical_seconds", sa.Integer(), nullable=True),
        sa.Column("typical_read_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["project_id"], ["projects.id"], ondelete="CASCADE", name="workflow_run_reads_project_id_fkey"
        ),
        sa.PrimaryKeyConstraint("project_id", "repo", "run_id", name="workflow_run_reads_pkey"),
    )
    op.create_index("workflow_run_reads_read_idx", "workflow_run_reads", ["read_at"])


def downgrade() -> None:
    op.drop_index("workflow_run_reads_read_idx", table_name="workflow_run_reads")
    op.drop_table("workflow_run_reads")
