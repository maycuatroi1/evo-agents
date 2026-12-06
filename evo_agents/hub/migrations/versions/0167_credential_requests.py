"""A decision that asks a run's owner for a credential keeps what it asks for
(``evo_agents.hub.credential_requests``)."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0167"
down_revision = "0166"
branch_labels = None
depends_on = None

TABLE = "decisions"
COLUMN = "credential_request"
CATEGORY = "credential"
CHECK = "decisions_credential_request_check"

col = sa.column


def upgrade() -> None:
    op.add_column(TABLE, sa.Column(COLUMN, postgresql.JSONB()))
    request = col(COLUMN)
    shape = sa.and_(col("category") == CATEGORY, sa.func.jsonb_typeof(request) == "object")
    op.create_check_constraint(CHECK, TABLE, sa.or_(request.is_(None), shape))


def downgrade() -> None:
    op.drop_constraint(CHECK, TABLE, type_="check")
    op.drop_column(TABLE, COLUMN)
