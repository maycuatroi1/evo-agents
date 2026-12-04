"""A chat channel's digest at a member's digest times, notices of one piece of work gathered, quiet hours per channel.

Revision ID: 0301
Revises: 0300
Create Date: 2026-12-04

notification_preferences gains four columns, with the defaults every row before this revision keeps:

- ``digest_times``, a JSON array of 1 to MAX_DIGEST_TIMES local times (HH:MM) at which each chat channel of the member
  gets its digest; NULL (the default) for the hub's times.
- ``digest_skip_weekend``, true by default: no digest on a Saturday or a Sunday of the member's time zone.
- ``coalesce_notices``, true by default: the notices due at once on a chat channel that name the same piece of work
  (``details.group``) within ten minutes go out as one message.
- ``quiet_channels``, a JSON array of the channels the member's quiet hours hold: ``push`` for their devices, or a kind
  of chat channel; NULL (the default) for every one of them.

notification_channels gains ``digest_slot``, the local date and time of the last digest slot the channel was claimed
for, so a second pass of the job, or a second worker, sends no second digest for the slot.

notification_deliveries.state takes ``carried``: a delivery whose notification went out inside another delivery's
message, a channel's digest or the first notice of a gathered group, which ``carried_by`` names (NULL once that one
goes); such a delivery has a channel, as a digest's does. Two partial indexes find the deliveries a digest takes and
those a delivery carries.

The names below are copies of ``evo_agents.hub.tables.areas.push`` and ``evo_agents.plugins.manifest`` as of this
revision, never imports, so a later change to them takes a new revision. Each change only adds: an api of 0300 never
reads the new columns and never writes the new state, and reads a delivery in a state it does not know as pending.

Going back marks the carried deliveries delivered, now, puts the state check of 0300 back, and drops the indexes and the
six columns.
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0301"
down_revision = "0300"
branch_labels = None
depends_on = None

PREFERENCES, CHANNELS, DELIVERIES = "notification_preferences", "notification_channels", "notification_deliveries"
PREFERENCES_CHECK = "notification_preferences_digests_check"
STATE_CHECK = "notification_deliveries_state_check"
CARRIED_CHECK = "notification_deliveries_carried_check"
CARRIED_KEY = "notification_deliveries_carried_by_fkey"
CARRIED_INDEX = "notification_deliveries_carried_idx"
DIGEST_INDEX = "notification_deliveries_digest_idx"
STATES_0300 = ("pending", "delivered", "failed", "digest")
STATES = (*STATES_0300, "carried")
MAX_DIGEST_TIMES = 6  # evo_agents.hub.tables.areas.push.MAX_DIGEST_TIMES
MAX_QUIET_CHANNELS = 32  # evo_agents.hub.tables.areas.push.MAX_QUIET_CHANNELS
TIME_OF_DAY = r"^([01][0-9]|2[0-3]):[0-5][0-9]$"  # evo_agents.hub.curator.TIME_OF_DAY
CHANNEL = "^[a-z][a-z0-9_-]{0,31}$"  # evo_agents.plugins.manifest.CHANNEL_KIND; push matches it
# an item that is not a string of the pattern
NOT_A_TIME = f'$[*] ? (@.type() != "string" || !(@ like_regex "{TIME_OF_DAY}"))'
NOT_A_CHANNEL = f'$[*] ? (@.type() != "string" || !(@ like_regex "{CHANNEL}"))'
COLUMNS = ("digest_times", "digest_skip_weekend", "coalesce_notices", "quiet_channels")

col = sa.column


def _jsonpath(text: str):
    return sa.cast(sa.literal(text), postgresql.JSONPATH)


def _array_of(name: str, not_an_item: str, least: int, most: int):
    """NULL, or a JSON array of ``least`` to ``most`` items, none matching ``not_an_item``. jsonb_array_length fails on
    a value that is not an array: the CASE reads it only for one."""
    found = col(name)
    shaped = sa.case(
        (
            sa.func.jsonb_typeof(found) == "array",
            sa.and_(
                sa.func.jsonb_array_length(found).between(least, most),
                ~sa.func.jsonb_path_exists(found, _jsonpath(not_an_item)),
            ),
        ),
        else_=False,
    )
    return sa.or_(found.is_(None), shaped)


def upgrade() -> None:
    op.add_column(PREFERENCES, sa.Column("digest_times", postgresql.JSONB(), nullable=True))
    op.add_column(PREFERENCES, sa.Column("digest_skip_weekend", sa.Boolean(), server_default=sa.true(), nullable=False))
    op.add_column(PREFERENCES, sa.Column("coalesce_notices", sa.Boolean(), server_default=sa.true(), nullable=False))
    op.add_column(PREFERENCES, sa.Column("quiet_channels", postgresql.JSONB(), nullable=True))
    times = _array_of("digest_times", NOT_A_TIME, 1, MAX_DIGEST_TIMES)
    quiet = _array_of("quiet_channels", NOT_A_CHANNEL, 0, MAX_QUIET_CHANNELS)
    op.create_check_constraint(PREFERENCES_CHECK, PREFERENCES, sa.and_(times, quiet))
    op.add_column(CHANNELS, sa.Column("digest_slot", sa.DateTime(), nullable=True))
    op.add_column(DELIVERIES, sa.Column("carried_by", sa.BigInteger(), nullable=True))
    op.create_foreign_key(CARRIED_KEY, DELIVERIES, DELIVERIES, ["carried_by"], ["id"], ondelete="SET NULL")
    op.drop_constraint(STATE_CHECK, DELIVERIES, type_="check")
    op.create_check_constraint(STATE_CHECK, DELIVERIES, col("state").in_(STATES))
    op.create_check_constraint(
        CARRIED_CHECK, DELIVERIES, sa.or_(col("state") != "carried", col("channel_id").is_not(None))
    )
    op.create_index(CARRIED_INDEX, DELIVERIES, ["carried_by"], postgresql_where=sa.text("carried_by IS NOT NULL"))
    op.create_index(DIGEST_INDEX, DELIVERIES, ["channel_id"], postgresql_where=sa.text("state = 'digest'"))


def downgrade() -> None:
    deliveries = sa.table(DELIVERIES, col("state"), col("delivered_at"))
    carried = deliveries.update().where(deliveries.c.state == "carried")
    op.execute(carried.values(state="delivered", delivered_at=sa.func.now()))  # 0010: delivered has delivered_at
    op.drop_index(DIGEST_INDEX, table_name=DELIVERIES)
    op.drop_index(CARRIED_INDEX, table_name=DELIVERIES)
    op.drop_constraint(CARRIED_CHECK, DELIVERIES, type_="check")
    op.drop_constraint(STATE_CHECK, DELIVERIES, type_="check")
    op.create_check_constraint(STATE_CHECK, DELIVERIES, col("state").in_(STATES_0300))
    op.drop_constraint(CARRIED_KEY, DELIVERIES, type_="foreignkey")
    op.drop_column(DELIVERIES, "carried_by")
    op.drop_column(CHANNELS, "digest_slot")
    op.drop_constraint(PREFERENCES_CHECK, PREFERENCES, type_="check")
    for name in reversed(COLUMNS):
        op.drop_column(PREFERENCES, name)
