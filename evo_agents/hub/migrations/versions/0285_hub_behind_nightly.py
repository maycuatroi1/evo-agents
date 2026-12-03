"""Whether the hub runs behind the tag nightly, and the notice its hub admins get after 24 hours of it.

Revision ID: 0285
Revises: 0284
Create Date: 2026-12-04

Plan customer-hub-ops-from-cli, step 4. hub_nightly gains version, the package version at the commit nightly points to
(``evo_agents.hub.nightly``), behind_since, when the hub began to run behind it, and behind_told_at, when its hub admins
were told (``evo_agents.hub.server.health``); all three NULL on the row this revision finds, which the next read of
nightly fills. notifications.notice_kind takes hub_behind already: it has a ``_`` and so passes the check of 0153.

Going back deletes the notices hub_behind and drops the three columns.
"""

import sqlalchemy as sa
from alembic import op

revision = "0285"
down_revision = "0284"
branch_labels = None
depends_on = None

TABLE = "hub_nightly"
NOTICE = "hub_behind"  # evo_agents.hub.runs.HUB_BEHIND_NOTICE


def upgrade() -> None:
    op.add_column(TABLE, sa.Column("version", sa.Text(), nullable=True))
    op.add_column(TABLE, sa.Column("behind_since", sa.DateTime(timezone=True), nullable=True))
    op.add_column(TABLE, sa.Column("behind_told_at", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    notifications = sa.table("notifications", sa.column("notice_kind"))
    op.execute(notifications.delete().where(notifications.c.notice_kind == NOTICE))
    op.drop_column(TABLE, "behind_told_at")
    op.drop_column(TABLE, "behind_since")
    op.drop_column(TABLE, "version")
