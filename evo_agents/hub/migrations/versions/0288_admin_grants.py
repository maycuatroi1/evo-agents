"""A hub admin made one by another hub admin, beside those EVO_HUB_ADMINS lists.

Revision ID: 0288
Revises: 0287
Create Date: 2026-12-04

Plan customer-hub-ops-from-cli, step 5. users gains admin_granted_at, when a hub admin made the account a hub admin
(PUT /v1/admin/users/{login}/admin, ``evo-agents hub admin users --admin LOGIN``), NULL while it is none of the hub's
database, and admin_granted_by, who did. An account is a hub admin when the hub's config lists the login it answers
to (``security.admin_login``) or it holds this grant (``security.is_hub_admin``). Both NULL on the rows this revision
finds, so the hub admins stay those EVO_HUB_ADMINS lists.

Going back drops both columns: the accounts made admins here are admins no more.
"""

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
