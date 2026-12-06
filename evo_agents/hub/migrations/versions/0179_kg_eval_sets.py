"""The retrieval question sets of the knowledge graph."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0179"
down_revision = "0178"
branch_labels = None
depends_on = None

TABLE = "kg_eval_sets"


def upgrade() -> None:
    op.create_table(
        TABLE,
        sa.Column("project_id", sa.BigInteger(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("questions", postgresql.JSONB(), nullable=False),
        sa.Column("digest", sa.Text(), nullable=False),
        sa.Column("created_by", sa.BigInteger(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE", name=f"{TABLE}_project_id_fkey"),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"], ondelete="SET NULL", name=f"{TABLE}_created_by_fkey"),
        sa.PrimaryKeyConstraint("project_id", "version", name=f"{TABLE}_pkey"),
        sa.CheckConstraint("version >= 1", name=f"{TABLE}_version_check"),
    )


def downgrade() -> None:
    op.drop_table(TABLE)
