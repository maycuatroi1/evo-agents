"""finding_fixes, finding_fix_reads: merged pull requests naming a Curator finding as fixed, each repo's last read.

Revision ID: 0314 (revises 0313)."""

import sqlalchemy as sa
from alembic import op

revision = "0314"
down_revision = "0313"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "finding_fixes",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("project_id", sa.BigInteger(), nullable=False),
        sa.Column("finding_id", sa.BigInteger(), nullable=False),
        sa.Column("repo", sa.Text(), nullable=False),
        sa.Column("number", sa.Integer(), nullable=False),
        sa.Column("url", sa.Text(), nullable=True),
        sa.Column("merge_sha", sa.Text(), nullable=True),
        sa.Column("merged_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.ForeignKeyConstraint(
            ["project_id"], ["projects.id"], ondelete="CASCADE", name="finding_fixes_project_id_fkey"
        ),
        sa.ForeignKeyConstraint(
            ["finding_id"], ["findings.id"], ondelete="CASCADE", name="finding_fixes_finding_id_fkey"
        ),
        sa.PrimaryKeyConstraint("id", name="finding_fixes_pkey"),
        sa.UniqueConstraint("finding_id", "repo", "number", name="finding_fixes_pull_key"),
    )
    op.create_index("finding_fixes_project_idx", "finding_fixes", ["project_id", "finding_id"])
    op.create_table(
        "finding_fix_reads",
        sa.Column("project_id", sa.BigInteger(), nullable=False),
        sa.Column("repo", sa.Text(), nullable=False),
        sa.Column("read_until", sa.DateTime(timezone=True), nullable=False),
        sa.Column("read_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.ForeignKeyConstraint(
            ["project_id"], ["projects.id"], ondelete="CASCADE", name="finding_fix_reads_project_id_fkey"
        ),
        sa.PrimaryKeyConstraint("project_id", "repo", name="finding_fix_reads_pkey"),
    )


def downgrade() -> None:
    op.drop_table("finding_fix_reads")
    op.drop_index("finding_fixes_project_idx", table_name="finding_fixes")
    op.drop_table("finding_fixes")
