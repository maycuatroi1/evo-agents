"""The outcome of the work an ask, a mention or a reassignment handed an agent."""

import sqlalchemy as sa
from alembic import op

revision = "0273"
down_revision = "0272"
branch_labels = None
depends_on = None

OUTCOMES = ("met", "not_met")
OUTCOME_CHECK = "agent_ask_briefs_outcome_check"


def upgrade() -> None:
    op.add_column("agent_ask_briefs", sa.Column("outcome", sa.Text(), nullable=True))
    op.create_check_constraint(OUTCOME_CHECK, "agent_ask_briefs", sa.column("outcome").in_(OUTCOMES))
    op.add_column("agent_ask_briefs", sa.Column("outcome_left", sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_constraint(OUTCOME_CHECK, "agent_ask_briefs", type_="check")
    op.drop_column("agent_ask_briefs", "outcome_left")
    op.drop_column("agent_ask_briefs", "outcome")
