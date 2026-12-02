"""The retries a release cycle made on its own before it stops to ask its owner.

Revision ID: 0282
Revises: 0281
Create Date: 2026-12-03

Plan release-tags-green, step 4. release_cycles gains retries: a JSON object of how many times the hub queued a run
again or followed or dispatched a workflow again, per cause it has a machine answer for (a run that lost its worker,
a push of release/<version> refused, GitHub failing while landing, no run of the workflow 30 minutes on), so that
a cycle stops for its owner only once a cause used up its retries; an empty object, as on every row this revision
finds, for none.

Going back drops the column and its check.
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0282"
down_revision = "0281"
branch_labels = None
depends_on = None

CYCLES = "release_cycles"
CHECK = f"{CYCLES}_retries_check"


def upgrade() -> None:
    op.add_column(
        CYCLES, sa.Column("retries", postgresql.JSONB(astext_type=sa.Text()), server_default="{}", nullable=False)
    )
    op.create_check_constraint(CHECK, CYCLES, sa.func.jsonb_typeof(sa.column("retries")) == "object")


def downgrade() -> None:
    op.drop_constraint(CHECK, CYCLES, type_="check")
    op.drop_column(CYCLES, "retries")
