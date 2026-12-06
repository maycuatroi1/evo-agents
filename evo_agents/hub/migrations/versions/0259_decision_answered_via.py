"""The channel a decision was answered through: decisions.answered_via."""

import sqlalchemy as sa
from alembic import op

revision = "0259"
down_revision = "0258"
branch_labels = None
depends_on = None

MAX_VIA_CHARS = 64


def upgrade() -> None:
    op.add_column("decisions", sa.Column("answered_via", sa.Text(), nullable=True))
    via = sa.func.char_length(sa.column("answered_via"))
    op.create_check_constraint("decisions_answered_via_check", "decisions", via.between(1, MAX_VIA_CHARS))


def downgrade() -> None:
    op.drop_column("decisions", "answered_via")
