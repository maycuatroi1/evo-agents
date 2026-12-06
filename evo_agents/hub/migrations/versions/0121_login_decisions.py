"""The decision a run's agent asks to have a browser identity logged in."""

import sqlalchemy as sa
from alembic import op

revision = "0121"
down_revision = "0120"
branch_labels = None
depends_on = None

CATEGORIES_0115 = (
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
)
CATEGORY = "login"
CATEGORIES = (*CATEGORIES_0115, CATEGORY)

col = sa.column


def _check(values) -> None:
    op.drop_constraint("decisions_category_check", "decisions", type_="check")
    op.create_check_constraint("decisions_category_check", "decisions", col("category").in_(values))


def upgrade() -> None:
    _check(CATEGORIES)


def downgrade() -> None:
    decisions = sa.table("decisions", col("category"))
    op.execute(decisions.delete().where(decisions.c.category == CATEGORY))
    _check(CATEGORIES_0115)
