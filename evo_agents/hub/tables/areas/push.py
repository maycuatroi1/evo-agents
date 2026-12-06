"""Tables of push devices, notification preferences, Today marks and Run plan choices."""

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
KINDS = (WEBPUSH, APNS, FCM)
APNS_ENVIRONMENTS = ("sandbox", "production")
MAX_ADDRESS_CHARS = 2048
MAX_LABEL_CHARS = 100
TIERS = INTERRUPT, BRIEF, OFF = ("interrupt", "brief", "off")
NOW, DIGEST = "now", "digest"
CHANNEL_TIERS = (NOW, DIGEST, OFF)
WATCHES = MINE, ALL = (
    "mine",
    "all",
)
DEFAULT_DIGEST_AT = "07:30"
DEFAULT_DIGEST_TIMES = ("08:30", "12:00", "17:30")
MAX_DIGEST_TIMES = 6
PUSH = "push"
MAX_QUIET_CHANNELS = 32
TARGETS = WORKER, SYSTEM = ("worker", "system")


def push_tables(metadata: MetaData) -> tuple[Table, Table]:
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
        Column("tiers", JSONB, nullable=False, server_default="{}"),
        Column("quiet_start", Text),
        Column("quiet_end", Text),
        Column("time_zone", Text),
        Column("digest_at", Text),
        Column("channel_tiers", JSONB, nullable=False, server_default="{}"),
        Column("channel_off_projects", JSONB, nullable=False, server_default="[]"),
        Column("watch", Text, nullable=False, server_default=MINE),
        Column("digest_times", JSONB(none_as_null=True)),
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
