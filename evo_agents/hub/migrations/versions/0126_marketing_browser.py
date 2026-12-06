"""The browser adapter of the core plugin marketing: a login session on each channel, a queue for the worker's script
and the screenshot of a post."""

import sqlalchemy as sa
from alembic import op

revision = "0126"
down_revision = "0125"
branch_labels = None
depends_on = None

OLD_STATES = ("proposed", "judging", "posted", "draft", "failed", "withdrawn")
NEW_STATES = ("proposed", "judging", "queued", "posting", "posted", "draft", "failed", "withdrawn")
POST_KINDS = ("post", "reply")
SESSION_STATES = ("none", "ok", "stale")
MAX_TEXT = 20000

col = sa.column


def _posts_check(states: tuple[str, ...]) -> sa.ColumnElement:
    return sa.and_(
        col("kind").in_(POST_KINDS),
        col("state").in_(states),
        sa.func.char_length(col("body")).between(1, MAX_TEXT),
    )


def _swap(states: tuple[str, ...]) -> None:
    op.drop_constraint("marketing_posts_check", "marketing_posts", type_="check")
    op.create_check_constraint("marketing_posts_check", "marketing_posts", _posts_check(states))


def upgrade() -> None:
    op.add_column("marketing_channels", sa.Column("session_state", sa.Text(), server_default="none", nullable=False))
    op.create_check_constraint(
        "marketing_channels_session_check", "marketing_channels", col("session_state").in_(SESSION_STATES)
    )
    op.add_column("marketing_posts", sa.Column("claimed_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("marketing_posts", sa.Column("screenshot", sa.LargeBinary(), nullable=True))
    _swap(NEW_STATES)


def downgrade() -> None:
    posts = sa.table("marketing_posts", col("state"), col("reason"))
    op.execute(
        posts.update()
        .where(posts.c.state.in_(("queued", "posting")))
        .values(state="draft", reason="a person posts it: the browser adapter was removed")
    )
    _swap(OLD_STATES)
    op.drop_column("marketing_posts", "screenshot")
    op.drop_column("marketing_posts", "claimed_at")
    op.drop_constraint("marketing_channels_session_check", "marketing_channels", type_="check")
    op.drop_column("marketing_channels", "session_state")
