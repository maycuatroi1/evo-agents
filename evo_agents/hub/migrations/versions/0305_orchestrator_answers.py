"""The Orchestrator's answers in the owner's place, answered by nobody.

Revision ID: 0305
Revises: 0304
Create Date: 2026-12-06

Plan owner-asked-only-owner-calls, step 3. The Orchestrator of a project whose ops are on does the step of a decision
of reach, or of a credential request the hub did not answer itself, with the owner's rights and answers it in the
owner's place (``evo-agents worker ops answer-decision``): the decision keeps answered_via orchestrator and no person
who answered it. decisions_answerer_check, as 0304 set it, takes such a decision too: every row this revision finds
holds the narrower check already. The names below are copies of 0304's, never imports.

Going back gives each decision the Orchestrator answered the person it was asked of, else the owner of its run, as the
one who answered it, and puts 0304's check back.
"""

import sqlalchemy as sa
from alembic import op

revision = "0305"
down_revision = "0304"
branch_labels = None
depends_on = None

TABLE = "decisions"
ANSWERER = "decisions_answerer_check"
WAIT = "wait"
CREDENTIAL = "credential"
IN_PLACE = ("autopilot", "rule", "precedent")
ORCHESTRATOR = "orchestrator"

col = sa.column


def _answerer(*in_place: str) -> None:
    credential = sa.and_(col("category") == CREDENTIAL, col("credential_request").is_not(None))
    op.drop_constraint(ANSWERER, TABLE, type_="check")
    op.create_check_constraint(
        ANSWERER,
        TABLE,
        sa.or_(
            col("state") != "answered",
            col("answered_by").is_not(None),
            col("category") == WAIT,
            credential,
            col("answered_via").in_(in_place),
        ),
    )


def upgrade() -> None:
    _answerer(*IN_PLACE, ORCHESTRATOR)


def downgrade() -> None:
    decisions = sa.table(
        TABLE, col("id"), col("run_id"), col("state"), col("answered_by"), col("answered_via"), col("asked_of")
    )
    runs = sa.table("runs", col("id"), col("dispatched_by"))
    owner = sa.select(runs.c.dispatched_by).where(runs.c.id == decisions.c.run_id).scalar_subquery()
    op.execute(
        decisions.update()
        .where(
            decisions.c.answered_via == ORCHESTRATOR,
            decisions.c.state == "answered",
            decisions.c.answered_by.is_(None),
        )
        .values(answered_by=sa.func.coalesce(decisions.c.asked_of, owner))
    )
    _answerer(*IN_PLACE)
