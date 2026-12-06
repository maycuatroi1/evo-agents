"""The permissions tasks:write and docs:write: an isolated plugin writes tasks and documents through the plugin API."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0224"
down_revision = "0223"
branch_labels = None
depends_on = None

CHECK = "project_plugins_permissions_check"
NEW_PERMISSIONS = ("tasks:write", "docs:write")
PERMISSIONS_0169 = (
    "runs:read",
    "runs:dispatch",
    "chats:read",
    "chats:write",
    "plans:read",
    "memories:read",
    "notifications:send",
    "canvas:read",
    "signals:read",
    "srs:read",
    "tasks:read",
    "records:use",
)
PERMISSIONS = (*PERMISSIONS_0169, *NEW_PERMISSIONS)
col = sa.column


def _permissions(names) -> None:
    op.drop_constraint(CHECK, "project_plugins", type_="check")
    granted = col("permissions").op("<@")(postgresql.array(names, type_=sa.Text()))
    op.create_check_constraint(CHECK, "project_plugins", granted)


def upgrade() -> None:
    _permissions(PERMISSIONS)


def downgrade() -> None:
    granted = sa.table("project_plugins", col("permissions"))
    kept = granted.c.permissions
    for permission in NEW_PERMISSIONS:
        kept = sa.func.array_remove(kept, permission)
    op.execute(granted.update().values(permissions=kept))
    _permissions(PERMISSIONS_0169)
