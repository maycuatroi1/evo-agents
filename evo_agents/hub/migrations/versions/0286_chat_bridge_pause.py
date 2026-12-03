"""A bridge of a group chat paused by a chat admin or a hub admin.

Revision ID: 0286
Revises: 0285
Create Date: 2026-12-04

Plan customer-hub-ops-from-cli, step 5. chat_bridges gains paused_at, when a chat admin or a hub admin paused the
bridge (PATCH /v1/chats/{id}/bridges/{bridge_id}, ``evo_agents.hub.server.chats.service.bridges``), NULL while it is
active, and paused_by, who did; both NULL on the rows this revision finds, so every bridge stays active. A paused
bridge sends nothing of the chat out to its group.

Going back drops both columns: every bridge is active again.
"""

import sqlalchemy as sa
from alembic import op

revision = "0286"
down_revision = "0285"
branch_labels = None
depends_on = None

TABLE = "chat_bridges"


def upgrade() -> None:
    op.add_column(TABLE, sa.Column("paused_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column(TABLE, sa.Column("paused_by", sa.BigInteger(), nullable=True))
    op.create_foreign_key("chat_bridges_paused_by_fkey", TABLE, "users", ["paused_by"], ["id"], ondelete="SET NULL")


def downgrade() -> None:
    op.drop_constraint("chat_bridges_paused_by_fkey", TABLE, type_="foreignkey")
    op.drop_column(TABLE, "paused_by")
    op.drop_column(TABLE, "paused_at")
