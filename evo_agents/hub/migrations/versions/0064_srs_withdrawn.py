"""A version of a BA document in review can be withdrawn: srs_versions.state takes 'withdrawn'."""

import sqlalchemy as sa
from alembic import op

revision = "0064"
down_revision = "0063"
branch_labels = None
depends_on = None

TABLE, CHECK = "srs_versions", "srs_versions_check"
VERSION_STATES_0063 = ("draft", "in_review", "approved", "superseded")
WITHDRAWN = "withdrawn"
VERSION_STATES = (*VERSION_STATES_0063, WITHDRAWN)
MAX_SUMMARY_CHARS = 500
SHA256_CHARS = 64

col = sa.column


def _check(states: tuple[str, ...]) -> None:
    state = col("state")
    conditions = [
        col("number") >= 1,
        col("parent_number") < col("number"),
        state.in_(states),
        col("round") >= 0,
        sa.func.char_length(col("summary")) <= MAX_SUMMARY_CHARS,
        sa.func.char_length(col("content_sha256")) == SHA256_CHARS,
        sa.or_(state != "approved", col("decided_at").is_not(None)),
        sa.or_(state != "in_review", col("submitted_at").is_not(None)),
    ]
    if WITHDRAWN in states:
        conditions.append(sa.or_(state != WITHDRAWN, col("decided_at").is_not(None)))
    op.create_check_constraint(CHECK, TABLE, sa.and_(*conditions))


def upgrade() -> None:
    op.drop_constraint(CHECK, TABLE, type_="check")
    _check(VERSION_STATES)


def downgrade() -> None:
    versions = sa.table(TABLE, col("state"), col("decided_at"))
    op.execute(versions.update().where(versions.c.state == WITHDRAWN).values(state="draft", decided_at=None))
    op.drop_constraint(CHECK, TABLE, type_="check")
    _check(VERSION_STATES_0063)
