"""The level of a chat's label a project admin sets, and sinks of kind channel."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0164"
down_revision = "0163"
branch_labels = None
depends_on = None

CHANNEL = "channel"
SINK_KINDS_0001 = ("agent-session", "llm-backend", "writeback-target", "cli", "hub")
SINK_KINDS = (*SINK_KINDS_0001, CHANNEL)

col = sa.column


def _sink_kinds(kinds) -> None:
    op.drop_constraint("project_sinks_kind_check", "project_sinks", type_="check")
    op.create_check_constraint("project_sinks_kind_check", "project_sinks", col("kind").in_(kinds))


def upgrade() -> None:
    op.add_column("chats", sa.Column("label_override", JSONB(), nullable=True))
    override = sa.or_(col("label_override").is_(None), sa.func.jsonb_typeof(col("label_override", JSONB())) == "object")
    op.create_check_constraint("chats_label_override_check", "chats", override)
    _sink_kinds(SINK_KINDS)


def downgrade() -> None:
    sinks = sa.table("project_sinks", col("kind"))
    op.execute(sa.delete(sinks).where(sinks.c.kind == CHANNEL))
    _sink_kinds(SINK_KINDS_0001)
    op.drop_constraint("chats_label_override_check", "chats", type_="check")
    op.drop_column("chats", "label_override")
