"""An archived project."""

import sqlalchemy as sa
from alembic import op

revision = "0198"
down_revision = "0197"
branch_labels = None
depends_on = None

CHECK = "projects_archived_check"
FOREIGN_KEY = "projects_archived_by_fkey"


def upgrade() -> None:
    op.add_column("projects", sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("projects", sa.Column("archived_by", sa.BigInteger(), nullable=True))
    op.create_foreign_key(FOREIGN_KEY, "projects", "users", ["archived_by"], ["id"], ondelete="RESTRICT")
    op.create_check_constraint(
        CHECK, "projects", sa.column("archived_at").is_(None) == sa.column("archived_by").is_(None)
    )


def downgrade() -> None:
    op.drop_constraint(CHECK, "projects", type_="check")
    op.drop_constraint(FOREIGN_KEY, "projects", type_="foreignkey")
    op.drop_column("projects", "archived_by")
    op.drop_column("projects", "archived_at")
