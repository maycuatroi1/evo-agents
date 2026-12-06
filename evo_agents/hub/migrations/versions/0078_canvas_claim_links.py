"""What a claim of the core plugin canvas links: the use cases of the plugin srs that realize it and the signal keys
that measure it."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0078"
down_revision = "0077"
branch_labels = None
depends_on = None

MAX_LINKS = 20
LINKS = ("use_cases", "signal_keys")
TABLE = "canvas_claims"
CHECK = "canvas_claims_links_check"

col = sa.column


def upgrade() -> None:
    for name in LINKS:
        op.add_column(TABLE, sa.Column(name, postgresql.ARRAY(sa.Text()), server_default="{}", nullable=False))
    op.create_check_constraint(CHECK, TABLE, sa.and_(*(sa.func.cardinality(col(name)) <= MAX_LINKS for name in LINKS)))


def downgrade() -> None:
    op.drop_constraint(CHECK, TABLE, type_="check")
    for name in reversed(LINKS):
        op.drop_column(TABLE, name)
