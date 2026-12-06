"""A decision's label, and the edits of the messages channels sent of a decision: decisions.label and four columns of
notification_deliveries."""

import sqlalchemy as sa
from alembic import op

revision = "0265"
down_revision = "0264"
branch_labels = None
depends_on = None

MAX_LABEL_CHARS = 64
WITHHELD = ("label", "default_label", "project")

col = sa.column


def upgrade() -> None:
    op.add_column("decisions", sa.Column("label", sa.Text(), nullable=True))
    op.create_check_constraint(
        "decisions_label_check", "decisions", sa.func.char_length(col("label")).between(1, MAX_LABEL_CHARS)
    )
    op.add_column("notification_deliveries", sa.Column("edit_of", sa.BigInteger(), nullable=True))
    op.add_column("notification_deliveries", sa.Column("withheld", sa.Text(), nullable=True))
    op.add_column("notification_deliveries", sa.Column("settled_at", sa.DateTime(timezone=True), nullable=True))
    op.create_foreign_key(
        "notification_deliveries_edit_of_fkey",
        "notification_deliveries",
        "notification_deliveries",
        ["edit_of"],
        ["id"],
        ondelete="CASCADE",
    )
    op.create_check_constraint(
        "notification_deliveries_withheld_check", "notification_deliveries", col("withheld").in_(WITHHELD)
    )
    op.create_index("notification_deliveries_edit_key", "notification_deliveries", ["edit_of"], unique=True)
    op.drop_index("notification_deliveries_channel_key", table_name="notification_deliveries")
    op.create_index(
        "notification_deliveries_channel_key",
        "notification_deliveries",
        ["notification_id", "channel_id"],
        unique=True,
        postgresql_where=col("edit_of").is_(None),
    )
    unsettled = (
        col("settled_at").is_(None)
        & col("edit_of").is_(None)
        & col("channel_id").is_not(None)
        & col("external_id").is_not(None)
        & (col("state") == "delivered")
    )
    op.create_index(
        "notification_deliveries_unsettled_idx",
        "notification_deliveries",
        ["notification_id"],
        postgresql_where=unsettled,
    )
    deliveries = sa.table(
        "notification_deliveries",
        col("notification_id", sa.BigInteger()),
        col("settled_at", sa.DateTime(timezone=True)),
        col("edit_of", sa.BigInteger()),
    )
    notifications = sa.table("notifications", col("id", sa.BigInteger()), col("decision_id", sa.BigInteger()))
    decisions = sa.table("decisions", col("id", sa.BigInteger()), col("state", sa.Text()))
    open_decision = (
        sa.select(sa.literal(1))
        .select_from(notifications.join(decisions, decisions.c.id == notifications.c.decision_id))
        .where(notifications.c.id == deliveries.c.notification_id, decisions.c.state == "open")
        .exists()
    )
    op.execute(sa.update(deliveries).where(~open_decision).values(settled_at=sa.func.now()))


def downgrade() -> None:
    deliveries = sa.table("notification_deliveries", col("edit_of", sa.BigInteger()))
    op.execute(sa.delete(deliveries).where(deliveries.c.edit_of.is_not(None)))
    op.drop_index("notification_deliveries_unsettled_idx", table_name="notification_deliveries")
    op.drop_index("notification_deliveries_channel_key", table_name="notification_deliveries")
    op.create_index(
        "notification_deliveries_channel_key", "notification_deliveries", ["notification_id", "channel_id"], unique=True
    )
    op.drop_index("notification_deliveries_edit_key", table_name="notification_deliveries")
    op.drop_column("notification_deliveries", "settled_at")
    op.drop_column("notification_deliveries", "withheld")
    op.drop_column("notification_deliveries", "edit_of")
    op.drop_column("decisions", "label")
