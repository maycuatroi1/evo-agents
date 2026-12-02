"""The release check of a release schedule.

Revision ID: 0281
Revises: 0280
Create Date: 2026-12-03

Plan release-tags-green, step 2. release_schedules gains check_command: a command, one line of at most
MAX_CHECK_CHARS, that the cut and fix runs of the schedule's cycles run in their worktree before they commit and write
their result; null, as on every row this revision finds, for none. Its own check keeps it a non-empty line without a
control character. The names below are copies of ``evo_agents.hub.releases`` as of this revision, never imports.

Going back drops the column and its check.
"""

import sqlalchemy as sa
from alembic import op

revision = "0281"
down_revision = "0280"
branch_labels = None
depends_on = None

TABLE = "release_schedules"
COLUMN = "check_command"
CHECK = f"{TABLE}_check_command_check"
MAX_CHECK_CHARS = 500  # evo_agents.hub.releases.MAX_CHECK_CHARS
CONTROL = r"[\x01-\x1f\x7f]"

col = sa.column


def upgrade() -> None:
    op.add_column(TABLE, sa.Column(COLUMN, sa.Text(), nullable=True))
    value = col(COLUMN)
    rule = sa.or_(
        value.is_(None), sa.and_(sa.func.char_length(value).between(1, MAX_CHECK_CHARS), ~value.op("~")(CONTROL))
    )
    op.create_check_constraint(CHECK, TABLE, rule)


def downgrade() -> None:
    op.drop_constraint(CHECK, TABLE, type_="check")
    op.drop_column(TABLE, COLUMN)
