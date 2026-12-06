"""Whether a project's knowledge graph is searched by meaning too."""

import sqlalchemy as sa
from alembic import op

revision = "0181"
down_revision = "0180"
branch_labels = None
depends_on = None

TABLE = "kg_semantic"
MODES = ("off", "index", "on")


def upgrade() -> None:
    op.create_table(
        TABLE,
        sa.Column("project_id", sa.BigInteger(), nullable=False),
        sa.Column("mode", sa.Text(), nullable=False),
        sa.Column("model", sa.Text(), nullable=False),
        sa.Column("updated_by", sa.BigInteger(), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE", name=f"{TABLE}_project_id_fkey"),
        sa.ForeignKeyConstraint(["updated_by"], ["users.id"], ondelete="SET NULL", name=f"{TABLE}_updated_by_fkey"),
        sa.PrimaryKeyConstraint("project_id", name=f"{TABLE}_pkey"),
        sa.CheckConstraint(sa.column("mode").in_(MODES), name=f"{TABLE}_mode_check"),
        sa.CheckConstraint("char_length(model) BETWEEN 1 AND 200", name=f"{TABLE}_model_check"),
    )


def downgrade() -> None:
    op.drop_table(TABLE)
