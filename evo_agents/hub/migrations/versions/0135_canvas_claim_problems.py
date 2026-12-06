"""The problems of its project a claim of the core plugin canvas points to."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0135"
down_revision = "0134"
branch_labels = None
depends_on = None

MAX_LINKS = 20
LINKS_0078 = ("use_cases", "signal_keys")
PROBLEMS = "problems"
TABLE = "canvas_claims"
CHECK = "canvas_claims_links_check"

col = sa.column


def _check(names) -> None:
    op.drop_constraint(CHECK, TABLE, type_="check")
    op.create_check_constraint(CHECK, TABLE, sa.and_(*(sa.func.cardinality(col(name)) <= MAX_LINKS for name in names)))


def upgrade() -> None:
    op.add_column(TABLE, sa.Column(PROBLEMS, postgresql.ARRAY(sa.Text()), server_default="{}", nullable=False))
    _check((*LINKS_0078, PROBLEMS))


def downgrade() -> None:
    _check(LINKS_0078)
    op.drop_column(TABLE, PROBLEMS)
