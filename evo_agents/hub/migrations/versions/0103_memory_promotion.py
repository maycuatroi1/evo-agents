"""The Curator promotes an agent's memories into the project's shared ones."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0103"
down_revision = "0102"
branch_labels = None
depends_on = None

ACTIONS_0102 = (
    "proposed",
    "dropped",
    "accepted",
    "rejected",
    "deferred",
    "planned",
    "built",
    "build_failed",
    "pull_opened",
    "judged",
    "merged",
    "left_open",
    "closed",
    "outcome",
    "skill_release",
)
NEW_ACTIONS = ("promoted",)
ACTIONS = (*ACTIONS_0102, *NEW_ACTIONS)
CHECK = "curator_ledger_action_check"

col = sa.column


def _actions(actions) -> None:
    op.create_check_constraint(CHECK, "curator_ledger", col("action").in_(actions))


def upgrade() -> None:
    op.add_column("proposals", sa.Column("promotion", postgresql.JSONB(astext_type=sa.Text()), nullable=True))
    op.add_column("memory_revisions", sa.Column("proposal_id", sa.BigInteger(), nullable=True))
    op.add_column("memories", sa.Column("promoted_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("memories", sa.Column("promoted_into", sa.BigInteger(), nullable=True))
    op.create_foreign_key(
        "memories_promoted_into_fkey", "memories", "memories", ["promoted_into"], ["id"], ondelete="SET NULL"
    )
    op.drop_constraint(CHECK, "curator_ledger", type_="check")
    _actions(ACTIONS)


def downgrade() -> None:
    ledger = sa.table("curator_ledger", col("action"))
    op.execute(ledger.delete().where(ledger.c.action.in_(NEW_ACTIONS)))
    op.drop_constraint(CHECK, "curator_ledger", type_="check")
    _actions(ACTIONS_0102)
    op.drop_constraint("memories_promoted_into_fkey", "memories", type_="foreignkey")
    op.drop_column("memories", "promoted_into")
    op.drop_column("memories", "promoted_at")
    op.drop_column("memory_revisions", "proposal_id")
    op.drop_column("proposals", "promotion")
