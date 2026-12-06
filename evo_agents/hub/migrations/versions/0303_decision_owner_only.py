"""Why only the owner can answer a decision.

Revision ID: 0303
Revises: 0302
Create Date: 2026-12-06

Plan owner-asked-only-owner-calls, step 1. A question the agent of a plan, author or chat run asks its owner carries
why only the owner can answer it (``evo-agents worker ask --owner-only REASON``): decisions gains owner_only, one of
the reasons below, checked. Every row this revision finds keeps NULL: no decision carried a reason before it, and a
credential request, a wait and a decision the hub asks carry none after it. An api of 0302 never writes the column, so
the change only widens.

The reasons are a copy of ``decision_asks.OWNER_ONLY_REASONS`` as this revision sets them, never an import, so a later
change to them takes a new revision. Going back drops the column with its check.
"""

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
