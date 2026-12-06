"""Plan run choices: a member's last choice in the Run plan dialog of a project."""

import sqlalchemy as sa
from alembic import op

revision = "0238"
down_revision = "0237"
branch_labels = None
depends_on = None

TABLE = "plan_run_choices"
TARGETS = ("worker", "system")

col = sa.column


def _key(column: str, target: str) -> sa.ForeignKeyConstraint:
    return sa.ForeignKeyConstraint([column], [f"{target}.id"], ondelete="CASCADE", name=f"{TABLE}_{column}_fkey")


def upgrade() -> None:
    op.create_table(
        TABLE,
        sa.Column("user_id", sa.BigInteger(), nullable=False),
        sa.Column("project_id", sa.BigInteger(), nullable=False),
        sa.Column("target", sa.Text(), nullable=False),
        sa.Column("system", sa.Text(), nullable=True),
        sa.Column("agent", sa.Text(), nullable=True),
        sa.Column("runtime", sa.Text(), nullable=False),
        sa.Column("model", sa.Text(), nullable=True),
        sa.Column("mode", sa.Text(), nullable=False),
        sa.Column("timeout_h", sa.Integer(), nullable=False),
        sa.Column("session_per_step", sa.Boolean(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        _key("user_id", "users"),
        _key("project_id", "projects"),
        sa.PrimaryKeyConstraint("user_id", "project_id", name=f"{TABLE}_pkey"),
        sa.CheckConstraint(
            sa.and_(col("target").in_(TARGETS), (col("target") == "system") == col("system").is_not(None)),
            name=f"{TABLE}_check",
        ),
    )
    op.create_index(f"{TABLE}_project_idx", TABLE, ["project_id"])


def downgrade() -> None:
    op.drop_table(TABLE)
