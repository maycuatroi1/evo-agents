"""A run of any kind may be asked to finish: the owner's answer with an option that ends the run."""

import sqlalchemy as sa
from alembic import op

revision = "0302"
down_revision = "0301"
branch_labels = None
depends_on = None

FINISH_KINDS_0120 = ("author", "browser")

col = sa.column


def upgrade() -> None:
    op.drop_constraint("runs_finish_check", "runs", type_="check")


def downgrade() -> None:
    runs = sa.table("runs", col("kind"), col("finish_requested_at"))
    op.execute(
        runs.update()
        .where(runs.c.finish_requested_at.is_not(None), runs.c.kind.not_in(FINISH_KINDS_0120))
        .values(finish_requested_at=None)
    )
    rule = sa.or_(col("finish_requested_at").is_(None), col("kind").in_(FINISH_KINDS_0120))
    op.create_check_constraint("runs_finish_check", "runs", rule)
