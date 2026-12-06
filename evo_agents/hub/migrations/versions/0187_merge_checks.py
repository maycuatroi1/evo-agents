"""The merge checks of pull requests on github.com."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0187"
down_revision = "0186"
branch_labels = None
depends_on = None

TABLE = "merge_checks"
STATES = ("judging", "passed", "failed")


def _key(column: str, target: str, *, ondelete: str) -> sa.ForeignKeyConstraint:
    return sa.ForeignKeyConstraint([column], [f"{target}.id"], ondelete=ondelete, name=f"{TABLE}_{column}_fkey")


def upgrade() -> None:
    col = sa.column
    op.create_table(
        TABLE,
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("project_id", sa.BigInteger(), nullable=False),
        sa.Column("repo", sa.Text(), nullable=False),
        sa.Column("number", sa.Integer(), nullable=False),
        sa.Column("run_id", sa.BigInteger(), nullable=True),
        sa.Column("plan_id", sa.Text(), nullable=True),
        sa.Column("model", sa.Text(), nullable=True),
        sa.Column("title", sa.Text(), nullable=True),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("web_url", sa.Text(), nullable=True),
        sa.Column("source_branch", sa.Text(), nullable=False),
        sa.Column("base_branch", sa.Text(), nullable=False),
        sa.Column("head_sha", sa.Text(), nullable=False),
        sa.Column("base_sha", sa.Text(), nullable=True),
        sa.Column("state", sa.Text(), server_default="judging", nullable=False),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("verdict", postgresql.JSONB(), nullable=True),
        sa.Column("risk", postgresql.JSONB(), nullable=True),
        sa.Column("judge_run_id", sa.BigInteger(), nullable=True),
        sa.Column("judge_key", sa.Text(), nullable=True),
        sa.Column("judge_attempts", sa.SmallInteger(), server_default="0", nullable=False),
        sa.Column("decision_id", sa.BigInteger(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        _key("project_id", "projects", ondelete="CASCADE"),
        _key("run_id", "runs", ondelete="SET NULL"),
        _key("judge_run_id", "runs", ondelete="SET NULL"),
        _key("decision_id", "decisions", ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id", name=f"{TABLE}_pkey"),
        sa.UniqueConstraint("project_id", "repo", "number", name=f"{TABLE}_project_id_repo_number_key"),
        sa.CheckConstraint(col("state").in_(STATES), name=f"{TABLE}_state_check"),
        sa.CheckConstraint(col("judge_attempts") >= 0, name=f"{TABLE}_judge_attempts_check"),
    )
    op.create_index(f"{TABLE}_state_idx", TABLE, ["state", "id"])
    op.create_index(f"{TABLE}_judge_run_idx", TABLE, ["judge_run_id"])


def downgrade() -> None:
    op.drop_table(TABLE)
