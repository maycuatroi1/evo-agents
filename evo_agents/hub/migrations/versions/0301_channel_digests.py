"""A chat channel's digest at a member's digest times, notices of one piece of work gathered, quiet hours per
channel."""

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
MAX_DIGEST_TIMES = 6
MAX_QUIET_CHANNELS = 32
TIME_OF_DAY = r"^([01][0-9]|2[0-3]):[0-5][0-9]$"
CHANNEL = "^[a-z][a-z0-9_-]{0,31}$"
NOT_A_TIME = f'$[*] ? (@.type() != "string" || !(@ like_regex "{TIME_OF_DAY}"))'
NOT_A_CHANNEL = f'$[*] ? (@.type() != "string" || !(@ like_regex "{CHANNEL}"))'
COLUMNS = ("digest_times", "digest_skip_weekend", "coalesce_notices", "quiet_channels")

col = sa.column


def _jsonpath(text: str):
    return sa.cast(sa.literal(text), postgresql.JSONPATH)


def _array_of(name: str, not_an_item: str, least: int, most: int):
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
    op.create_index(CARRIED_INDEX, DELIVERIES, ["carried_by"], postgresql_where=col("carried_by").is_not(None))
    op.create_index(DIGEST_INDEX, DELIVERIES, ["channel_id"], postgresql_where=col("state") == "digest")


def downgrade() -> None:
    deliveries = sa.table(DELIVERIES, col("state"), col("delivered_at"))
    carried = deliveries.update().where(deliveries.c.state == "carried")
    op.execute(carried.values(state="delivered", delivered_at=sa.func.now()))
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
