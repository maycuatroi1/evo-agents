"""Work cards: what a work chat's trace is for, and the hub's message that shows its card."""

import sqlalchemy as sa
from alembic import op

revision = "0235"
down_revision = "0234"
branch_labels = None
depends_on = None

TEXTS = ("title", "goal", "done_when", "card_state")
INDEXES = (("system_traces_card_message_idx", "card_message_id"), ("system_traces_work_chat_idx", "work_chat_id"))


def upgrade() -> None:
    for column in TEXTS:
        op.add_column("system_traces", sa.Column(column, sa.Text(), nullable=True))
    op.add_column("system_traces", sa.Column("card_message_id", sa.BigInteger(), nullable=True))
    op.create_foreign_key(
        "system_traces_card_message_id_fkey",
        "system_traces",
        "chat_messages",
        ["card_message_id"],
        ["id"],
        ondelete="SET NULL",
    )
    for name, column in INDEXES:
        op.create_index(name, "system_traces", [column], postgresql_where=sa.column(column).is_not(None))


def downgrade() -> None:
    for name, _ in INDEXES:
        op.drop_index(name, table_name="system_traces")
    op.drop_constraint("system_traces_card_message_id_fkey", "system_traces", type_="foreignkey")
    for column in ("card_message_id", *TEXTS):
        op.drop_column("system_traces", column)
