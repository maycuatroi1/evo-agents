"""The skills a run's Skill tool loaded, next to the tool's figures."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0087"
down_revision = "0086"
branch_labels = None
depends_on = None

CHECK = "run_tool_stats_skills_check"


def upgrade() -> None:
    op.add_column("run_tool_stats", sa.Column("skills", postgresql.JSONB(), nullable=True))
    skills = sa.column("skills", postgresql.JSONB())
    op.create_check_constraint(
        CHECK, "run_tool_stats", sa.or_(skills.is_(None), sa.func.jsonb_typeof(skills) == "array")
    )


def downgrade() -> None:
    op.drop_constraint(CHECK, "run_tool_stats", type_="check")
    op.drop_column("run_tool_stats", "skills")
