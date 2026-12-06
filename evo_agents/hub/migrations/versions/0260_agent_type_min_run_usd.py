"""The cost floor of an agent type's run: project_agent_types.min_run_usd."""

import sqlalchemy as sa
from alembic import op

revision = "0260"
down_revision = "0259"
branch_labels = None
depends_on = None

CHECK = "project_agent_types_min_run_usd_check"


def upgrade() -> None:
    op.add_column("project_agent_types", sa.Column("min_run_usd", sa.Double(), nullable=True))
    floor = sa.column("min_run_usd")
    op.create_check_constraint(CHECK, "project_agent_types", sa.or_(floor.is_(None), floor > 0))


def downgrade() -> None:
    op.drop_constraint(CHECK, "project_agent_types", type_="check")
    op.drop_column("project_agent_types", "min_run_usd")
