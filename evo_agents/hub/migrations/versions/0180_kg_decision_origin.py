"""The loop and the run a decision on the knowledge graph came from."""

import sqlalchemy as sa
from alembic import op

revision = "0180"
down_revision = "0179"
branch_labels = None
depends_on = None

EVENTS, ORIGIN, RUN = "kg_decision_events", "origin", "run_id"
MAX_ORIGIN_CHARS = 63

col = sa.column


def upgrade() -> None:
    op.add_column(EVENTS, sa.Column(ORIGIN, sa.Text()))
    op.add_column(EVENTS, sa.Column(RUN, sa.BigInteger()))
    op.create_foreign_key(f"{EVENTS}_{RUN}_fkey", EVENTS, "runs", [RUN], ["id"], ondelete="SET NULL")
    op.create_check_constraint(
        f"{EVENTS}_origin_check",
        EVENTS,
        sa.or_(
            sa.and_(col(ORIGIN).is_(None), col(RUN).is_(None)),
            sa.and_(col(ORIGIN).is_not(None), sa.func.char_length(col(ORIGIN)).between(1, MAX_ORIGIN_CHARS)),
        ),
    )


def downgrade() -> None:
    op.drop_constraint(f"{EVENTS}_origin_check", EVENTS, type_="check")
    op.drop_constraint(f"{EVENTS}_{RUN}_fkey", EVENTS, type_="foreignkey")
    op.drop_column(EVENTS, RUN)
    op.drop_column(EVENTS, ORIGIN)
