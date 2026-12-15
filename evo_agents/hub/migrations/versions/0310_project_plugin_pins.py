"""project_plugin_pins: the plugin pages a project's admins pin to its menu, in their order.

Revision ID: 0310 (revises 0309)."""

import sqlalchemy as sa
from alembic import op

revision = "0310"
down_revision = "0309"
branch_labels = None
depends_on = None

TABLE = "project_plugin_pins"


def upgrade() -> None:
    op.create_table(
        TABLE,
        sa.Column("project_id", sa.BigInteger(), nullable=False),
        sa.Column("plugin_id", sa.BigInteger(), nullable=False),
        sa.Column("page", sa.Text(), nullable=False),
        sa.Column("position", sa.SmallInteger(), nullable=False),
        sa.Column("pinned_by", sa.BigInteger(), nullable=True),
        sa.Column("pinned_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE", name=f"{TABLE}_project_id_fkey"),
        sa.ForeignKeyConstraint(["plugin_id"], ["plugins.id"], ondelete="CASCADE", name=f"{TABLE}_plugin_id_fkey"),
        sa.ForeignKeyConstraint(["pinned_by"], ["users.id"], ondelete="SET NULL", name=f"{TABLE}_pinned_by_fkey"),
        sa.PrimaryKeyConstraint("project_id", "plugin_id", "page", name=f"{TABLE}_pkey"),
    )


def downgrade() -> None:
    op.drop_table(TABLE)
