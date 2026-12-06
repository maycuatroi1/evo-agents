"""No chat budget: the runs of a chat's agents no longer stop at a cost the chat sets."""

import sqlalchemy as sa
from alembic import op

revision = "0072"
down_revision = "0071"
branch_labels = None
depends_on = None

DEFAULT_BUDGET_USD = 5
MAX_BUDGET_USD = 1000

col = sa.column


def upgrade() -> None:
    op.drop_constraint("chats_budget_check", "chats", type_="check")
    op.drop_column("chats", "budget_usd")


def downgrade() -> None:
    op.add_column("chats", sa.Column("budget_usd", sa.Double(), server_default=str(DEFAULT_BUDGET_USD), nullable=False))
    op.create_check_constraint(
        "chats_budget_check", "chats", sa.and_(col("budget_usd") > 0, col("budget_usd") <= MAX_BUDGET_USD)
    )
