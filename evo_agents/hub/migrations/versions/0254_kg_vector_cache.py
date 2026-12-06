"""The vectors a project's builds embedded, by model and digest of their text: kg_vector_cache."""

import sqlalchemy as sa
from alembic import op

revision = "0254"
down_revision = "0253"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "kg_vector_cache",
        sa.Column("project_id", sa.BigInteger(), nullable=False),
        sa.Column("model", sa.Text(), nullable=False),
        sa.Column("digest", sa.Text(), nullable=False),
        sa.Column("vector", sa.LargeBinary(), nullable=False),
        sa.ForeignKeyConstraint(
            ["project_id"], ["projects.id"], ondelete="CASCADE", name="kg_vector_cache_project_id_fkey"
        ),
        sa.PrimaryKeyConstraint("project_id", "model", "digest", name="kg_vector_cache_pkey"),
    )


def downgrade() -> None:
    op.drop_table("kg_vector_cache")
