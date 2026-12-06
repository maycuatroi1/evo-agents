"""A hub admin made one by another hub admin, beside those EVO_HUB_ADMINS lists."""

import sqlalchemy as sa
from alembic import op

revision = "0288"
down_revision = "0287"
branch_labels = None
depends_on = None

TABLE = "users"


def upgrade() -> None:
    op.add_column(TABLE, sa.Column("admin_granted_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column(TABLE, sa.Column("admin_granted_by", sa.BigInteger(), nullable=True))
    op.create_foreign_key(
        "users_admin_granted_by_fkey", TABLE, "users", ["admin_granted_by"], ["id"], ondelete="SET NULL"
    )


def downgrade() -> None:
    op.drop_constraint("users_admin_granted_by_fkey", TABLE, type_="foreignkey")
    op.drop_column(TABLE, "admin_granted_by")
    op.drop_column(TABLE, "admin_granted_at")
