"""The KG settings of a project and the history of their changes."""

import sqlalchemy as sa
from alembic import op

revision = "0196"
down_revision = "0195"
branch_labels = None
depends_on = None

SETTINGS = "kg_settings"
CHANGES = "kg_settings_changes"
KINDS = ("set", "undo")


def upgrade() -> None:
    op.create_table(
        SETTINGS,
        sa.Column("project_id", sa.BigInteger(), nullable=False),
        sa.Column("overrides", sa.dialects.postgresql.JSONB(), nullable=False),
        sa.Column("updated_by", sa.BigInteger(), nullable=True),
        sa.Column("updated_run_id", sa.BigInteger(), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(
            ["project_id"], ["projects.id"], ondelete="CASCADE", name=f"{SETTINGS}_project_id_fkey"
        ),
        sa.ForeignKeyConstraint(["updated_by"], ["users.id"], ondelete="SET NULL", name=f"{SETTINGS}_updated_by_fkey"),
        sa.ForeignKeyConstraint(
            ["updated_run_id"], ["runs.id"], ondelete="SET NULL", name=f"{SETTINGS}_updated_run_id_fkey"
        ),
        sa.PrimaryKeyConstraint("project_id", name=f"{SETTINGS}_pkey"),
    )
    op.create_table(
        CHANGES,
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("project_id", sa.BigInteger(), nullable=False),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("changed_by", sa.BigInteger(), nullable=True),
        sa.Column("run_id", sa.BigInteger(), nullable=True),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("figures", sa.dialects.postgresql.JSONB(), nullable=True),
        sa.Column("before", sa.dialects.postgresql.JSONB(), nullable=False),
        sa.Column("after", sa.dialects.postgresql.JSONB(), nullable=False),
        sa.Column("undoes", sa.BigInteger(), nullable=True),
        sa.Column("changed_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE", name=f"{CHANGES}_project_id_fkey"),
        sa.ForeignKeyConstraint(["changed_by"], ["users.id"], ondelete="SET NULL", name=f"{CHANGES}_changed_by_fkey"),
        sa.ForeignKeyConstraint(["run_id"], ["runs.id"], ondelete="SET NULL", name=f"{CHANGES}_run_id_fkey"),
        sa.ForeignKeyConstraint(["undoes"], [f"{CHANGES}.id"], ondelete="SET NULL", name=f"{CHANGES}_undoes_fkey"),
        sa.PrimaryKeyConstraint("id", name=f"{CHANGES}_pkey"),
        sa.CheckConstraint(sa.column("kind").in_(KINDS), name=f"{CHANGES}_kind_check"),
    )
    op.create_index(f"{CHANGES}_project_idx", CHANGES, ["project_id", "id"])


def downgrade() -> None:
    op.drop_table(CHANGES)
    op.drop_table(SETTINGS)
