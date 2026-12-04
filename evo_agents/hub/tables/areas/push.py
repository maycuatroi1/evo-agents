"""The tables of push (0156), which ``evo_agents.hub.tables.core`` adds to its metadata and exposes as its own attributes
(``tables.push_devices``, ``tables.notification_preferences``): queries name them there.

push_devices holds each device a member receives push notifications on: its kind (KINDS: a browser's Web Push
subscription, an iPhone's APNs token, an Android phone's FCM token), its address (the subscription's endpoint, or the
device token) and what its sender needs besides (``params``: the subscription's keys p256dh and auth; an APNs token's
topic and environment), the member's label for it, when it was added and when a push last reached it. A device is
bound to the token that added it (``token_id``): it lives no longer than that sign-in, as a Telegram channel lives no
longer than the web session that linked it. An address speaks for one member: adding it again moves it. Each delivery
of a notification to a device is a row of notification_deliveries with its ``device_id``
(``evo_agents.hub.server.push.repository``), which goes with the device.

notification_preferences holds what a member chose for their notifications beyond the notices they turned off
(notification_mutes): ``hide_details``, push notifications that carry only the kind of thing, the project and the
link, as one of a restricted project does; and (0157) ``tiers``, the tier they chose for kinds of notification (a JSON
object of kind to TIERS, ``evo_agents.hub.server.push.service.tiers``), their quiet hours (``quiet_start`` to
``quiet_end``, HH:MM, both or neither), their ``time_zone`` (an IANA name; none: the hub's web time zone) and
``digest_at``, the local time of their summary push (HH:MM; none: DEFAULT_DIGEST_AT). From 0300 it holds what they
chose for their chat channels (``evo_agents.hub.server.notifications.service.channel_tiers``): ``channel_tiers``, a JSON
object of a channel's kind (notification_channels.kind) to an object of a kind of notification to CHANNEL_TIERS;
``channel_off_projects``, the ids of the projects whose notifications their chat channels never get, a JSON array;
and ``watch`` (WATCHES), whether a notification sent to them only as a watcher reaches their chat channels and
devices. From 0301 it holds when their chat channels get their digests (``evo_agents.hub.server.notifications.service
.channel_digests``): ``digest_times``, a JSON array of local times (none: DEFAULT_DIGEST_TIMES), and
``digest_skip_weekend``, no digest on a Saturday or a Sunday; ``coalesce_notices``, whether the notices due at once that
name the same piece of work go out as one message; and ``quiet_channels``, a JSON array of the channels their quiet hours
hold (PUSH for their devices, or a kind of chat channel; none: every one). A member without a row has the defaults.

project_notification_defaults (0300) holds the tiers a project's admins chose for the chat channels of its members:
``channel_tiers``, shaped as a member's, which hold for a notification of the project until its member chooses one;
who set them last and when. A project without a row has the hub's.

today_marks (0158) holds what Today (``evo_agents.hub.server.runs.routes.today``) keeps of a member: ``seen_at``, the moment up to
which they saw what changed, which only moves forward; and ``digest_on``, the local day of their last summary push
(``evo_agents.hub.server.digests.service.today``), so it goes at most once a day. A member without a row saw nothing yet.

plan_run_choices (0238) holds a member's last choice in the Run plan dialog of a project
(``evo_agents.hub.server.plan_run_choice``): where the plan runs (``target``, TARGETS; ``system``, the slug of a system
of the project when the target is one), the agent by handle (none: the project's default), the runtime, the model
(none: the runtime's own), the mode, the timeout in hours and whether each step gets a session of its own. Never
as_me, browser identities or an account. One row a member and project, which goes with either. A member without a row
has the defaults.
"""

from __future__ import annotations

from sqlalchemy import (
    BigInteger,
    Boolean,
    Column,
    Date,
    DateTime,
    ForeignKeyConstraint,
    Identity,
    Index,
    Integer,
    MetaData,
    PrimaryKeyConstraint,
    Table,
    Text,
    UniqueConstraint,
    false,
    func,
    true,
)
from sqlalchemy.dialects.postgresql import JSONB

WEBPUSH, APNS, FCM = "webpush", "apns", "fcm"
KINDS = (WEBPUSH, APNS, FCM)  # push_devices.kind (0156)
APNS_ENVIRONMENTS = ("sandbox", "production")  # the APNs servers a token belongs to
MAX_ADDRESS_CHARS = 2048  # push_devices.address: an endpoint or a device token
MAX_LABEL_CHARS = 100  # push_devices.label
TIERS = INTERRUPT, BRIEF, OFF = ("interrupt", "brief", "off")  # the values of notification_preferences.tiers (0157)
# The tiers of a kind of notification on a chat channel (notification_preferences.channel_tiers, 0300): now, sent at
# once; digest, kept for the channel's digest; off, not sent there (the Inbox keeps it)
NOW, DIGEST = "now", "digest"
CHANNEL_TIERS = (NOW, DIGEST, OFF)
WATCHES = MINE, ALL = (
    "mine",
    "all",
)  # notification_preferences.watch (0300); mine: no chat channel or push as a watcher
DEFAULT_DIGEST_AT = "07:30"  # the local time of a member's summary push until they choose one
# The local times a member's chat channels get their digests until they choose others (0301)
DEFAULT_DIGEST_TIMES = ("08:30", "12:00", "17:30")
MAX_DIGEST_TIMES = 6  # notification_preferences.digest_times
PUSH = "push"  # what notification_preferences.quiet_channels names a member's push devices by (0301)
MAX_QUIET_CHANNELS = 32  # notification_preferences.quiet_channels
TARGETS = WORKER, SYSTEM = ("worker", "system")  # plan_run_choices.target (0238)


def push_tables(metadata: MetaData) -> tuple[Table, Table]:
    """push_devices and notification_preferences (0156, 0157), added to ``metadata``."""
    devices = Table(
        "push_devices",
        metadata,
        Column("id", BigInteger, Identity(always=True), nullable=False),
        Column("user_id", BigInteger, nullable=False),
        Column("token_id", BigInteger, nullable=False),
        Column("kind", Text, nullable=False),
        Column("address", Text, nullable=False),
        Column("params", JSONB, nullable=False, server_default="{}"),
        Column("label", Text),
        Column("created_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
        Column("last_sent_at", DateTime(timezone=True)),
        ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE", name="push_devices_user_id_fkey"),
        ForeignKeyConstraint(["token_id"], ["tokens.id"], ondelete="CASCADE", name="push_devices_token_id_fkey"),
        PrimaryKeyConstraint("id", name="push_devices_pkey"),
        UniqueConstraint("kind", "address", name="push_devices_kind_address_key"),
        Index("push_devices_user_idx", "user_id"),
        Index("push_devices_token_idx", "token_id"),
    )
    preferences = Table(
        "notification_preferences",
        metadata,
        Column("user_id", BigInteger, nullable=False),
        Column("hide_details", Boolean, nullable=False, server_default=false()),
        Column("updated_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
        Column("tiers", JSONB, nullable=False, server_default="{}"),  # 0157
        Column("quiet_start", Text),
        Column("quiet_end", Text),
        Column("time_zone", Text),
        Column("digest_at", Text),
        Column("channel_tiers", JSONB, nullable=False, server_default="{}"),  # 0300
        Column("channel_off_projects", JSONB, nullable=False, server_default="[]"),
        Column("watch", Text, nullable=False, server_default=MINE),
        Column("digest_times", JSONB(none_as_null=True)),  # 0301; a Python None is SQL NULL, the default
        Column("digest_skip_weekend", Boolean, nullable=False, server_default=true()),
        Column("coalesce_notices", Boolean, nullable=False, server_default=true()),
        Column("quiet_channels", JSONB(none_as_null=True)),
        ForeignKeyConstraint(
            ["user_id"], ["users.id"], ondelete="CASCADE", name="notification_preferences_user_id_fkey"
        ),
        PrimaryKeyConstraint("user_id", name="notification_preferences_pkey"),
    )
    return devices, preferences


def project_defaults_table(metadata: MetaData) -> Table:
    """project_notification_defaults (0300), added to ``metadata``."""
    name = "project_notification_defaults"
    return Table(
        name,
        metadata,
        Column("project_id", BigInteger, nullable=False),
        Column("channel_tiers", JSONB, nullable=False, server_default="{}"),
        Column("updated_by", BigInteger),
        Column("updated_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
        ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE", name=f"{name}_project_id_fkey"),
        ForeignKeyConstraint(["updated_by"], ["users.id"], ondelete="SET NULL", name=f"{name}_updated_by_fkey"),
        PrimaryKeyConstraint("project_id", name=f"{name}_pkey"),
    )


def today_table(metadata: MetaData) -> Table:
    """today_marks (0158), added to ``metadata``."""
    return Table(
        "today_marks",
        metadata,
        Column("user_id", BigInteger, nullable=False),
        Column("seen_at", DateTime(timezone=True)),
        Column("digest_on", Date),
        Column("updated_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
        ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE", name="today_marks_user_id_fkey"),
        PrimaryKeyConstraint("user_id", name="today_marks_pkey"),
    )


def plan_run_choice_table(metadata: MetaData) -> Table:
    """plan_run_choices (0238), added to ``metadata``."""
    name = "plan_run_choices"
    return Table(
        name,
        metadata,
        Column("user_id", BigInteger, nullable=False),
        Column("project_id", BigInteger, nullable=False),
        Column("target", Text, nullable=False),
        Column("system", Text),
        Column("agent", Text),
        Column("runtime", Text, nullable=False),
        Column("model", Text),
        Column("mode", Text, nullable=False),
        Column("timeout_h", Integer, nullable=False),
        Column("session_per_step", Boolean, nullable=False),
        Column("updated_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
        ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE", name=f"{name}_user_id_fkey"),
        ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE", name=f"{name}_project_id_fkey"),
        PrimaryKeyConstraint("user_id", "project_id", name=f"{name}_pkey"),
        Index(f"{name}_project_idx", "project_id"),
    )
