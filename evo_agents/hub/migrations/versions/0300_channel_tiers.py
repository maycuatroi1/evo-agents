"""A member chooses a tier for each kind of notification on each chat channel; a project's admins choose the default.

Revision ID: 0300
Revises: 0299
Create Date: 2026-12-04

notification_preferences gains three columns, with the defaults every row before this revision keeps:

- ``channel_tiers``, a JSON object whose keys are kinds of chat channel (notification_channels.kind, CHANNEL) and whose
  values are objects of a kind of notification (KIND: decision, proposal, a kind of notice of the hub's or of a core
  plugin's) to one of TIERS; empty by default. The kinds are not listed here, so a kind added later takes no revision.
- ``channel_off_projects``, a JSON array of the ids of the projects whose notifications the member's chat channels
  never get; empty by default. A project that goes leaves its id, which no notification carries any more.
- ``watch``, one of WATCHES: ``mine`` (the default) keeps a notification sent to the member only as a watcher off their
  chat channels and devices; ``all`` lets it through.

project_notification_defaults holds the channel tiers a project's admins chose, shaped as a member's, which hold for the
project's notifications until the member chooses a tier themselves; who set them last and when. It goes with the
project.

notification_deliveries.state takes ``digest``: a delivery kept for the digest of a chat channel, which the job of
deliveries never takes as it takes only ``pending``; such a delivery has a channel.

The names below are copies of ``evo_agents.hub.tables.areas.push`` and ``evo_agents.plugins.manifest`` as of this
revision, never imports, so a later change to them takes a new revision. Every statement is an Alembic operation on
SQLAlchemy Core expressions. Each change only adds: an api of 0299 never reads the new columns and never writes the new
state.

Going back deletes the deliveries kept for a digest, puts the state check of 0010 back, and drops the table and the
three columns.
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0300"
down_revision = "0299"
branch_labels = None
depends_on = None

PREFERENCES, DEFAULTS, DELIVERIES = (
    "notification_preferences",
    "project_notification_defaults",
    "notification_deliveries",
)
PREFERENCES_CHECK = "notification_preferences_channels_check"
DEFAULTS_CHECK = f"{DEFAULTS}_check"
STATE_CHECK = "notification_deliveries_state_check"
DIGEST_CHECK = "notification_deliveries_digest_check"
TIERS = ("now", "digest", "off")  # evo_agents.hub.tables.areas.push.CHANNEL_TIERS
WATCHES = ("mine", "all")  # evo_agents.hub.tables.areas.push.WATCHES
STATES_0010 = ("pending", "delivered", "failed")
STATES = (*STATES_0010, "digest")
CHANNEL = "^[a-z][a-z0-9_-]{0,31}$"  # evo_agents.plugins.manifest.CHANNEL_KIND
KIND = "^[a-z][a-z0-9_]{0,63}$"  # a kind of notification, as a key of notification_preferences.tiers (0157)
# a key that is no kind of channel, or a value that is not an object
NOT_A_CHANNEL = f'$.keyvalue() ? (!(@.key like_regex "{CHANNEL}") || @.value.type() != "object")'
IS_A_TIER = " || ".join(f'@.value == "{tier}"' for tier in TIERS)
# a key of a channel's object that is no kind of notification, or a value that is not one of TIERS
NOT_A_TIER = f'$.*.keyvalue() ? (!(@.key like_regex "{KIND}") || @.value.type() != "string" || !({IS_A_TIER}))'
NOT_AN_ID = '$[*] ? (@.type() != "number")'

col = sa.column


def _jsonpath(text: str):
    return sa.cast(sa.literal(text), postgresql.JSONPATH)


def _channel_tiers():
    """channel_tiers is an object of objects of tiers. jsonb_path_exists of keyvalue() fails on a value that is not an
    object: each CASE reads the next path only once the one before held."""
    tiers = col("channel_tiers")
    return sa.case(
        (
            sa.func.jsonb_typeof(tiers) == "object",
            sa.case(
                (sa.func.jsonb_path_exists(tiers, _jsonpath(NOT_A_CHANNEL)), False),
                else_=~sa.func.jsonb_path_exists(tiers, _jsonpath(NOT_A_TIER)),
            ),
        ),
        else_=False,
    )


def upgrade() -> None:
    op.add_column(PREFERENCES, sa.Column("channel_tiers", postgresql.JSONB(), server_default="{}", nullable=False))
    op.add_column(
        PREFERENCES, sa.Column("channel_off_projects", postgresql.JSONB(), server_default="[]", nullable=False)
    )
    op.add_column(PREFERENCES, sa.Column("watch", sa.Text(), server_default=WATCHES[0], nullable=False))
    projects = col("channel_off_projects")
    ids = sa.case(
        (sa.func.jsonb_typeof(projects) == "array", ~sa.func.jsonb_path_exists(projects, _jsonpath(NOT_AN_ID))),
        else_=False,
    )
    op.create_check_constraint(
        PREFERENCES_CHECK, PREFERENCES, sa.and_(_channel_tiers(), ids, col("watch").in_(WATCHES))
    )
    op.create_table(
        DEFAULTS,
        sa.Column("project_id", sa.BigInteger(), nullable=False),
        sa.Column("channel_tiers", postgresql.JSONB(), server_default="{}", nullable=False),
        sa.Column("updated_by", sa.BigInteger(), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(
            ["project_id"], ["projects.id"], ondelete="CASCADE", name=f"{DEFAULTS}_project_id_fkey"
        ),
        sa.ForeignKeyConstraint(["updated_by"], ["users.id"], ondelete="SET NULL", name=f"{DEFAULTS}_updated_by_fkey"),
        sa.PrimaryKeyConstraint("project_id", name=f"{DEFAULTS}_pkey"),
        sa.CheckConstraint(_channel_tiers(), name=DEFAULTS_CHECK),
    )
    op.drop_constraint(STATE_CHECK, DELIVERIES, type_="check")
    op.create_check_constraint(STATE_CHECK, DELIVERIES, col("state").in_(STATES))
    op.create_check_constraint(
        DIGEST_CHECK, DELIVERIES, sa.or_(col("state") != "digest", col("channel_id").is_not(None))
    )


def downgrade() -> None:
    deliveries = sa.table(DELIVERIES, col("state"))
    op.execute(deliveries.delete().where(deliveries.c.state == "digest"))
    op.drop_constraint(DIGEST_CHECK, DELIVERIES, type_="check")
    op.drop_constraint(STATE_CHECK, DELIVERIES, type_="check")
    op.create_check_constraint(STATE_CHECK, DELIVERIES, col("state").in_(STATES_0010))
    op.drop_table(DEFAULTS)
    op.drop_constraint(PREFERENCES_CHECK, PREFERENCES, type_="check")
    for name in ("watch", "channel_off_projects", "channel_tiers"):
        op.drop_column(PREFERENCES, name)
