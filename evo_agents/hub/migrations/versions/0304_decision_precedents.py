"""The decision whose answer the hub gave a question asked again: decisions.precedent_id.

Revision ID: 0304 (revises 0303). The answerer check takes a decision answered through a precedent by nobody."""

import sqlalchemy as sa
from alembic import op

revision = "0304"
down_revision = "0303"
branch_labels = None
depends_on = None

TABLE = "decisions"
ANSWERER = "decisions_answerer_check"
FOREIGN_KEY = "decisions_precedent_id_fkey"
WAIT = "wait"
CREDENTIAL = "credential"
IN_PLACE = ("autopilot", "rule")
PRECEDENT = "precedent"

col = sa.column


def _answerer(*vias: str) -> None:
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
            col("answered_via").in_(vias),
        ),
    )


def upgrade() -> None:
    op.add_column(TABLE, sa.Column("precedent_id", sa.BigInteger(), nullable=True))
    op.create_foreign_key(FOREIGN_KEY, TABLE, TABLE, ["precedent_id"], ["id"], ondelete="SET NULL")
    _answerer(*IN_PLACE, PRECEDENT)


def downgrade() -> None:
    decisions = sa.table(
        TABLE, col("id"), col("run_id"), col("state"), col("answered_by"), col("answered_via"), col("asked_of")
    )
    runs = sa.table("runs", col("id"), col("dispatched_by"))
    owner = sa.select(runs.c.dispatched_by).where(runs.c.id == decisions.c.run_id).scalar_subquery()
    op.execute(
        decisions.update()
        .where(
            decisions.c.answered_via == PRECEDENT,
            decisions.c.state == "answered",
            decisions.c.answered_by.is_(None),
        )
        .values(answered_by=sa.func.coalesce(decisions.c.asked_of, owner))
    )
    _answerer(*IN_PLACE)
    op.drop_constraint(FOREIGN_KEY, TABLE, type_="foreignkey")
    op.drop_column(TABLE, "precedent_id")
