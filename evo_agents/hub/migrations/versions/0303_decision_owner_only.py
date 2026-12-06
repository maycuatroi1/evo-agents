"""Why only the owner can answer a decision: decisions.owner_only, checked against a copy of the reasons.

Revision ID: 0303 (revises 0302). An api of 0302 never writes the column, so the change only widens."""

import sqlalchemy as sa
from alembic import op

revision = "0303"
down_revision = "0302"
branch_labels = None
depends_on = None

REASONS = (
    *("product_scope", "people", "money", "irreversible", "legal_privacy"),
    *("owner_voice", "physical", "reach", "card"),
)
CHECK = "decisions_owner_only_check"


def upgrade() -> None:
    op.add_column("decisions", sa.Column("owner_only", sa.Text(), nullable=True))
    op.create_check_constraint(CHECK, "decisions", sa.column("owner_only").in_(REASONS))


def downgrade() -> None:
    op.drop_constraint(CHECK, "decisions", type_="check")
    op.drop_column("decisions", "owner_only")
