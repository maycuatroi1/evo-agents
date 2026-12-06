"""The categories of a decision for each class of action that takes ask, and the person a decision is asked of."""

import sqlalchemy as sa
from alembic import op

revision = "0115"
down_revision = "0114"
branch_labels = None
depends_on = None

CATEGORIES_0114 = (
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
)
NEW = ("merge", "credential", "access")
CATEGORIES = (*CATEGORIES_0114, *NEW)

col = sa.column


def _check(values) -> None:
    op.drop_constraint("decisions_category_check", "decisions", type_="check")
    op.create_check_constraint("decisions_category_check", "decisions", col("category").in_(values))


def upgrade() -> None:
    _check(CATEGORIES)
    op.add_column("decisions", sa.Column("asked_of", sa.BigInteger(), nullable=True))
    op.create_foreign_key("decisions_asked_of_fkey", "decisions", "users", ["asked_of"], ["id"], ondelete="RESTRICT")


def downgrade() -> None:
    decisions = sa.table("decisions", col("category"))
    op.execute(decisions.delete().where(decisions.c.category.in_(NEW)))
    op.drop_constraint("decisions_asked_of_fkey", "decisions", type_="foreignkey")
    op.drop_column("decisions", "asked_of")
    _check(CATEGORIES_0114)
