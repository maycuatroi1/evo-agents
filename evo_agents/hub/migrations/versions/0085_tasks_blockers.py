"""What a task waits on, and when a sprint turned active: tasks_blockers and tasks_sprints.activated_at."""

import sqlalchemy as sa
from alembic import op

revision = "0085"
down_revision = "0084"
branch_labels = None
depends_on = None

TABLE = "tasks_blockers"
MAX_REASON_CHARS = 1000

col = sa.column


def _key(column: str, target: str, *, ondelete: str) -> sa.ForeignKeyConstraint:
    return sa.ForeignKeyConstraint([column], [f"{target}.id"], ondelete=ondelete, name=f"{TABLE}_{column}_fkey")


def upgrade() -> None:
    waiting_user, waiting_task, waiting_text = col("waiting_user_id"), col("waiting_task_id"), col("waiting_text")
    op.create_table(
        TABLE,
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("task_id", sa.BigInteger(), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("waiting_user_id", sa.BigInteger(), nullable=True),
        sa.Column("waiting_task_id", sa.BigInteger(), nullable=True),
        sa.Column("waiting_text", sa.Text(), nullable=True),
        sa.Column("since", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("created_by", sa.BigInteger(), nullable=False),
        sa.Column("cleared_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("cleared_by", sa.BigInteger(), nullable=True),
        _key("task_id", "tasks_items", ondelete="CASCADE"),
        _key("waiting_user_id", "users", ondelete="RESTRICT"),
        _key("waiting_task_id", "tasks_items", ondelete="CASCADE"),
        _key("created_by", "users", ondelete="RESTRICT"),
        _key("cleared_by", "users", ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id", name=f"{TABLE}_pkey"),
        sa.CheckConstraint(
            sa.func.num_nonnulls(waiting_user, waiting_task, waiting_text) == 1, name=f"{TABLE}_waiting_check"
        ),
        sa.CheckConstraint(sa.or_(waiting_task.is_(None), waiting_task != col("task_id")), name=f"{TABLE}_self_check"),
        sa.CheckConstraint(
            sa.func.char_length(col("reason")).between(1, MAX_REASON_CHARS), name=f"{TABLE}_reason_check"
        ),
        sa.CheckConstraint(col("cleared_at").is_(None) == col("cleared_by").is_(None), name=f"{TABLE}_cleared_check"),
    )
    op.create_index(f"{TABLE}_task_idx", TABLE, ["task_id", "id"])
    op.create_index(f"{TABLE}_open_idx", TABLE, ["task_id"], postgresql_where=col("cleared_at").is_(None))
    op.add_column("tasks_sprints", sa.Column("activated_at", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    op.drop_column("tasks_sprints", "activated_at")
    op.drop_table(TABLE)
