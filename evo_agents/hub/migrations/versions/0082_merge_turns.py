"""The turn of the hub's merge queue: one merge request of a target branch at a time, and its rebases in a row."""

import sqlalchemy as sa
from alembic import op

revision = "0082"
down_revision = "0081"
branch_labels = None
depends_on = None

TURN_STATES = ("rebasing", "testing", "merging")

col = sa.column


def upgrade() -> None:
    op.add_column("merge_queue", sa.Column("rebases", sa.SmallInteger(), server_default="0", nullable=False))
    op.create_check_constraint("merge_queue_rebases_check", "merge_queue", col("rebases") >= 0)
    op.create_index(
        "merge_queue_turn_key",
        "merge_queue",
        ["project_id", "repo", "target_branch"],
        unique=True,
        postgresql_where=col("state").in_(TURN_STATES),
    )


def downgrade() -> None:
    op.drop_index("merge_queue_turn_key", table_name="merge_queue")
    op.drop_constraint("merge_queue_rebases_check", "merge_queue", type_="check")
    op.drop_column("merge_queue", "rebases")
