"""The tables of decisions and notifications (0010, 0014), which ``evo_agents.hub.tables.core`` adds to its metadata and
exposes as its own attributes (``tables.decisions``, ``tables.run_inbox``, ``tables.notifications``,
``tables.notification_channels``, ``tables.notification_deliveries``): queries name them there.

decisions holds each question a run asked a member and its answer; run_inbox the messages members sent a run, an
answer among them, until the run took them. notifications holds what the hub tells a member, notification_channels
the channels a member linked, and notification_deliveries each notification sent on a channel, to a push device or
to the web, with its attempts. workflow_run_reads keeps the hub's latest read of each run of a GitHub Actions workflow
a wait names (0236, ``server.workflow_waits``), which the views of the wait show.
"""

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
    """decisions and run_inbox (0010, 0014), added to ``metadata``."""
    decisions = Table(
        "decisions",
        metadata,
        id_column(),
        Column("run_id", BigInteger, nullable=False),
        Column("project_id", BigInteger, nullable=False),
        Column("plan_id", Text),  # NULL for a decision an author run asked before it put a plan (schema 0029)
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
        Column("asked_of", BigInteger),  # who answers it, as the run's principal routes it; NULL before 0115: its owner
        when("wake_at"),  # a wait (category wait, 0140): when the hub answers it at the latest
        Column("wake_on", JSONB),  # and the event of hub_events it wakes on sooner: kind, contains, after (0140)
        when("held_at"),  # when the person asked last chose an option that leaves it open (0140)
        Column("recommended_reason", Text),  # why the agent recommends its option (0155)
        Column("reversible", Boolean),  # whether the act it asks about can be undone (0155)
        Column("undo", Text),  # and how (0155)
        Column(
            "evidence", JSONB(none_as_null=True)
        ),  # the refs it rests on, an array of texts; None is SQL NULL (0155)
        # what a decision of category credential asks for: env_var, secret_name, hub_account; never a value (0167)
        Column("credential_request", JSONB(none_as_null=True)),
        # a merge approval: the head and the scope of the request its answer holds for (0184, ``approval_heads``)
        Column("approval", JSONB(none_as_null=True)),
        Column("awaits_run_id", BigInteger),  # the run asked whose end answers this wait of an agent ask (0234)
        # the kind of channel of a core plugin the answer came through, such as telegram; NULL from the web or the CLI
        Column("answered_via", Text),  # (0259), 1 to 64 characters
        # the level the agent labelled the decision with; NULL without one: the project's default label (0265)
        Column("label", Text),
        when("reminded_at"),  # when the hub reminded the person asked and asked the backup answerers (0292)
        when("reversed_at"),  # when a person reversed the answer the hub gave in their place (0292)
        Column("merged_into", BigInteger),  # the open decision asking the same, whose answer this one takes (0293)
        Column("rule_id", BigInteger),  # the answer rule that answered it, or its answer set (0293)
        Column("owner_only", Text),  # why only the owner can answer it, a reason of decision_asks; NULL: none (0303)
        Column("precedent_id", BigInteger),  # the decision a person answered whose answer the hub gave it (0304)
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
        PrimaryKeyConstraint("id", name="decisions_pkey"),
        Index("decisions_run_idx", "run_id", "id"),
    )
    Index("decisions_project_idx", decisions.c.project_id, decisions.c.id.desc())
    Index("decisions_open_idx", decisions.c.run_id, postgresql_where=decisions.c.state == "open")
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
    """decision_rules (0293), added to ``metadata``: the answer rules of a project. A person who answers a decision
    with ``as_rule`` sets one: its category, the question it was set on, the option chosen (key and label) and the
    words given; ``item_key`` names the Loop's work item (its key without the round) whose run asked it, when one did.
    The hub answers a later decision of the project that matches it (``decisions.service.rules``); a dropped rule
    answers nothing."""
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
    """workflow_run_reads (0236), added to ``metadata``: the latest read of each run of a workflow a wait named, kept by
    the poll of the reaper; ``data`` is the run, its jobs and their steps as ``workflow_waits.snapshot`` keeps them,
    ``typical_seconds`` how long recent runs of the workflow that succeeded took (NULL: not known), and
    ``typical_read_at`` when the hub read those (NULL: not yet)."""
    return Table(
        "workflow_run_reads",
        metadata,
        Column("project_id", BigInteger, nullable=False),
        Column("repo", Text, nullable=False),  # owner/name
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
    """notifications, notification_channels and notification_deliveries (0010, 0014), added to ``metadata``."""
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
        Column("token_id", BigInteger),  # the web session that linked the channel, which it lives no longer than (0016)
        Column("linked_by", BigInteger),  # the hub admin who linked it, with no session of the member's (0268)
        Column("digest_slot", DateTime),  # the local date and time of the last digest slot it was claimed for (0301)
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
        Column("device_id", BigInteger),  # a delivery to a push device, never with a channel (0156)
        Column("edit_of", BigInteger),  # the delivery whose message this one edits, once its decision closed (0265)
        Column("withheld", Text),  # why the message went without the notification's content (0265)
        when("settled_at"),  # when the hub needed nothing more of it: no edit to queue (0265)
        # the delivery whose message carried this one's notification: a channel's digest, or the first notice of a
        # gathered group (state carried, 0301)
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
    Index(  # a notification's first delivery on a channel; its edit is another (0265)
        "notification_deliveries_channel_key",
        notification_deliveries.c.notification_id,
        notification_deliveries.c.channel_id,
        unique=True,
        postgresql_where=notification_deliveries.c.edit_of.is_(None),
    )
    Index(  # the messages of decisions a sweep may have to edit (0265)
        "notification_deliveries_unsettled_idx",
        notification_deliveries.c.notification_id,
        postgresql_where=notification_deliveries.c.settled_at.is_(None)
        & notification_deliveries.c.edit_of.is_(None)
        & notification_deliveries.c.channel_id.is_not(None)
        & notification_deliveries.c.external_id.is_not(None)
        & (notification_deliveries.c.state == "delivered"),
    )
    Index(  # the web's delivery: no channel and no device (0156)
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
    Index(  # the deliveries a channel's digest takes (0301)
        "notification_deliveries_digest_idx",
        notification_deliveries.c.channel_id,
        postgresql_where=notification_deliveries.c.state == "digest",
    )
    Index(  # the deliveries another one carried (0301)
        "notification_deliveries_carried_idx",
        notification_deliveries.c.carried_by,
        postgresql_where=notification_deliveries.c.carried_by.is_not(None),
    )
    Index(  # a reply to a message a channel sent finds its notification (0015)
        "notification_deliveries_external_idx",
        notification_deliveries.c.channel_id,
        notification_deliveries.c.external_id,
        postgresql_where=notification_deliveries.c.external_id.is_not(None),
    )
    return notifications, notification_channels, notification_deliveries
