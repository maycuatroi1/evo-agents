"""The confirmed answers a run's prompt carried."""

import sqlalchemy as sa
from alembic import op

revision = "0175"
down_revision = "0174"
branch_labels = None
depends_on = None

TABLE = "context_answer_loads"


def _key(column: str, target: str) -> sa.ForeignKeyConstraint:
    return sa.ForeignKeyConstraint([column], [f"{target}.id"], ondelete="CASCADE", name=f"{TABLE}_{column}_fkey")


def upgrade() -> None:
    op.create_table(
        TABLE,
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("run_id", sa.BigInteger(), nullable=False),
        sa.Column("project_id", sa.BigInteger(), nullable=False),
        sa.Column("source", sa.Text(), nullable=False),
        sa.Column("source_id", sa.BigInteger(), nullable=False),
        sa.Column("scope_key", sa.Text(), nullable=False),
        sa.Column("loaded_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        _key("run_id", "runs"),
        _key("project_id", "projects"),
        sa.PrimaryKeyConstraint("id", name=f"{TABLE}_pkey"),
        sa.UniqueConstraint("run_id", "source", "source_id", name=f"{TABLE}_key"),
        sa.CheckConstraint(sa.column("source").in_(("decision", "memory")), name=f"{TABLE}_source_check"),
    )
    op.create_index(f"{TABLE}_project_idx", TABLE, ["project_id", "loaded_at"])


def downgrade() -> None:
    op.drop_table(TABLE)
