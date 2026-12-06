"""Account usage: what the last rate_limit_event a run reported said of an account, and when."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0028"
down_revision = "0027"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("accounts", sa.Column("last_usage", postgresql.JSONB(), nullable=True))
    op.add_column("accounts", sa.Column("last_usage_at", sa.DateTime(timezone=True), nullable=True))
    op.create_check_constraint(
        "accounts_last_usage_check",
        "accounts",
        sa.func.jsonb_typeof(sa.column("last_usage")) == "object",
    )


def downgrade() -> None:
    op.drop_constraint("accounts_last_usage_check", "accounts", type_="check")
    op.drop_column("accounts", "last_usage_at")
    op.drop_column("accounts", "last_usage")
