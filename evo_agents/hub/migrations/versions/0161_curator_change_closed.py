"""A Curator change left open with no plan may be closed by hand."""

import sqlalchemy as sa
from alembic import op

revision = "0161"
down_revision = "0160"
branch_labels = None
depends_on = None

PLANNED_CHECK = "curator_changes_planned_check"
PLANLESS = ("open", "closed")

col = sa.column


def _planned_check(planless) -> None:
    op.drop_constraint(PLANNED_CHECK, "curator_changes", type_="check")
    op.create_check_constraint(
        PLANNED_CHECK,
        "curator_changes",
        sa.or_(
            planless,
            sa.and_(
                col("plan_id").is_not(None),
                col("repo").is_not(None),
                col("branch").is_not(None),
                col("forge").is_not(None),
            ),
        ),
    )


def upgrade() -> None:
    _planned_check(col("state").in_(PLANLESS))


def downgrade() -> None:
    changes = sa.table("curator_changes", col("state"), col("plan_id"), col("repo"), col("branch"), col("forge"))
    planless = sa.or_(
        changes.c.plan_id.is_(None), changes.c.repo.is_(None), changes.c.branch.is_(None), changes.c.forge.is_(None)
    )
    op.execute(changes.update().where(changes.c.state == "closed", planless).values(state="open"))
    _planned_check(col("state") == "open")
