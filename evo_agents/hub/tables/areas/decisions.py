"""Tables of decisions, run inboxes, notifications and their channels and deliveries."""

from __future__ import annotations

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Column,
    DateTime,
    ForeignKeyConstraint,
    Index,
    Integer,
    MetaData,
    PrimaryKeyConstraint,
    SmallInteger,
    Table,
    Text,
    UniqueConstraint,
    column,
    or_,
    true,
)
from sqlalchemy.dialects.postgresql import JSONB

from evo_agents.hub.tables.columns import id_column, stamp, when


def decision_tables(metadata: MetaData) -> tuple[Table, Table]:
    decisions = Table(
        "decisions",
        metadata,
        id_column(),
        Column("run_id", BigInteger, nullable=False),
        Column("project_id", BigInteger, nullable=False),
        Column("plan_id", Text),
        Column("step_key", Text),
        Column("category", Text, nullable=False),
        Column("question", Text, nullable=False),
        Column("context", Text),
        Column("options", JSONB, nullable=False),
        Column("state", Text, nullable=False, server_default="open"),
        Column("answer_option", Text),
        Column("answer_text", Text),
        Column("answered_by", BigInteger),
        stamp("asked_at"),
        when("answered_at"),
        when("delivered_at"),
        Column("asked_of", BigInteger),
        when("wake_at"),
        Column("wake_on", JSONB),
        when("held_at"),
        Column("recommended_reason", Text),
        Column("reversible", Boolean),
        Column("undo", Text),
        Column("evidence", JSONB(none_as_null=True)),
        # never holds a credential's value
        Column("credential_request", JSONB(none_as_null=True)),
        Column("approval", JSONB(none_as_null=True)),
        Column("awaits_run_id", BigInteger),
        Column("answered_via", Text),
        Column("label", Text),
        when("reminded_at"),
        when("reversed_at"),
        Column("merged_into", BigInteger),
        Column("rule_id", BigInteger),
        Column("owner_only", Text),
        Column("precedent_id", BigInteger),
        Column("login_identity_id", BigInteger),
        Column("login_url", Text),
        Column("login_run_id", BigInteger),
        ForeignKeyConstraint(["answered_by"], ["users.id"], ondelete="RESTRICT", name="decisions_answered_by_fkey"),
        ForeignKeyConstraint(["asked_of"], ["users.id"], ondelete="RESTRICT", name="decisions_asked_of_fkey"),
        ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="RESTRICT", name="decisions_project_id_fkey"),
        ForeignKeyConstraint(["run_id"], ["runs.id"], ondelete="CASCADE", name="decisions_run_id_fkey"),
        ForeignKeyConstraint(["awaits_run_id"], ["runs.id"], ondelete="SET NULL", name="decisions_awaits_run_id_fkey"),
        ForeignKeyConstraint(["merged_into"], ["decisions.id"], ondelete="SET NULL", name="decisions_merged_into_fkey"),
        ForeignKeyConstraint(
            ["precedent_id"], ["decisions.id"], ondelete="SET NULL", name="decisions_precedent_id_fkey"
        ),
        ForeignKeyConstraint(
            ["rule_id"], ["decision_rules.id"], ondelete="SET NULL", name="decisions_rule_id_fkey", use_alter=True
        ),
        ForeignKeyConstraint(
            ["login_identity_id"],
            ["browser_identities.id"],
            ondelete="SET NULL",
            name="decisions_login_identity_id_fkey",
        ),
        ForeignKeyConstraint(["login_run_id"], ["runs.id"], ondelete="SET NULL", name="decisions_login_run_id_fkey"),
        PrimaryKeyConstraint("id", name="decisions_pkey"),
        Index("decisions_run_idx", "run_id", "id"),
    )
    Index("decisions_project_idx", decisions.c.project_id, decisions.c.id.desc())
    Index("decisions_open_idx", decisions.c.run_id, postgresql_where=decisions.c.state == "open")
    Index("decisions_login_run_idx", decisions.c.login_run_id, postgresql_where=decisions.c.login_run_id.is_not(None))
    Index("decisions_twins_idx", decisions.c.merged_into, postgresql_where=decisions.c.merged_into.is_not(None))

    run_inbox = Table(
        "run_inbox",
        metadata,
        id_column(),
        Column("run_id", BigInteger, nullable=False),
        Column("sent_by", BigInteger, nullable=False),
        Column("body", Text, nullable=False),
        stamp("created_at"),
        when("delivered_at"),
        Column("decision_id", BigInteger),
        ForeignKeyConstraint(["decision_id"], ["decisions.id"], ondelete="CASCADE", name="run_inbox_decision_id_fkey"),
        ForeignKeyConstraint(["run_id"], ["runs.id"], ondelete="CASCADE", name="run_inbox_run_id_fkey"),
        ForeignKeyConstraint(["sent_by"], ["users.id"], ondelete="RESTRICT", name="run_inbox_sent_by_fkey"),
        PrimaryKeyConstraint("id", name="run_inbox_pkey"),
    )
    Index(
        "run_inbox_pending_idx", run_inbox.c.run_id, run_inbox.c.id, postgresql_where=run_inbox.c.delivered_at.is_(None)
    )
    return decisions, run_inbox


def rule_table(metadata: MetaData) -> Table:
    rules = Table(
        "decision_rules",
        metadata,
        id_column(),
        Column("project_id", BigInteger, nullable=False),
        Column("category", Text, nullable=False),
        Column("question", Text, nullable=False),
        Column("option_key", Text),
        Column("option_label", Text),
        Column("answer_text", Text),
        Column("decision_id", BigInteger),
        Column("item_key", Text),
        Column("created_by", BigInteger, nullable=False),
        stamp("created_at"),
        Column("dropped_by", BigInteger),
        when("dropped_at"),
        ForeignKeyConstraint(
            ["project_id"], ["projects.id"], ondelete="CASCADE", name="decision_rules_project_id_fkey"
        ),
        ForeignKeyConstraint(
            ["decision_id"], ["decisions.id"], ondelete="SET NULL", name="decision_rules_decision_id_fkey"
        ),
        ForeignKeyConstraint(["created_by"], ["users.id"], ondelete="RESTRICT", name="decision_rules_created_by_fkey"),
        ForeignKeyConstraint(["dropped_by"], ["users.id"], ondelete="RESTRICT", name="decision_rules_dropped_by_fkey"),
        PrimaryKeyConstraint("id", name="decision_rules_pkey"),
    )
    Index(
        "decision_rules_live_idx", rules.c.project_id, rules.c.category, postgresql_where=rules.c.dropped_at.is_(None)
    )
    return rules


def workflow_read_table(metadata: MetaData) -> Table:
    return Table(
        "workflow_run_reads",
        metadata,
        Column("project_id", BigInteger, nullable=False),
        Column("repo", Text, nullable=False),
        Column("run_id", BigInteger, nullable=False),
        Column("data", JSONB, nullable=False),
        stamp("read_at"),
        Column("typical_seconds", Integer),
        when("typical_read_at"),
        ForeignKeyConstraint(
            ["project_id"], ["projects.id"], ondelete="CASCADE", name="workflow_run_reads_project_id_fkey"
        ),
        PrimaryKeyConstraint("project_id", "repo", "run_id", name="workflow_run_reads_pkey"),
        Index("workflow_run_reads_read_idx", "read_at"),
    )


def notification_tables(metadata: MetaData) -> tuple[Table, Table, Table]:
    notifications = Table(
        "notifications",
        metadata,
        id_column(),
        Column("user_id", BigInteger, nullable=False),
        Column("kind", Text, nullable=False),
        Column("notice_kind", Text),
        Column("project_id", BigInteger),
        Column("run_id", BigInteger),
        Column("decision_id", BigInteger),
        Column("title", Text, nullable=False),
        Column("body", Text),
        Column("details", JSONB),
        Column("link", Text),
        stamp("created_at"),
        when("read_at"),
        Column("proposal_id", BigInteger),
        ForeignKeyConstraint(
            ["decision_id"], ["decisions.id"], ondelete="CASCADE", name="notifications_decision_id_fkey"
        ),
        ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE", name="notifications_project_id_fkey"),
        ForeignKeyConstraint(
            ["proposal_id"], ["proposals.id"], ondelete="CASCADE", name="notifications_proposal_id_fkey"
        ),
        ForeignKeyConstraint(["run_id"], ["runs.id"], ondelete="CASCADE", name="notifications_run_id_fkey"),
        ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE", name="notifications_user_id_fkey"),
        PrimaryKeyConstraint("id", name="notifications_pkey"),
    )
    Index("notifications_user_idx", notifications.c.user_id, notifications.c.id.desc())
    Index("notifications_unread_idx", notifications.c.user_id, postgresql_where=notifications.c.read_at.is_(None))
    Index(
        "notifications_decision_key",
        notifications.c.decision_id,
        notifications.c.user_id,
        unique=True,
        postgresql_where=notifications.c.decision_id.is_not(None),
    )
    Index(
        "notifications_proposal_key",
        notifications.c.proposal_id,
        notifications.c.user_id,
        unique=True,
        postgresql_where=notifications.c.proposal_id.is_not(None),
    )

    notification_channels = Table(
        "notification_channels",
        metadata,
        id_column(),
        Column("user_id", BigInteger, nullable=False),
        Column("kind", Text, nullable=False),
        Column("config", JSONB, nullable=False, server_default="{}"),
        Column("enabled", Boolean, nullable=False, server_default=true()),
        stamp("created_at"),
        Column("token_id", BigInteger),
        Column("linked_by", BigInteger),
        Column("digest_slot", DateTime),
        ForeignKeyConstraint(
            ["token_id"], ["tokens.id"], ondelete="CASCADE", name="notification_channels_token_id_fkey"
        ),
        ForeignKeyConstraint(
            ["linked_by"], ["users.id"], ondelete="SET NULL", name="notification_channels_linked_by_fkey"
        ),
        CheckConstraint(
            or_(column("linked_by").is_(None), column("token_id").is_(None)),
            name="notification_channels_linked_by_check",
        ),
        ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE", name="notification_channels_user_id_fkey"),
        PrimaryKeyConstraint("id", name="notification_channels_pkey"),
        UniqueConstraint("user_id", "kind", name="notification_channels_user_id_kind_key"),
        Index("notification_channels_token_idx", "token_id"),
    )

    notification_deliveries = Table(
        "notification_deliveries",
        metadata,
        id_column(),
        Column("notification_id", BigInteger, nullable=False),
        Column("channel_id", BigInteger),
        Column("state", Text, nullable=False, server_default="pending"),
        Column("attempts", SmallInteger, nullable=False, server_default="0"),
        stamp("next_at"),
        Column("last_error", Text),
        stamp("created_at"),
        when("delivered_at"),
        Column("external_id", Text),
        Column("device_id", BigInteger),
        Column("edit_of", BigInteger),
        Column("withheld", Text),
        when("settled_at"),
        Column("carried_by", BigInteger),
        ForeignKeyConstraint(
            ["edit_of"], ["notification_deliveries.id"], ondelete="CASCADE", name="notification_deliveries_edit_of_fkey"
        ),
        ForeignKeyConstraint(
            ["carried_by"],
            ["notification_deliveries.id"],
            ondelete="SET NULL",
            name="notification_deliveries_carried_by_fkey",
        ),
        ForeignKeyConstraint(
            ["channel_id"],
            ["notification_channels.id"],
            ondelete="CASCADE",
            name="notification_deliveries_channel_id_fkey",
        ),
        ForeignKeyConstraint(
            ["device_id"], ["push_devices.id"], ondelete="CASCADE", name="notification_deliveries_device_id_fkey"
        ),
        ForeignKeyConstraint(
            ["notification_id"],
            ["notifications.id"],
            ondelete="CASCADE",
            name="notification_deliveries_notification_id_fkey",
        ),
        PrimaryKeyConstraint("id", name="notification_deliveries_pkey"),
        Index("notification_deliveries_device_key", "device_id", "notification_id", unique=True),
        Index("notification_deliveries_edit_key", "edit_of", unique=True),
    )
    Index(
        "notification_deliveries_channel_key",
        notification_deliveries.c.notification_id,
        notification_deliveries.c.channel_id,
        unique=True,
        postgresql_where=notification_deliveries.c.edit_of.is_(None),
    )
    Index(
        "notification_deliveries_unsettled_idx",
        notification_deliveries.c.notification_id,
        postgresql_where=notification_deliveries.c.settled_at.is_(None)
        & notification_deliveries.c.edit_of.is_(None)
        & notification_deliveries.c.channel_id.is_not(None)
        & notification_deliveries.c.external_id.is_not(None)
        & (notification_deliveries.c.state == "delivered"),
    )
    Index(
        "notification_deliveries_web_key",
        notification_deliveries.c.notification_id,
        unique=True,
        postgresql_where=notification_deliveries.c.channel_id.is_(None) & notification_deliveries.c.device_id.is_(None),
    )
    Index(
        "notification_deliveries_due_idx",
        notification_deliveries.c.next_at,
        postgresql_where=notification_deliveries.c.state == "pending",
    )
    Index(
        "notification_deliveries_digest_idx",
        notification_deliveries.c.channel_id,
        postgresql_where=notification_deliveries.c.state == "digest",
    )
    Index(
        "notification_deliveries_carried_idx",
        notification_deliveries.c.carried_by,
        postgresql_where=notification_deliveries.c.carried_by.is_not(None),
    )
    Index(
        "notification_deliveries_external_idx",
        notification_deliveries.c.channel_id,
        notification_deliveries.c.external_id,
        postgresql_where=notification_deliveries.c.external_id.is_not(None),
    )
    return notifications, notification_channels, notification_deliveries
