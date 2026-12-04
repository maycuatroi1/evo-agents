"""When the hub reminded the person a decision is asked of, when a person reversed an answer the hub gave in their
place, and the hub's answers in a person's place answered by nobody.

Revision ID: 0292
Revises: 0291
Create Date: 2026-12-04

Plan decisions-without-owner-waits, step 1. decisions gains reminded_at, when the hub reminded the person asked and
asked the project's backup answerers (``decisions.escalate_after_hours`` of its policy), and reversed_at, when a
person reversed the answer the hub gave in their place. Both are NULL on every row this revision finds: no decision
was reminded or reversed before it. decisions_answerer_check, which 0177 made to let a wait and a credential request
the hub answered be answered by nobody, takes a decision answered through the autopilot or a rule too
(answered_via autopilot or rule): every row this revision finds holds the narrower check already. The names below are
copies of 0177's, never imports.

Going back gives each decision the hub answered in a person's place the person it was asked of, else the owner of its
run, as the one who answered it, puts 0177's check back, and drops both columns.
"""

import sqlalchemy as sa
from alembic import op

revision = "0292"
down_revision = "0291"
branch_labels = None
depends_on = None

TABLE = "decisions"
ANSWERER = "decisions_answerer_check"
WAIT = "wait"
CREDENTIAL = "credential"
IN_PLACE = ("autopilot", "rule")

col = sa.column


def _answerer(*nobody) -> None:
    credential = sa.and_(col("category") == CREDENTIAL, col("credential_request").is_not(None))
    op.drop_constraint(ANSWERER, TABLE, type_="check")
    op.create_check_constraint(
        ANSWERER,
        TABLE,
        sa.or_(
            col("state") != "answered", col("answered_by").is_not(None), col("category") == WAIT, credential, *nobody
        ),
    )


def upgrade() -> None:
    op.add_column(TABLE, sa.Column("reminded_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column(TABLE, sa.Column("reversed_at", sa.DateTime(timezone=True), nullable=True))
    _answerer(col("answered_via").in_(IN_PLACE))


def downgrade() -> None:
    decisions = sa.table(
        TABLE, col("id"), col("run_id"), col("state"), col("answered_by"), col("answered_via"), col("asked_of")
    )
    runs = sa.table("runs", col("id"), col("dispatched_by"))
    owner = sa.select(runs.c.dispatched_by).where(runs.c.id == decisions.c.run_id).scalar_subquery()
    op.execute(
        decisions.update()
        .where(
            decisions.c.answered_via.in_(IN_PLACE),
            decisions.c.state == "answered",
            decisions.c.answered_by.is_(None),
        )
        .values(answered_by=sa.func.coalesce(decisions.c.asked_of, owner))
    )
    _answerer()
    op.drop_column(TABLE, "reversed_at")
    op.drop_column(TABLE, "reminded_at")
