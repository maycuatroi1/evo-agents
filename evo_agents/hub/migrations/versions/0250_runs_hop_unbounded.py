"""No hop limit: a chat run may be at any hop of its chain."""

import sqlalchemy as sa
from alembic import op

revision = "0250"
down_revision = "0249"
branch_labels = None
depends_on = None

MAX_HOPS_0032 = 3
CHECK = "runs_hop_check"

col = sa.column


def upgrade() -> None:
    op.drop_constraint(CHECK, "runs", type_="check")
    op.create_check_constraint(CHECK, "runs", col("hop") >= 1)


def downgrade() -> None:
    runs = sa.table("runs", col("hop"))
    op.execute(sa.update(runs).values(hop=MAX_HOPS_0032).where(runs.c.hop > MAX_HOPS_0032))
    op.drop_constraint(CHECK, "runs", type_="check")
    op.create_check_constraint(CHECK, "runs", col("hop").between(1, MAX_HOPS_0032))
