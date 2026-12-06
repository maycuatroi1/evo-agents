"""The opportunity a goal answers, a claim links, and a work item of the Loop goes from."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0145"
down_revision = "0144"
branch_labels = None
depends_on = None

MAX_LINKS = 20
LINKS_0135 = ("use_cases", "signal_keys", "problems")
OPPORTUNITIES = "opportunities"
CLAIMS = "canvas_claims"
CHECK = "canvas_claims_links_check"
GOALS = "goal_revisions"
GOAL_KEY = "goal_revisions_opportunity_id_fkey"
GOAL_CHECK = "goal_revisions_one_answer_check"
ITEMS = "loop_items"
ITEM_KEY = "loop_items_opportunity_id_fkey"
ITEM_INDEX = "loop_items_opportunity_idx"
COLUMN = "opportunity_id"

col = sa.column


def _check(names) -> None:
    op.drop_constraint(CHECK, CLAIMS, type_="check")
    op.create_check_constraint(CHECK, CLAIMS, sa.and_(*(sa.func.cardinality(col(name)) <= MAX_LINKS for name in names)))


def upgrade() -> None:
    op.add_column(CLAIMS, sa.Column(OPPORTUNITIES, postgresql.ARRAY(sa.Text()), server_default="{}", nullable=False))
    _check((*LINKS_0135, OPPORTUNITIES))
    op.add_column(GOALS, sa.Column(COLUMN, sa.BigInteger(), nullable=True))
    op.create_foreign_key(GOAL_KEY, GOALS, OPPORTUNITIES, [COLUMN], ["id"])
    op.create_check_constraint(GOAL_CHECK, GOALS, sa.or_(col("problem_id").is_(None), col(COLUMN).is_(None)))
    op.add_column(ITEMS, sa.Column(COLUMN, sa.BigInteger(), nullable=True))
    op.create_foreign_key(ITEM_KEY, ITEMS, OPPORTUNITIES, [COLUMN], ["id"], ondelete="SET NULL")
    op.create_index(ITEM_INDEX, ITEMS, [COLUMN], postgresql_where=col(COLUMN).is_not(None))


def downgrade() -> None:
    op.drop_index(ITEM_INDEX, table_name=ITEMS)
    op.drop_constraint(ITEM_KEY, ITEMS, type_="foreignkey")
    op.drop_column(ITEMS, COLUMN)
    op.drop_constraint(GOAL_CHECK, GOALS, type_="check")
    op.drop_constraint(GOAL_KEY, GOALS, type_="foreignkey")
    op.drop_column(GOALS, COLUMN)
    _check(LINKS_0135)
    op.drop_column(CLAIMS, OPPORTUNITIES)
