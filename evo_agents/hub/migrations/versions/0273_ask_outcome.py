"""The outcome of the work an ask, a mention or a reassignment handed an agent.

Revision ID: 0273
Revises: 0272
Create Date: 2026-11-30

agent_ask_briefs takes outcome, what the agent that took handed work (an ask, a mention, a reassignment) recorded of
it with ``evo-agents worker agent answer --outcome`` (``evo_agents.hub.server.agents.service.asks``): met or not_met,
the words of system_traces.outcome (0270), NULL when it recorded none; and outcome_left, what it named as still to do
(``--left``), NULL for nothing. A run handed work with no brief gets a row with an empty brief when its agent records
an outcome. Both columns allow NULL and have no default, nothing is backfilled, and the code before it runs on the
schema after it.

Going back drops the two columns, with what they recorded.
"""

import sqlalchemy as sa
from alembic import op

revision = "0273"
down_revision = "0272"
branch_labels = None
depends_on = None

OUTCOMES = ("met", "not_met")  # evo_agents.hub.server.work_status.OUTCOMES, a copy
OUTCOME_CHECK = "agent_ask_briefs_outcome_check"


def upgrade() -> None:
    op.add_column("agent_ask_briefs", sa.Column("outcome", sa.Text(), nullable=True))
    op.create_check_constraint(OUTCOME_CHECK, "agent_ask_briefs", sa.column("outcome").in_(OUTCOMES))
    op.add_column("agent_ask_briefs", sa.Column("outcome_left", sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_constraint(OUTCOME_CHECK, "agent_ask_briefs", type_="check")
    op.drop_column("agent_ask_briefs", "outcome_left")
    op.drop_column("agent_ask_briefs", "outcome")
