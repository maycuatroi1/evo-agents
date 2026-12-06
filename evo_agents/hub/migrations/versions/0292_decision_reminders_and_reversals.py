"""When the hub reminded the person a decision is asked of, when a person reversed an answer the hub gave in their
place, and the hub's answers in a person's place answered by nobody."""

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
