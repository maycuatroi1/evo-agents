"""The release check of a release schedule."""

import sqlalchemy as sa
from alembic import op

revision = "0282"
down_revision = "0281"
branch_labels = None
depends_on = None

TABLE = "release_schedules"
COLUMN = "check_command"
CHECK = f"{TABLE}_check_command_check"
MAX_CHECK_CHARS = 500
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
