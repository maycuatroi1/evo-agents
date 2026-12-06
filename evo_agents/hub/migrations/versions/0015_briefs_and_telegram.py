"""The Curator's morning brief, and the Telegram channel: its one-time link codes and the messages it sent."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0015"
down_revision = "0014"
branch_labels = None
depends_on = None

NOTICE_KINDS_0014 = ("push_default_branch", "merge_default_branch", "plan_finished", "run_failed")
NOTICE_KINDS = (*NOTICE_KINDS_0014, "curator_brief")
CODE_HASH_CHARS = 64
LINK_SECONDS = 600
MAX_EXTERNAL_ID_CHARS = 200
MAX_BRIEF_BYTES = 64 * 1024

col = sa.column


def _stamp(name: str) -> sa.Column:
    return sa.Column(name, sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False)


def _notice_kinds(kinds) -> None:
    op.create_check_constraint("notifications_notice_kind_check", "notifications", col("notice_kind").in_(kinds))


def upgrade() -> None:
    op.drop_constraint("notifications_notice_kind_check", "notifications", type_="check")
    _notice_kinds(NOTICE_KINDS)

    op.create_table(
        "curator_briefs",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("project_id", sa.BigInteger(), nullable=False),
        sa.Column("day", sa.Date(), nullable=False),
        sa.Column("night", sa.Date(), nullable=False),
        sa.Column("user_id", sa.BigInteger(), nullable=False),
        sa.Column("body", postgresql.JSONB(), nullable=False),
        sa.Column("notification_id", sa.BigInteger(), nullable=True),
        _stamp("created_at"),
        sa.CheckConstraint(
            sa.and_(
                sa.func.jsonb_typeof(col("body")) == "object",
                sa.func.octet_length(sa.cast(col("body"), sa.Text())) <= MAX_BRIEF_BYTES,
            ),
            name="curator_briefs_body_check",
        ),
        sa.CheckConstraint(col("night") <= col("day"), name="curator_briefs_night_check"),
        sa.ForeignKeyConstraint(["notification_id"], ["notifications.id"], name="curator_briefs_notification_id_fkey"),
        sa.ForeignKeyConstraint(
            ["project_id"], ["projects.id"], ondelete="CASCADE", name="curator_briefs_project_id_fkey"
        ),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE", name="curator_briefs_user_id_fkey"),
        sa.PrimaryKeyConstraint("id", name="curator_briefs_pkey"),
        sa.UniqueConstraint("project_id", "day", name="curator_briefs_project_id_day_key"),
    )

    op.create_table(
        "telegram_links",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("user_id", sa.BigInteger(), nullable=False),
        sa.Column("code_hash", sa.Text(), nullable=False),
        _stamp("created_at"),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("used_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            sa.and_(sa.func.char_length(col("code_hash")) == CODE_HASH_CHARS, col("code_hash").op("~")("^[0-9a-f]+$")),
            name="telegram_links_code_hash_check",
        ),
        sa.CheckConstraint(
            sa.extract("epoch", col("expires_at") - col("created_at")).between(1, LINK_SECONDS),
            name="telegram_links_expires_at_check",
        ),
        sa.CheckConstraint(col("used_at") >= col("created_at"), name="telegram_links_used_at_check"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE", name="telegram_links_user_id_fkey"),
        sa.PrimaryKeyConstraint("id", name="telegram_links_pkey"),
        sa.UniqueConstraint("code_hash", name="telegram_links_code_hash_key"),
    )
    op.create_index("telegram_links_user_idx", "telegram_links", ["user_id"])

    op.add_column("notification_deliveries", sa.Column("external_id", sa.Text(), nullable=True))
    op.create_check_constraint(
        "notification_deliveries_external_id_check",
        "notification_deliveries",
        sa.func.char_length(col("external_id")).between(1, MAX_EXTERNAL_ID_CHARS),
    )
    op.create_index(
        "notification_deliveries_external_idx",
        "notification_deliveries",
        ["channel_id", "external_id"],
        postgresql_where=col("external_id").is_not(None),
    )


def downgrade() -> None:
    notifications = sa.table("notifications", col("notice_kind"))
    op.drop_index("notification_deliveries_external_idx", table_name="notification_deliveries")
    op.drop_constraint("notification_deliveries_external_id_check", "notification_deliveries", type_="check")
    op.drop_column("notification_deliveries", "external_id")
    op.drop_index("telegram_links_user_idx", table_name="telegram_links")
    op.drop_table("telegram_links")
    op.drop_table("curator_briefs")
    op.drop_constraint("notifications_notice_kind_check", "notifications", type_="check")
    op.execute(notifications.delete().where(notifications.c.notice_kind == "curator_brief"))
    _notice_kinds(NOTICE_KINDS_0014)
