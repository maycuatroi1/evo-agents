"""The channel facebook_group of the core plugin marketing: a post for a Facebook group is a draft a member shares by
hand, never a post a machine makes."""

import sqlalchemy as sa
from alembic import op

revision = "0128"
down_revision = "0127"
branch_labels = None
depends_on = None

OLD_CHANNELS = (
    "github",
    "hackernews",
    "reddit",
    "x",
    "linkedin",
    "viblo",
    "facebook_page",
    "facebook_profile",
    "tiktok",
)
NEW_CHANNELS = (*OLD_CHANNELS, "facebook_group")
ACCOUNT_KINDS = ("project", "personal")
MODES = ("autonomous", "draft_only")
ADAPTERS = ("api", "browser")
PERSONAL_AUTONOMOUS = ("facebook_profile", "tiktok")

col = sa.column


def _check(channels: tuple[str, ...]) -> sa.ColumnElement:
    rules = [
        col("channel").in_(channels),
        col("account_kind").in_(ACCOUNT_KINDS),
        col("mode").in_(MODES),
        col("adapter").in_(ADAPTERS),
        sa.or_(col("account_kind") == "project", col("owner_id").is_not(None)),
        sa.or_(col("account_kind") == "project", col("mode") == "draft_only", col("channel").in_(PERSONAL_AUTONOMOUS)),
        sa.or_(col("channel") != "facebook_profile", col("account_kind") == "personal"),
        sa.or_(col("channel") != "hackernews", col("mode") == "draft_only"),
    ]
    if "facebook_group" in channels:
        rules.append(
            sa.or_(
                col("channel") != "facebook_group",
                sa.and_(col("account_kind") == "personal", col("mode") == "draft_only"),
            )
        )
    return sa.and_(*rules)


def _swap(channels: tuple[str, ...]) -> None:
    op.drop_constraint("marketing_channels_check", "marketing_channels", type_="check")
    op.create_check_constraint("marketing_channels_check", "marketing_channels", _check(channels))


def upgrade() -> None:
    _swap(NEW_CHANNELS)


def downgrade() -> None:
    channels = sa.table("marketing_channels", col("channel"))
    op.execute(channels.delete().where(channels.c.channel == "facebook_group"))
    _swap(OLD_CHANNELS)
