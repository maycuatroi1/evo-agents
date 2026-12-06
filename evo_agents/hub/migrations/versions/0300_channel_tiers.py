"""A member chooses a tier for each kind of notification on each chat channel; a project's admins choose the default."""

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
TIERS = ("now", "digest", "off")
WATCHES = ("mine", "all")
STATES_0010 = ("pending", "delivered", "failed")
STATES = (*STATES_0010, "digest")
CHANNEL = "^[a-z][a-z0-9_-]{0,31}$"
KIND = "^[a-z][a-z0-9_]{0,63}$"
NOT_A_CHANNEL = f'$.keyvalue() ? (!(@.key like_regex "{CHANNEL}") || @.value.type() != "object")'
IS_A_TIER = " || ".join(f'@.value == "{tier}"' for tier in TIERS)
NOT_A_TIER = f'$.*.keyvalue() ? (!(@.key like_regex "{KIND}") || @.value.type() != "string" || !({IS_A_TIER}))'
NOT_AN_ID = '$[*] ? (@.type() != "number")'

col = sa.column


def _jsonpath(text: str):
    return sa.cast(sa.literal(text), postgresql.JSONPATH)


def _channel_tiers():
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
