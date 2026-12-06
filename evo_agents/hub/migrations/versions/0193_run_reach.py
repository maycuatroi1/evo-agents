"""Run reach: the optional groups a member's runs that run as them may reach."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0193"
down_revision = "0192"
branch_labels = None
depends_on = None

GROUPS = ["agents", "workers", "curator"]
col = sa.column


def upgrade() -> None:
    op.add_column("users", sa.Column("run_reach", postgresql.ARRAY(sa.Text()), server_default="{}", nullable=False))
    op.create_check_constraint(
        "users_run_reach_check", "users", col("run_reach").op("<@")(postgresql.array(GROUPS, type_=sa.Text()))
    )


def downgrade() -> None:
    op.drop_constraint("users_run_reach_check", "users", type_="check")
    op.drop_column("users", "run_reach")
