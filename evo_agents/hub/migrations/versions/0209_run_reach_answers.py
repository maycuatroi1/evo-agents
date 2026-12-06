"""Run reach: answers joins the groups a member's runs that run as them may reach."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0209"
down_revision = "0208"
branch_labels = None
depends_on = None

CHECK = "users_run_reach_check"
BEFORE = ["agents", "workers", "curator", "releases"]
GROUPS = [*BEFORE, "answers"]
col = sa.column


def _check(groups: list[str]) -> None:
    op.create_check_constraint(CHECK, "users", col("run_reach").op("<@")(postgresql.array(groups, type_=sa.Text())))


def upgrade() -> None:
    op.drop_constraint(CHECK, "users", type_="check")
    _check(GROUPS)


def downgrade() -> None:
    op.drop_constraint(CHECK, "users", type_="check")
    users = sa.table("users", col("run_reach", postgresql.ARRAY(sa.Text())))
    reach = users.c.run_reach
    op.execute(
        users.update()
        .where(sa.literal("answers") == sa.any_(reach))
        .values(run_reach=sa.func.array_remove(reach, "answers"))
    )
    _check(BEFORE)
