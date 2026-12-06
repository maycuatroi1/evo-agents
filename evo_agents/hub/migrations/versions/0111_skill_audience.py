"""Who a global skill is for: skills.audience."""

import sqlalchemy as sa
from alembic import op

revision = "0111"
down_revision = "0110"
branch_labels = None
depends_on = None

EVERYONE = "everyone"
AUDIENCES = (EVERYONE, "admins")

col = sa.column


def upgrade() -> None:
    op.add_column("skills", sa.Column("audience", sa.Text(), server_default=EVERYONE, nullable=False))
    op.create_check_constraint(
        "skills_audience_check",
        "skills",
        sa.and_(col("audience").in_(AUDIENCES), sa.or_(col("scope") == "global", col("audience") == EVERYONE)),
    )


def downgrade() -> None:
    op.drop_constraint("skills_audience_check", "skills", type_="check")
    op.drop_column("skills", "audience")
