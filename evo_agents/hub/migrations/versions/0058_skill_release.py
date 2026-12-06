"""The Curator's changes of a harness whose replays won: the ledger's line of the global skill the hub publishes."""

import sqlalchemy as sa
from alembic import op

revision = "0058"
down_revision = "0057"
branch_labels = None
depends_on = None

ACTIONS_0057 = (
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
)
NEW_ACTIONS = ("skill_release",)
ACTIONS = (*ACTIONS_0057, *NEW_ACTIONS)

col = sa.column


def _actions(actions) -> None:
    op.create_check_constraint("curator_ledger_action_check", "curator_ledger", col("action").in_(actions))


def upgrade() -> None:
    op.drop_constraint("curator_ledger_action_check", "curator_ledger", type_="check")
    _actions(ACTIONS)


def downgrade() -> None:
    ledger = sa.table("curator_ledger", col("action"))
    op.execute(ledger.delete().where(ledger.c.action.in_(NEW_ACTIONS)))
    op.drop_constraint("curator_ledger_action_check", "curator_ledger", type_="check")
    _actions(ACTIONS_0057)
