"""Who cancelled a run, and why.

Revision ID: 0280
Revises: 0279
Create Date: 2026-12-03

Plan plan-runs-reach-done, step 3. runs gets two nullable columns: cancel_reason, the reason the owner gave when
cancelling (or asking its worker to stop) the run, or the hub's own (no_worker, parked_too_long, timeout, or a
sentence), and cancelled_by, the login of the member, or reaper for the hub's own cancels. Runs cancelled before this
revision keep both null. Going back drops the columns.
"""

import sqlalchemy as sa
from alembic import op

revision = "0280"
down_revision = "0279"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("runs", sa.Column("cancel_reason", sa.Text(), nullable=True))
    op.add_column("runs", sa.Column("cancelled_by", sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column("runs", "cancelled_by")
    op.drop_column("runs", "cancel_reason")
