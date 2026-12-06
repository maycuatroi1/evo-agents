"""A self-managed project, and the project a plugin was installed for."""

import sqlalchemy as sa
from alembic import op

revision = "0170"
down_revision = "0169"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("projects", sa.Column("self_managed", sa.Boolean(), server_default=sa.false(), nullable=False))
    op.add_column(
        "projects",
        sa.Column("trusted_owners", sa.ARRAY(sa.Text()), server_default="{}", nullable=False),
    )
    op.add_column("plugins", sa.Column("project_id", sa.BigInteger(), nullable=True))
    op.create_foreign_key("plugins_project_id_fkey", "plugins", "projects", ["project_id"], ["id"], ondelete="RESTRICT")


def downgrade() -> None:
    op.drop_constraint("plugins_project_id_fkey", "plugins", type_="foreignkey")
    op.drop_column("plugins", "project_id")
    op.drop_column("projects", "trusted_owners")
    op.drop_column("projects", "self_managed")
