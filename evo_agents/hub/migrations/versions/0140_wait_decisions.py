"""A plan run waits for a time or an event of the hub, and a decision stays open on an answer that says not yet."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0140"
down_revision = "0139"
branch_labels = None
depends_on = None

CATEGORIES_0121 = (
    "deploy",
    "delete_data",
    "live_migration",
    "external_send",
    "spend_money",
    "architecture",
    "scope",
    "question",
    "triage",
    "release",
    "loop",
    "autonomy",
    "merge",
    "credential",
    "access",
    "login",
)
CATEGORY = "wait"
CATEGORIES = (*CATEGORIES_0121, CATEGORY)
TABLE = "decisions"
ANSWERED_BY_0010 = "decisions_check2"  # (state = 'answered') = (answered_by IS NOT NULL), as 0010 named it
ANSWERED_BY = "decisions_answered_by_check"
ANSWERER = "decisions_answerer_check"

col = sa.column


def _check(values) -> None:
    op.drop_constraint("decisions_category_check", TABLE, type_="check")
    op.create_check_constraint("decisions_category_check", TABLE, col("category").in_(values))


def upgrade() -> None:
    _check(CATEGORIES)
    op.add_column(TABLE, sa.Column("wake_at", sa.DateTime(timezone=True)))
    op.add_column(TABLE, sa.Column("wake_on", postgresql.JSONB()))
    op.add_column(TABLE, sa.Column("held_at", sa.DateTime(timezone=True)))
    answered = col("state") == "answered"
    op.drop_constraint(ANSWERED_BY_0010, TABLE, type_="check")
    op.create_check_constraint(ANSWERED_BY, TABLE, sa.or_(col("answered_by").is_(None), answered))
    op.create_check_constraint(
        ANSWERER, TABLE, sa.or_(~answered, col("answered_by").is_not(None), col("category") == CATEGORY)
    )


def downgrade() -> None:
    decisions = sa.table(TABLE, col("category"))
    op.execute(decisions.delete().where(decisions.c.category == CATEGORY))
    op.drop_constraint(ANSWERER, TABLE, type_="check")
    op.drop_constraint(ANSWERED_BY, TABLE, type_="check")
    op.create_check_constraint(ANSWERED_BY_0010, TABLE, (col("state") == "answered") == col("answered_by").is_not(None))
    op.drop_column(TABLE, "held_at")
    op.drop_column(TABLE, "wake_on")
    op.drop_column(TABLE, "wake_at")
    _check(CATEGORIES_0121)
